import pytest
from sqlalchemy import select

from app.core.security import create_access_token
from app.models.incident import Incident
from app.models.incident_update import IncidentUpdate
from app.models.user import User


def _user(db_session, phone, role, **overrides):
    user = User(
        phone=phone,
        role=role,
        is_active=True,
        is_verified=True,
        must_change_password=False,
        token_version=0,
        **overrides,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _headers(user):
    return {"Authorization": f"Bearer {create_access_token(user.id, 0)}"}


@pytest.fixture
def scene(db_session):
    reporter = _user(db_session, "9400000001", "CITIZEN")
    official = _user(
        db_session,
        "9400000002",
        "OFFICIAL",
        designation="Tehsildar",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar North",
    )
    far_official = _user(
        db_session,
        "9400000003",
        "OFFICIAL",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar South",
    )
    admin = _user(db_session, "9400000004", "ADMIN", designation="Administrator")
    unassigned = _user(db_session, "9400000005", "OFFICIAL")

    incident = Incident(
        reporter_id=reporter.id,
        description="Flooding on the main road near the bridge.",
        latitude=34.0837,
        longitude=74.7973,
        district="Srinagar",
        tehsil="Srinagar North",
        status="REPORTED",
        departmental_details={},
    )
    db_session.add(incident)
    db_session.commit()

    return {
        "reporter": reporter,
        "official": official,
        "far_official": far_official,
        "admin": admin,
        "unassigned": unassigned,
        "incident": incident,
    }


def _status_url(scene):
    return f"/api/v1/incidents/{scene['incident'].id}/status"


def _notes_url(scene):
    return f"/api/v1/incidents/{scene['incident'].id}/notes"


def _updates_url(scene):
    return f"/api/v1/incidents/{scene['incident'].id}/updates"


async def _move(client, scene, who, new_status, **extra):
    return await client.post(
        _status_url(scene),
        headers=_headers(scene[who]),
        json={"status": new_status, **extra},
    )


# --- status changes ---------------------------------------------------------


@pytest.mark.asyncio
async def test_official_in_jurisdiction_acknowledges_and_it_is_recorded(
    auth_client, db_session, scene
):
    response = await _move(
        auth_client, scene, "official", "ACKNOWLEDGED", note="  Team on the way. "
    )

    assert response.status_code == 200
    assert response.json()["status"] == "ACKNOWLEDGED"

    entries = db_session.scalars(select(IncidentUpdate)).all()
    assert len(entries) == 1
    entry = entries[0]
    assert entry.kind == "STATUS_CHANGE"
    assert entry.from_status == "REPORTED"
    assert entry.to_status == "ACKNOWLEDGED"
    assert entry.note == "Team on the way."
    assert entry.author_id == scene["official"].id


@pytest.mark.asyncio
async def test_full_lifecycle_including_reopening(auth_client, scene):
    for who, target in [
        ("official", "ACKNOWLEDGED"),
        ("official", "IN_PROGRESS"),
        ("admin", "RESOLVED"),
        ("official", "IN_PROGRESS"),
    ]:
        response = await _move(auth_client, scene, who, target)
        assert response.status_code == 200, (target, response.text)
        assert response.json()["status"] == target


@pytest.mark.asyncio
async def test_acknowledged_can_be_resolved_directly(auth_client, scene):
    await _move(auth_client, scene, "official", "ACKNOWLEDGED")
    response = await _move(auth_client, scene, "official", "RESOLVED")

    assert response.status_code == 200
    assert response.json()["status"] == "RESOLVED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("REPORTED", "RESOLVED"),
        ("REPORTED", "IN_PROGRESS"),
        ("ACKNOWLEDGED", "ACKNOWLEDGED"),
        ("IN_PROGRESS", "ACKNOWLEDGED"),
        ("RESOLVED", "ACKNOWLEDGED"),
        ("RESOLVED", "RESOLVED"),
    ],
)
async def test_invalid_transitions_are_refused_and_change_nothing(
    auth_client, db_session, scene, start, target
):
    scene["incident"].status = start
    db_session.commit()

    response = await _move(auth_client, scene, "official", target)

    assert response.status_code == 409
    assert start in response.json()["detail"]
    db_session.refresh(scene["incident"])
    assert scene["incident"].status == start
    assert db_session.scalars(select(IncidentUpdate)).all() == []


@pytest.mark.asyncio
async def test_a_draft_cannot_be_worked(auth_client, db_session, scene):
    scene["incident"].status = "DRAFT"
    scene["incident"].reporter_id = scene["official"].id  # their own draft
    db_session.commit()

    status_response = await _move(auth_client, scene, "official", "ACKNOWLEDGED")
    note_response = await auth_client.post(
        _notes_url(scene), headers=_headers(scene["official"]), json={"note": "hi"}
    )

    assert status_response.status_code == 409
    assert note_response.status_code == 409
    assert "draft" in status_response.json()["detail"]


@pytest.mark.asyncio
async def test_admin_can_work_any_incident(auth_client, scene):
    response = await _move(auth_client, scene, "admin", "ACKNOWLEDGED")
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_official_outside_the_tehsil_cannot_touch_it(auth_client, scene):
    response = await _move(auth_client, scene, "far_official", "ACKNOWLEDGED")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_official_without_jurisdiction_is_refused(auth_client, scene):
    response = await _move(auth_client, scene, "unassigned", "ACKNOWLEDGED")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_citizens_cannot_change_status_or_add_notes(auth_client, scene):
    headers = _headers(scene["reporter"])

    status_response = await auth_client.post(
        _status_url(scene), headers=headers, json={"status": "ACKNOWLEDGED"}
    )
    note_response = await auth_client.post(
        _notes_url(scene), headers=headers, json={"note": "please hurry"}
    )
    timeline_response = await auth_client.get(_updates_url(scene), headers=headers)

    assert status_response.status_code == 403
    assert note_response.status_code == 403
    assert timeline_response.status_code == 403


@pytest.mark.asyncio
async def test_workflow_routes_require_authentication(auth_client, scene):
    assert (
        await auth_client.post(_status_url(scene), json={"status": "ACKNOWLEDGED"})
    ).status_code == 401
    assert (
        await auth_client.post(_notes_url(scene), json={"note": "x"})
    ).status_code == 401
    assert (await auth_client.get(_updates_url(scene))).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["DRAFT", "REPORTED", "CLOSED", "", "acknowledged"])
async def test_only_workflow_statuses_are_accepted(auth_client, scene, bad):
    response = await _move(auth_client, scene, "official", bad)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_status_payload_rejects_unknown_fields_and_long_notes(auth_client, scene):
    extra = await _move(auth_client, scene, "official", "ACKNOWLEDGED", reporter_id=1)
    long_note = await _move(
        auth_client, scene, "official", "ACKNOWLEDGED", note="x" * 2001
    )

    assert extra.status_code == 422
    assert long_note.status_code == 422


@pytest.mark.asyncio
async def test_blank_status_note_is_stored_as_no_note(auth_client, db_session, scene):
    response = await _move(auth_client, scene, "official", "ACKNOWLEDGED", note="   ")

    assert response.status_code == 200
    assert db_session.scalars(select(IncidentUpdate)).one().note is None


# --- notes and timeline -----------------------------------------------------


@pytest.mark.asyncio
async def test_staff_add_notes_and_read_the_timeline_oldest_first(auth_client, scene):
    first = await auth_client.post(
        _notes_url(scene),
        headers=_headers(scene["official"]),
        json={"note": "  Road is closed at the bridge. "},
    )
    assert first.status_code == 201
    assert first.json()["kind"] == "NOTE"
    assert first.json()["note"] == "Road is closed at the bridge."

    await _move(
        auth_client, scene, "admin", "ACKNOWLEDGED", note="Seen by control room"
    )

    timeline = await auth_client.get(
        _updates_url(scene), headers=_headers(scene["official"])
    )

    assert timeline.status_code == 200
    entries = timeline.json()
    assert [e["kind"] for e in entries] == ["NOTE", "STATUS_CHANGE"]
    assert entries[0]["author_role"] == "OFFICIAL"
    assert entries[0]["author_designation"] == "Tehsildar"
    assert entries[1]["from_status"] == "REPORTED"
    assert entries[1]["to_status"] == "ACKNOWLEDGED"
    assert entries[1]["author_role"] == "ADMIN"
    # Colleagues are identified by role and designation, not phone number.
    assert all("phone" not in e for e in entries)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body", [{"note": ""}, {"note": "   "}, {}, {"note": "x" * 2001}]
)
async def test_bad_notes_are_rejected(auth_client, scene, body):
    response = await auth_client.post(
        _notes_url(scene), headers=_headers(scene["official"]), json=body
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_timeline_is_hidden_from_officials_outside_the_tehsil(auth_client, scene):
    response = await auth_client.get(
        _updates_url(scene), headers=_headers(scene["far_official"])
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_citizen_sees_the_new_status_on_their_own_incident(auth_client, scene):
    await _move(auth_client, scene, "official", "ACKNOWLEDGED")

    response = await auth_client.get(
        f"/api/v1/incidents/{scene['incident'].id}",
        headers=_headers(scene["reporter"]),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "ACKNOWLEDGED"
