from io import BytesIO

import pytest
from PIL import Image

from app.core.config import settings
from app.core.security import create_access_token
from app.models.incident import Incident
from app.models.incident_photo import IncidentPhoto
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


def _jpeg_bytes():
    buffer = BytesIO()
    Image.new("RGB", (40, 30), (20, 90, 140)).save(buffer, format="JPEG")
    return buffer.getvalue()


def _incident(db_session, reporter, *, status="REPORTED", tehsil="Srinagar North"):
    incident = Incident(
        reporter_id=reporter.id,
        description="Flooding on the main road near the bridge.",
        latitude=34.0837,
        longitude=74.7973,
        district="Srinagar",
        tehsil=tehsil,
        status=status,
        departmental_details={},
    )
    db_session.add(incident)
    db_session.flush()
    return incident


def _photo(db_session, incident, storage_dir, *, key="abc123.jpg", write=True):
    if write:
        storage_dir.mkdir(parents=True, exist_ok=True)
        (storage_dir / key).write_bytes(_jpeg_bytes())
    photo = IncidentPhoto(
        incident_id=incident.id,
        storage_key=key,
        original_filename="scene.jpg",
        content_type="image/jpeg",
        size_bytes=len(_jpeg_bytes()),
    )
    db_session.add(photo)
    db_session.flush()
    return photo


@pytest.fixture
def storage(tmp_path, monkeypatch):
    folder = tmp_path / "photos"
    monkeypatch.setattr(settings, "INCIDENT_PHOTO_STORAGE_DIR", str(folder))
    return folder


@pytest.fixture
def scene(db_session, storage):
    reporter = _user(db_session, "9300000001", "CITIZEN")
    stranger = _user(db_session, "9300000002", "CITIZEN")
    local_official = _user(
        db_session,
        "9300000003",
        "OFFICIAL",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar North",
    )
    far_official = _user(
        db_session,
        "9300000004",
        "OFFICIAL",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar South",
    )
    admin = _user(db_session, "9300000005", "ADMIN")
    incident = _incident(db_session, reporter)
    photo = _photo(db_session, incident, storage)
    db_session.commit()
    return {
        "reporter": reporter,
        "stranger": stranger,
        "local_official": local_official,
        "far_official": far_official,
        "admin": admin,
        "incident": incident,
        "photo": photo,
    }


def _list_url(scene):
    return f"/api/v1/incidents/{scene['incident'].id}/photos"


def _image_url(scene):
    return f"{_list_url(scene)}/{scene['photo'].id}/image"


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["reporter", "local_official", "admin"])
async def test_people_who_can_see_the_incident_can_list_its_photos(
    auth_client, scene, who
):
    response = await auth_client.get(_list_url(scene), headers=_headers(scene[who]))

    assert response.status_code == 200
    photos = response.json()
    assert len(photos) == 1
    assert photos[0]["id"] == scene["photo"].id
    assert photos[0]["original_filename"] == "scene.jpg"
    assert photos[0]["content_type"] == "image/jpeg"
    assert "created_at" in photos[0]
    # The storage key is an internal detail and must never be exposed.
    assert "storage_key" not in photos[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["stranger", "far_official"])
async def test_people_who_cannot_see_the_incident_get_404_for_its_photos(
    auth_client, scene, who
):
    listing = await auth_client.get(_list_url(scene), headers=_headers(scene[who]))
    image = await auth_client.get(_image_url(scene), headers=_headers(scene[who]))

    assert listing.status_code == 404
    assert image.status_code == 404


@pytest.mark.asyncio
async def test_photo_routes_require_authentication(auth_client, scene):
    assert (await auth_client.get(_list_url(scene))).status_code == 401
    assert (await auth_client.get(_image_url(scene))).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["reporter", "local_official", "admin"])
async def test_image_endpoint_returns_the_stored_bytes_with_private_headers(
    auth_client, scene, who
):
    response = await auth_client.get(_image_url(scene), headers=_headers(scene[who]))

    assert response.status_code == 200
    assert response.content == _jpeg_bytes()
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "private, max-age=300"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_another_officials_draft_photos_stay_hidden(
    auth_client, db_session, storage, scene
):
    draft = _incident(db_session, scene["reporter"], status="DRAFT")
    photo = _photo(db_session, draft, storage, key="draft1.jpg")
    db_session.commit()

    url = f"/api/v1/incidents/{draft.id}/photos/{photo.id}/image"
    response = await auth_client.get(url, headers=_headers(scene["local_official"]))

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_photo_cannot_be_read_through_a_different_incident(
    auth_client, db_session, storage, scene
):
    other = _incident(db_session, scene["reporter"])
    db_session.commit()

    url = f"/api/v1/incidents/{other.id}/photos/{scene['photo'].id}/image"
    response = await auth_client.get(url, headers=_headers(scene["admin"]))

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_missing_file_on_disk_is_a_404_not_a_server_error(
    auth_client, db_session, storage, scene
):
    ghost = _photo(db_session, scene["incident"], storage, key="gone.jpg", write=False)
    db_session.commit()

    url = f"/api/v1/incidents/{scene['incident'].id}/photos/{ghost.id}/image"
    response = await auth_client.get(url, headers=_headers(scene["admin"]))

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_storage_key_cannot_escape_the_photo_folder(
    auth_client, db_session, storage, tmp_path, scene
):
    (tmp_path / "secret.txt").write_text("not a photo")
    sneaky = _photo(
        db_session, scene["incident"], storage, key="../secret.txt", write=False
    )
    db_session.commit()

    url = f"/api/v1/incidents/{scene['incident'].id}/photos/{sneaky.id}/image"
    response = await auth_client.get(url, headers=_headers(scene["admin"]))

    assert response.status_code == 404
    assert b"not a photo" not in response.content


@pytest.mark.asyncio
async def test_unknown_incident_or_photo_is_404(auth_client, scene):
    headers = _headers(scene["admin"])

    assert (
        await auth_client.get("/api/v1/incidents/999999/photos", headers=headers)
    ).status_code == 404

    url = f"/api/v1/incidents/{scene['incident'].id}/photos/999999/image"
    assert (await auth_client.get(url, headers=headers)).status_code == 404
