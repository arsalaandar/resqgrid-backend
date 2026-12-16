"""Text of the J&K Traffic Police road advisory PDF, and a summary of it.

The PDF is public. We fetch it at most every 30 minutes and keep the text
exactly as issued. The summary is extractive: it splits the document at its
headings (one card per road or topic) and copies each section's sentences word
for word. It never rewrites them. The status label comes only from words found
in those sentences. Only the plan date is read as data, so an old advisory is
never shown as current.
"""

import hashlib
import logging
import re
import threading
import time
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from urllib.request import Request as UrlRequest
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.road_advisory import RoadAdvisory

logger = logging.getLogger(__name__)

PDF_URL = "https://trafficpolice.jk.gov.in/documents/Advisory/ADVISORY.pdf"
SOURCE_NAME = "J&K Traffic Police"
REFRESH_SECONDS = 30 * 60
FETCH_TIMEOUT_SECONDS = 10
MAX_PDF_BYTES = 5_000_000
MAX_PAGES = 10
MAX_TEXT_CHARS = 20_000
MAX_SENTENCE_CHARS = 400
MAX_SECTIONS = 12
MAX_SECTION_SENTENCES = 6
MAX_GENERAL = 6
MAX_CONTACTS = 8
MAX_HEADING_CHARS = 70
FAST_REFRESH_SECONDS = 5 * 60

_PLAN_DATE_RE = re.compile(
    r"ADVISORY\s+FOR\s+(\d{2})[-/.](\d{2})[-/.](\d{4})", re.IGNORECASE
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BULLET_RE = re.compile(r"^[•●▪·*\-]\s*")
# A short line is a heading if it ends with a colon, names a road or highway,
# or is written in capitals.
_HEADING_RE = re.compile(
    r":\s*-?\s*$|\bNH-?\s?\d+|\bNHW\b|\b(road|highway)\b", re.IGNORECASE
)
_CLOSED_RE = re.compile(r"\b(closed|suspended|prohibited)\b", re.IGNORECASE)
_RESTRICT_RE = re.compile(
    r"\b(restricted|diverted|banned)\b|not allowed", re.IGNORECASE
)
_ALLOWED_RE = re.compile(r"\b(allowed|open|opened|resumed)\b", re.IGNORECASE)
_CONDITION_RE = re.compile(r"\bsubject to\b", re.IGNORECASE)
_GENERAL_RE = re.compile(
    r"\b(closed|suspended|prohibited|restricted|diverted|banned|avoid|avoided)\b"
    r"|not allowed",
    re.IGNORECASE,
)
# Split after . ! ? but not after "No." (as in "vide No. 123").
_SPLIT_RE = re.compile(r"(?<!\bNo\.)(?<=[.!?])\s+")
_CONTACT_RE = re.compile(
    r"([A-Za-z][A-Za-z ./&-]{1,24}?)\s*\(\s*([0-9][0-9\s,\-]{4,}?)\s*\)"
)
_ADVISORY_HEAD_RE = re.compile(
    r"^\s*advisory\s*:?\s*-?\s*$", re.IGNORECASE | re.MULTILINE
)

_lock = threading.Lock()
_last_attempt: float | None = None
_last_ok: datetime | None = None


def fetch_pdf() -> bytes:
    request = UrlRequest(PDF_URL, headers={"User-Agent": "ResQGrid-demo/1.0"})
    with urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:  # noqa: S310
        data = response.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise ValueError("Advisory PDF is larger than expected.")
    if not data.startswith(b"%PDF"):
        raise ValueError("Advisory address did not return a PDF.")
    return data


def extract_text(data: bytes) -> str:
    reader = PdfReader(BytesIO(data))
    pages = [(page.extract_text() or "") for page in reader.pages[:MAX_PAGES]]
    text = _CONTROL_RE.sub("", "\n".join(pages))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:MAX_TEXT_CHARS]


def parse_plan_date(text: str) -> date | None:
    match = _PLAN_DATE_RE.search(text)
    if not match:
        return None
    day, month, year = (int(g) for g in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _is_heading(line: str, previous_complete: bool) -> bool:
    """A short line that starts a new paragraph and looks like a title."""
    if not previous_complete or len(line) > MAX_HEADING_CHARS:
        return False
    if line[-1] in ".,;" or line[0].islower():
        return False
    return bool(_HEADING_RE.search(line)) or line.isupper()


def _clean_title(line: str) -> str:
    title = re.sub(r"[\s:\-]+$", "", line)
    return re.sub(r"(?<=\w)-\s+(?=[A-Z])", "-", title).strip()


def _split_sentences(lines: list[str]) -> list[str]:
    flat = " ".join(lines)
    flat = re.sub(r"(?<=\w)-\s+(?=[A-Z])", "-", flat)
    return [part.strip() for part in _SPLIT_RE.split(flat) if part.strip()]


def _parse(text: str) -> tuple[list[str], list[dict]]:
    """Lines before the plan heading, and the plan's sections in order."""
    general: list[str] = []
    sections: list[dict] = []
    current: dict | None = None
    in_plan = _PLAN_DATE_RE.search(text) is None
    previous_complete = True

    for raw in text.splitlines():
        line = _BULLET_RE.sub("", raw.strip())
        if not line:
            continue
        if not in_plan:
            if _PLAN_DATE_RE.search(line):
                in_plan = True
                previous_complete = True
            else:
                general.append(line)
            continue
        if _is_heading(line, previous_complete):
            title = _clean_title(line)
            if title.lower().startswith("advisory"):
                break  # what follows is the list of control unit numbers
            current = {"title": title, "lines": []}
            sections.append(current)
            previous_complete = True
            continue
        if current is None:
            general.append(line)
        else:
            current["lines"].append(line)
        previous_complete = line[-1] in ".!?"

    return general, sections


def _clip(sentence: str) -> str:
    if len(sentence) <= MAX_SENTENCE_CHARS:
        return sentence
    return sentence[: MAX_SENTENCE_CHARS - 3].rstrip() + "..."


def _status(sentences: list[str]) -> str | None:
    """A label based only on words found in the section's own sentences."""
    joined = " ".join(sentences)
    if _CLOSED_RE.search(joined):
        return "closed"
    if _RESTRICT_RE.search(joined):
        return "restricted"
    if _ALLOWED_RE.search(joined):
        return "conditional" if _CONDITION_RE.search(joined) else "allowed"
    return None


def _contacts_start(text: str) -> int:
    """Where the control unit list begins: the last ADVISORY heading."""
    heads = list(_ADVISORY_HEAD_RE.finditer(text))
    if heads:
        return heads[-1].start()
    lowered = text.lower()
    for marker in ("control units", "units as under"):
        found = lowered.find(marker)
        if found != -1:
            return found
    return -1


def _contacts(text: str) -> list[dict]:
    start = _contacts_start(text)
    if start == -1:
        return []
    found = []
    for place, group in _CONTACT_RE.findall(text[start:]):
        numbers = []
        for part in group.split(","):
            if len(re.sub(r"\D", "", part)) < 3:
                continue
            label = re.sub(r"\s*-\s*", "-", " ".join(part.split()))
            numbers.append({"label": label, "tel": re.sub(r"\D", "", part)})
        if numbers:
            found.append({"place": place.strip(), "numbers": numbers})
    return found[:MAX_CONTACTS]


def summarize(text: str) -> dict:
    """One card per heading, general notes, and control unit numbers.

    Every sentence is copied as written. Nothing is rewritten.
    """
    general_lines, raw_sections = _parse(text)

    sections = []
    for item in raw_sections:
        sentences = _split_sentences(item["lines"])
        if not sentences:
            continue
        sections.append(
            {
                "title": item["title"],
                "status": _status(sentences),
                "sentences": [_clip(s) for s in sentences[:MAX_SECTION_SENTENCES]],
            }
        )
        if len(sections) == MAX_SECTIONS:
            break

    general = [
        _clip(s) for s in _split_sentences(general_lines) if _GENERAL_RE.search(s)
    ][:MAX_GENERAL]

    return {"sections": sections, "general": general, "contacts": _contacts(text)}


def _refresh_seconds() -> int:
    """Check more often while the new daily advisory is expected (3:00-4:30 pm IST)."""
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    minutes = now.hour * 60 + now.minute
    if 15 * 60 <= minutes < 16 * 60 + 30:
        return FAST_REFRESH_SECONDS
    return REFRESH_SECONDS


def refresh_if_stale(db: Session) -> None:
    global _last_attempt, _last_ok

    now = time.monotonic()
    if _last_attempt is not None and now - _last_attempt < _refresh_seconds():
        return
    if not _lock.acquire(blocking=False):
        return
    try:
        _last_attempt = now
        try:
            text = extract_text(fetch_pdf())
        except Exception:
            logger.warning("Road advisory refresh failed", exc_info=True)
            return
        if not text:
            logger.warning("Road advisory PDF had no readable text")
            return

        digest = hashlib.sha256(text.encode()).hexdigest()
        row = db.scalar(select(RoadAdvisory).where(RoadAdvisory.source_url == PDF_URL))
        if row is None:
            db.add(RoadAdvisory(source_url=PDF_URL, text=text, content_hash=digest))
        else:
            row.text = text
            row.content_hash = digest
            row.fetched_at = datetime.now(UTC)
        db.commit()
        _last_ok = datetime.now(UTC)
    finally:
        _lock.release()


def snapshot(db: Session) -> dict:
    row = db.scalar(select(RoadAdvisory).where(RoadAdvisory.source_url == PDF_URL))
    fetched = row.fetched_at if row is not None else None
    if fetched is not None and fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=UTC)
    stale = fetched is None or datetime.now(UTC) - fetched > timedelta(
        seconds=REFRESH_SECONDS * 3
    )

    if row is None:
        return {
            "source": SOURCE_NAME,
            "url": PDF_URL,
            "text": None,
            "summary": {"sections": [], "general": [], "contacts": []},
            "plan_date": None,
            "outdated": False,
            "fetched_at": None,
            "stale": stale,
        }

    plan = parse_plan_date(row.text)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    return {
        "source": SOURCE_NAME,
        "url": PDF_URL,
        "text": row.text,
        "summary": summarize(row.text),
        "plan_date": plan.isoformat() if plan else None,
        "outdated": plan is not None and plan < today,
        "fetched_at": row.fetched_at.isoformat(),
        "stale": stale,
    }
