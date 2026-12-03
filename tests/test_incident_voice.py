import pytest

from app.core.config import settings
from app.core.security import create_access_token
from app.models.incident import Incident
from app.models.user import User

WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 64
MP4 = b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 64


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


def _incident(db_session, reporter, *, status="REPORTED"):
    incident = Incident(
        reporter_id=reporter.id,
        description="Flooding on the main road near the bridge.",
        latitude=34.0837,
        longitude=74.7973,
        district="Srinagar",
        tehsil="Srinagar North",
        status=status,
        departmental_details={},
    )
    db_session.add(incident)
    db_session.flush()
    return incident


def _upload(client, incident, user, data=WEBM, name="note.webm", mime="audio/webm"):
    return client.post(
        f"/api/v1/incidents/{incident.id}/voice",
        files={"file": (name, data, mime)},
        headers=_headers(user),
    )


@pytest.fixture
def storage(tmp_path, monkeypatch):
    folder = tmp_path / "voice"
    monkeypatch.setattr(settings, "VOICE_NOTE_STORAGE_DIR", str(folder))
    return folder


@pytest.fixture
def scene(db_session, storage):
    reporter = _user(db_session, "9400000001", "CITIZEN")
    stranger = _user(db_session, "9400000002", "CITIZEN")
    official = _user(
        db_session,
        "9400000003",
        "OFFICIAL",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar North",
    )
    far_official = _user(
        db_session,
        "9400000004",
        "OFFICIAL",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar South",
    )
    admin = _user(db_session, "9400000005", "ADMIN")
    incident = _incident(db_session, reporter)
    db_session.commit()
    return {
        "reporter": reporter,
        "stranger": stranger,
        "official": official,
        "far_official": far_official,
        "admin": admin,
        "incident": incident,
    }


@pytest.mark.asyncio
async def test_reporter_uploads_a_voice_message(auth_client, scene, storage):
    response = await _upload(auth_client, scene["incident"], scene["reporter"])

    assert response.status_code == 201
    body = response.json()
    assert body["content_type"] == "audio/webm"
    assert body["size_bytes"] == len(WEBM)
    assert "storage_key" not in body
    assert len(list(storage.iterdir())) == 1


@pytest.mark.asyncio
async def test_voice_message_can_be_added_to_a_draft(auth_client, db_session, scene):
    draft = _incident(db_session, scene["reporter"], status="DRAFT")
    db_session.commit()

    response = await _upload(auth_client, draft, scene["reporter"])

    assert response.status_code == 201


@pytest.mark.asyncio
async def test_mp4_audio_from_safari_is_accepted(auth_client, scene):
    response = await _upload(
        auth_client, scene["incident"], scene["reporter"], MP4, "n.m4a", "audio/mp4"
    )

    assert response.status_code == 201
    assert response.json()["content_type"] == "audio/mp4"


@pytest.mark.asyncio
async def test_the_file_content_decides_the_type_not_the_name(
    auth_client, scene, storage
):
    response = await _upload(
        auth_client,
        scene["incident"],
        scene["reporter"],
        b"<script>alert(1)</script>",
        "evil.webm",
        "audio/webm",
    )

    assert response.status_code == 415
    assert not storage.exists() or not list(storage.iterdir())


@pytest.mark.asyncio
async def test_empty_file_is_rejected(auth_client, scene):
    response = await _upload(auth_client, scene["incident"], scene["reporter"], b"")

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_oversized_file_is_rejected(auth_client, scene, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_NOTE_MAX_SIZE_BYTES", 100)

    response = await _upload(
        auth_client, scene["incident"], scene["reporter"], WEBM + b"\x00" * 100
    )

    assert response.status_code == 413


@pytest.mark.asyncio
async def test_only_one_voice_message_per_incident(auth_client, scene, storage):
    first = await _upload(auth_client, scene["incident"], scene["reporter"])
    second = await _upload(auth_client, scene["incident"], scene["reporter"])

    assert first.status_code == 201
    assert second.status_code == 409
    assert len(list(storage.iterdir())) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED"])
async def test_no_voice_message_after_officials_have_acted(
    auth_client, db_session, scene, status
):
    worked = _incident(db_session, scene["reporter"], status=status)
    db_session.commit()

    response = await _upload(auth_client, worked, scene["reporter"])

    assert response.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["stranger", "official", "admin"])
async def test_only_the_reporter_can_upload(auth_client, scene, who):
    response = await _upload(auth_client, scene["incident"], scene[who])

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_upload_requires_authentication(auth_client, scene):
    response = await auth_client.post(
        f"/api/v1/incidents/{scene['incident'].id}/voice",
        files={"file": ("n.webm", WEBM, "audio/webm")},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["reporter", "official", "admin"])
async def test_people_who_can_see_the_incident_can_listen(auth_client, scene, who):
    created = (await _upload(auth_client, scene["incident"], scene["reporter"])).json()
    base = f"/api/v1/incidents/{scene['incident'].id}/voice"

    listing = await auth_client.get(base, headers=_headers(scene[who]))
    audio = await auth_client.get(
        f"{base}/{created['id']}/audio", headers=_headers(scene[who])
    )

    assert listing.status_code == 200
    assert [n["id"] for n in listing.json()] == [created["id"]]
    assert audio.status_code == 200
    assert audio.content == WEBM
    assert audio.headers["content-type"] == "audio/webm"
    assert audio.headers["cache-control"] == "private, max-age=300"
    assert audio.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["stranger", "far_official"])
async def test_people_who_cannot_see_the_incident_cannot_listen(
    auth_client, scene, who
):
    created = (await _upload(auth_client, scene["incident"], scene["reporter"])).json()
    base = f"/api/v1/incidents/{scene['incident'].id}/voice"

    listing = await auth_client.get(base, headers=_headers(scene[who]))
    audio = await auth_client.get(
        f"{base}/{created['id']}/audio", headers=_headers(scene[who])
    )

    assert listing.status_code == 404
    assert audio.status_code == 404


@pytest.mark.asyncio
async def test_a_voice_message_cannot_be_read_through_another_incident(
    auth_client, db_session, scene
):
    created = (await _upload(auth_client, scene["incident"], scene["reporter"])).json()
    other = _incident(db_session, scene["reporter"])
    db_session.commit()

    response = await auth_client.get(
        f"/api/v1/incidents/{other.id}/voice/{created['id']}/audio",
        headers=_headers(scene["admin"]),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_missing_file_on_disk_is_a_404(auth_client, scene, storage):
    created = (await _upload(auth_client, scene["incident"], scene["reporter"])).json()
    for f in storage.iterdir():
        f.unlink()

    response = await auth_client.get(
        f"/api/v1/incidents/{scene['incident'].id}/voice/{created['id']}/audio",
        headers=_headers(scene["admin"]),
    )

    assert response.status_code == 404
