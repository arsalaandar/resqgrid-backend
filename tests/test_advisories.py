from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from app.services import advisories

BASE = "https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier="


def gmt(delta_hours: float = 0) -> str:
    when = datetime.now(UTC) - timedelta(hours=delta_hours)
    return format_datetime(when, usegmt=True)


def sample_page() -> bytes:
    """Same shape as the live page: the first alert has no date before it."""
    return f"""<html><head><link href="feed.css" rel="stylesheet"></head><body>
<div id="logo"><a href="https://sachet.ndma.gov.in/x.xml">All India feed</a></div>
<dl>
<dd><a href="{BASE}jk-1">Avalanche is likely over Bandipora, Ganderbal, Kupwara.
</a></dd>
<dt><br><span class="comments">{gmt(30)}</span></dt>
<dd><a href="{BASE}pb-1">Dense Fog is likely over Patiala and Sangrur.</a></dd>
<dt><br><span class="comments">{gmt(5)}</span></dt>
<dd><a href="{BASE}jk-2">Heavy rain likely over Jammu and Samba in next 3 hours.
</a></dd>
<dt><br><span class="comments">{gmt(1)}</span></dt>
<dd><a href="javascript:alert(1)">Alert for Jammu and Kashmir region.</a></dd>
</dl></body></html>""".encode()


def sample_rss() -> bytes:
    return f"""<?xml version="1.0"?>
<rss version="2.0"><channel>
<item>
  <title>Snowfall likely over Kupwara.</title>
  <link>{BASE}jk-9</link>
  <pubDate>{gmt()}</pubDate>
</item>
</channel></rss>""".encode()


@pytest.fixture(autouse=True)
def fresh_state():
    advisories._last_attempt = None
    advisories._last_ok = None


def test_page_parse_keeps_only_jk_items_with_safe_links():
    items = advisories.parse_feed(sample_page())

    titles = [i["title"] for i in items]
    assert len(items) == 2
    assert any("Kupwara" in t for t in titles)
    assert any("Samba" in t for t in titles)
    assert not any("Patiala" in t for t in titles)
    assert all(i["source_url"].startswith("https://") for i in items)


def test_each_alert_gets_the_date_that_comes_before_it():
    items = {i["title"]: i for i in advisories.parse_feed(sample_page())}
    jammu = next(v for k, v in items.items() if "Samba" in k)
    undated = next(v for k, v in items.items() if "Kupwara" in k)

    age = datetime.now(UTC) - jammu["published_at"]
    assert timedelta(hours=4) < age < timedelta(hours=6)
    # No date before the first alert, so it is stored as just seen.
    assert datetime.now(UTC) - undated["published_at"] < timedelta(minutes=5)


def test_rss_xml_is_still_understood():
    items = advisories.parse_feed(sample_rss())

    assert len(items) == 1
    assert items[0]["districts"] == "Kupwara"


def test_xml_with_a_dtd_is_rejected():
    bad = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>'

    with pytest.raises(ValueError):
        advisories.parse_feed(bad)


def test_match_places_finds_district_and_region():
    districts, region = advisories.match_places("Rain in Srinagar and Jammu & Kashmir")

    assert "Srinagar" in districts
    assert region is True


@pytest.mark.asyncio
async def test_endpoint_returns_jk_alerts_and_survives_a_failed_fetch(
    auth_client, monkeypatch
):
    monkeypatch.setattr(advisories, "fetch_feed", sample_page)
    first = await auth_client.get("/api/v1/public/advisories")

    assert first.status_code == 200
    body = first.json()
    titles = [i["title"] for i in body["items"]]
    assert any("Kupwara" in t for t in titles)
    assert not any("Patiala" in t for t in titles)
    assert body["source"] == "NDMA SACHET"
    assert body["stale"] is False

    def broken():
        raise OSError("feed down")

    advisories._last_attempt = None
    monkeypatch.setattr(advisories, "fetch_feed", broken)
    second = await auth_client.get("/api/v1/public/advisories")

    assert second.status_code == 200
    assert any("Kupwara" in i["title"] for i in second.json()["items"])
