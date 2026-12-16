from datetime import date

import pytest

from app.services import road_advisory
from app.services.road_advisory import summarize

SAMPLE = """From 09-12-2026, 1600 hrs to 10-12-2026, 1600 hrs, slow traffic movement
was observed on NH-44 due to single-lane stretch between Marog and Kishtwari Pather.
Night travel should be avoided on Jammu-Srinagar NHW due to landslides.
Kashmir bound tankers shall remain restricted between 0700 hrs and 1900 hrs.
TRAFFIC PLAN & ADVISORY FOR 11-12-2026: -
Jammu-Srinagar NHW (NH-44)
Subject to fair weather and better road conditions, LMVs Passenger/HPVs shall be
allowed from both sides on Jammu-Srinagar NHW (NH44) viz from Jammu towards Srinagar
and vice-versa. Commuters are advised to follow lane discipline.
Army/SFs Convoy Movement: -
Subject to fair weather and good road condition, Security Forces vehicles shall be
allowed from both sides on Jammu-Srinagar NHW (NH-44) viz Jammu towards Srinagar.
Kishtwar- Sinthan- Anantnag NH-244: -
In view of the adverse weather conditions, vehicular movement on Kishtwar-Sinthan-
Anantnag Road shall remain suspended as a precautionary measure, in accordance with
the order issued by the SDM Chatroo vide No. SDM/C/2026-27/1224-32 dated 04-12-2026.
SSG ROAD
SSG road is temporarily closed for vehicular movement due to snow accumulation at
Zoji La axis.
Mughal Road (NH-701A): -
Mughal road is temporarily closed for vehicular movement due to snow accumulation at
Peer Ki Gali.
ADVISORY:-
People are advised to undertake journey only after confirming status of the road from
Traffic control units as under: -
• Jammu (0191-2459048, 0191- 2740550, 9419147732, 103)
• Srinagar (0194-2450022, 2485396, 18001807091, 103)
• Ramban (9419993745, 1800-180-7043)
• Udhampur (8491928625)
"""

NEW_ROAD = """TRAFFIC PLAN & ADVISORY FOR 12-12-2026: -
Gurez Road: -
Gurez road is closed for traffic due to snowfall at Razdan Pass.
Bandipora-Sopore Road
Traffic is open and moving normally.
"""


@pytest.fixture(autouse=True)
def fresh_state():
    road_advisory._last_attempt = None
    road_advisory._last_ok = None


def sections_by_title(text=SAMPLE):
    return {s["title"]: s for s in road_advisory.summarize(text)["sections"]}


def test_plan_date_is_read_from_the_heading():
    assert road_advisory.parse_plan_date(SAMPLE) == date(2026, 12, 11)


def test_missing_or_invalid_plan_date_is_none():
    assert road_advisory.parse_plan_date("No heading here") is None
    assert road_advisory.parse_plan_date("ADVISORY FOR 31-02-2026") is None


def test_every_heading_in_the_plan_becomes_a_card_in_order():
    titles = [s["title"] for s in road_advisory.summarize(SAMPLE)["sections"]]

    assert titles == [
        "Jammu-Srinagar NHW (NH-44)",
        "Army/SFs Convoy Movement",
        "Kishtwar-Sinthan-Anantnag NH-244",
        "SSG ROAD",
        "Mughal Road (NH-701A)",
    ]


def test_status_comes_from_the_words_in_each_section():
    sections = sections_by_title()

    assert sections["Mughal Road (NH-701A)"]["status"] == "closed"
    assert sections["SSG ROAD"]["status"] == "closed"
    assert sections["Kishtwar-Sinthan-Anantnag NH-244"]["status"] == "closed"
    assert sections["Jammu-Srinagar NHW (NH-44)"]["status"] == "conditional"
    assert sections["Army/SFs Convoy Movement"]["status"] == "conditional"


def test_a_road_nobody_listed_still_gets_a_card():
    sections = sections_by_title(NEW_ROAD)

    assert set(sections) == {"Gurez Road", "Bandipora-Sopore Road"}
    assert sections["Gurez Road"]["status"] == "closed"
    assert sections["Bandipora-Sopore Road"]["status"] == "allowed"


def test_sentences_are_copied_without_headings_stuck_on():
    sections = sections_by_title()
    mughal = sections["Mughal Road (NH-701A)"]["sentences"]
    ndu = sections["Kishtwar-Sinthan-Anantnag NH-244"]["sentences"][0]

    assert mughal[0].startswith("Mughal road is temporarily closed")
    assert "SDM/C/2026-27/1224-32" in ndu  # not cut off after "No."
    assert "Sinthan-Anantnag" in ndu


def test_general_notes_keep_restrictions_from_before_the_plan():
    general = road_advisory.summarize(SAMPLE)["general"]

    assert any("tankers" in s for s in general)
    assert any("Night travel" in s for s in general)
    assert not any("slow traffic" in s for s in general)


def test_control_unit_numbers_are_extracted():
    summary = road_advisory.summarize(SAMPLE)
    contacts = {c["place"]: c["numbers"] for c in summary["contacts"]}

    assert {"Jammu", "Srinagar", "Ramban", "Udhampur"} <= set(contacts)
    ramban = {n["label"]: n["tel"] for n in contacts["Ramban"]}
    assert ramban["9419993745"] == "9419993745"
    assert ramban["1800-180-7043"] == "18001807043"
    jammu = {n["label"]: n["tel"] for n in contacts["Jammu"]}
    assert jammu["0191-2740550"] == "01912740550"


def test_text_with_nothing_to_find_gives_an_empty_summary():
    summary = road_advisory.summarize("Nothing about any road here.")

    assert summary == {"sections": [], "general": [], "contacts": []}


@pytest.mark.asyncio
async def test_endpoint_returns_text_summary_and_plan_date(auth_client, monkeypatch):
    monkeypatch.setattr(road_advisory, "fetch_pdf", lambda: b"%PDF-1.4 fake")
    monkeypatch.setattr(road_advisory, "extract_text", lambda data: SAMPLE)

    response = await auth_client.get("/api/v1/public/road-advisory")

    assert response.status_code == 200
    body = response.json()
    assert "Mughal" in body["text"]
    assert body["plan_date"] == "2026-12-11"
    assert body["source"] == "J&K Traffic Police"
    assert any(s["status"] == "closed" for s in body["summary"]["sections"])
    assert body["url"].startswith("https://trafficpolice.jk.gov.in/")


@pytest.mark.asyncio
async def test_failed_fetch_keeps_the_last_good_copy(auth_client, monkeypatch):
    monkeypatch.setattr(road_advisory, "fetch_pdf", lambda: b"%PDF-1.4 fake")
    monkeypatch.setattr(road_advisory, "extract_text", lambda data: SAMPLE)
    await auth_client.get("/api/v1/public/road-advisory")

    def broken():
        raise OSError("site down")

    road_advisory._last_attempt = None
    monkeypatch.setattr(road_advisory, "fetch_pdf", broken)
    response = await auth_client.get("/api/v1/public/road-advisory")

    assert response.status_code == 200
    assert "Mughal" in response.json()["text"]


CONTACTS_LAYOUT = """ADVISORY:-
People are advised to undertake journey only after confirming status of the road
units as under: -
•
Jammu (0191-2459048, 0191- 2740550, 9419147732, 103)
• Srinagar (0194-2450022, 2485396, 18001807091, 103)
• Ramban (9419993745, 1800-180-7043)
• Udhampur (8491928625)
• PCR Kishtwar (9906154100)
• PCR Kargil (9541902330, 9541902331)
"""


def test_control_unit_numbers_follow_the_advisory_heading():
    contacts = summarize(CONTACTS_LAYOUT)["contacts"]

    assert [c["place"] for c in contacts] == [
        "Jammu",
        "Srinagar",
        "Ramban",
        "Udhampur",
        "PCR Kishtwar",
        "PCR Kargil",
    ]
    jammu = contacts[0]["numbers"]
    assert jammu[1] == {"label": "0191-2740550", "tel": "01912740550"}
    assert jammu[3] == {"label": "103", "tel": "103"}
    assert contacts[2]["numbers"][1]["tel"] == "18001807043"
