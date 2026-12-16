"""Public alerts copied from the NDMA SACHET feed.

The feed address returns a web page listing recent alerts (and would return
RSS if NDMA served it). We read it politely (at most once every ten minutes,
with a timeout and a size limit), keep only alerts that mention a J&K
district, and show the text exactly as issued with a link to the source.
"""

import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.request import Request as UrlRequest
from urllib.request import urlopen
from xml.etree import ElementTree

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.incident_options import DISTRICT_TEHSILS
from app.models.advisory import Advisory

logger = logging.getLogger(__name__)

FEED_URL = "https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml"
REFRESH_SECONDS = 10 * 60
FETCH_TIMEOUT_SECONDS = 10
MAX_FEED_BYTES = 2_000_000
ACTIVE_HOURS = 48
KEEP_DAYS = 7
MAX_ITEMS = 20

_DISTRICTS = {name.casefold(): name for name in DISTRICT_TEHSILS}
_DISTRICT_NAMES = sorted(_DISTRICTS, key=len, reverse=True)
_DISTRICT_RE = re.compile(
    r"\b(" + "|".join(re.escape(n) for n in _DISTRICT_NAMES) + r")\b",
    re.IGNORECASE,
)
_REGION_RE = re.compile(r"jammu\s*(?:and|&)\s*kashmir|\bJ\s*&\s*K\b", re.IGNORECASE)

_lock = threading.Lock()
_last_attempt: float | None = None
_last_ok: datetime | None = None


def fetch_feed() -> bytes:
    request = UrlRequest(FEED_URL, headers={"User-Agent": "ResQGrid-demo/1.0"})
    with urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:  # noqa: S310
        data = response.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("Advisory feed is larger than expected.")
    return data


def match_places(text: str) -> tuple[list[str], bool]:
    """District names found in the text, and whether the region is named."""
    found: list[str] = []
    for m in _DISTRICT_RE.finditer(text):
        name = _DISTRICTS[m.group(1).casefold()]
        if name not in found:
            found.append(name)
    return found, bool(_REGION_RE.search(text))


def _parse_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = parsedate_to_datetime(raw.strip())
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _build_item(
    title: str, link: str, extra_text: str, raw_date: str | None
) -> dict | None:
    """One alert if it has a safe link and mentions J&K, otherwise None."""
    title = " ".join(title.split())
    link = urljoin(FEED_URL, link.strip())
    parsed = urlparse(link)
    if not title or parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None

    districts, region = match_places(f"{title} {extra_text}")
    if not districts and not region:
        return None

    return {
        "source_url": link[:1000],
        "title": title,
        # An alert with no date is stored with the time we first saw it.
        "published_at": _parse_date(raw_date) or datetime.now(UTC),
        "districts": ", ".join(districts)[:500],
    }


class _FeedPage(HTMLParser):
    """Reads the alert list page.

    Each alert is a link inside a <dd>. Its date is a <span class="comments">
    that comes just before it. The first alert on the page has no date.
    """

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[str, str, str | None]] = []
        self._in_dd = False
        self._in_link = False
        self._in_date = False
        self._href = ""
        self._title: list[str] = []
        self._date: list[str] = []
        self._pending_date: str | None = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "dd":
            self._in_dd = True
        elif tag == "a" and self._in_dd:
            self._in_link = True
            self._href = (values.get("href") or "").strip()
            self._title = []
        elif tag == "span" and "comments" in (values.get("class") or "").split():
            self._in_date = True
            self._date = []

    def handle_endtag(self, tag):
        if tag == "dd":
            self._in_dd = False
        elif tag == "a" and self._in_link:
            self._in_link = False
            self.rows.append(("".join(self._title), self._href, self._pending_date))
            self._pending_date = None
        elif tag == "span" and self._in_date:
            self._in_date = False
            self._pending_date = " ".join("".join(self._date).split()) or None

    def handle_data(self, data):
        if self._in_link:
            self._title.append(data)
        elif self._in_date:
            self._date.append(data)


def _items_from_html(data: bytes) -> list[dict]:
    page = _FeedPage()
    page.feed(data.decode("utf-8", "replace"))
    page.close()
    items = (_build_item(t, link, "", d) for t, link, d in page.rows)
    return [i for i in items if i]


def _items_from_xml(data: bytes) -> list[dict]:
    upper = data.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise ValueError("Unexpected DTD in advisory feed.")

    root = ElementTree.fromstring(data)  # noqa: S314 - DTDs rejected above
    items = []
    for node in root.iter("item"):
        item = _build_item(
            node.findtext("title") or "",
            node.findtext("link") or "",
            node.findtext("description") or "",
            node.findtext("pubDate"),
        )
        if item:
            items.append(item)
    return items


def parse_feed(data: bytes) -> list[dict]:
    """Return alerts that mention J&K, newest first."""
    head = data[:500].lstrip().lower()
    if head.startswith(b"<?xml") or b"<rss" in head:
        items = _items_from_xml(data)
    else:
        items = _items_from_html(data)
    items.sort(key=lambda i: i["published_at"], reverse=True)
    return items


def refresh_if_stale(db: Session) -> None:
    """Fetch the feed if the last attempt was more than ten minutes ago."""
    global _last_attempt, _last_ok

    now = time.monotonic()
    if _last_attempt is not None and now - _last_attempt < REFRESH_SECONDS:
        return
    if not _lock.acquire(blocking=False):
        return  # another request is already refreshing
    try:
        _last_attempt = now
        try:
            items = parse_feed(fetch_feed())
        except Exception:
            logger.warning("Advisory feed refresh failed", exc_info=True)
            return

        if items:
            db.execute(
                insert(Advisory)
                .values(items)
                .on_conflict_do_nothing(index_elements=["source_url"])
            )
        db.execute(
            delete(Advisory).where(
                Advisory.published_at < datetime.now(UTC) - timedelta(days=KEEP_DAYS)
            )
        )
        db.commit()
        _last_ok = datetime.now(UTC)
    finally:
        _lock.release()


def snapshot(db: Session) -> dict:
    since = datetime.now(UTC) - timedelta(hours=ACTIVE_HOURS)
    rows = db.scalars(
        select(Advisory)
        .where(Advisory.published_at >= since)
        .order_by(Advisory.published_at.desc())
        .limit(MAX_ITEMS)
    ).all()

    stale = _last_ok is None or datetime.now(UTC) - _last_ok > timedelta(
        seconds=REFRESH_SECONDS * 3
    )
    return {
        "source": "NDMA SACHET",
        "updated_at": _last_ok.isoformat() if _last_ok else None,
        "stale": stale,
        "items": [
            {
                "id": r.id,
                "title": r.title,
                "districts": [d for d in r.districts.split(", ") if d],
                "published_at": r.published_at.isoformat(),
                "url": r.source_url,
            }
            for r in rows
        ],
    }
