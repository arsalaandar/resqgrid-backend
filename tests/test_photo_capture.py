import json
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from PIL import Image

from app.core.security import create_access_token
from app.models.incident import Incident
from app.models.incident_photo import IncidentPhoto
from app.models.user import User
from app.services import incident_photo as photo_service

LATITUDE = 34.0837
LONGITUDE = 74.7973


def plain_jpeg(shade):
    """A JPEG with no EXIF at all, like a canvas capture. Each shade differs."""
    buffer = BytesIO()
    Image.new("RGB", (20, 20), color=(shade, 40, 40)).save(buffer, format="JPEG")
    return buffer.getvalue()


def capture(**overrides):
    values = {
        "latitude": LATITUDE,
        "longitude": LONGITUDE,
        "accuracy_m": 12.0,
        "captured_at": datetime.now(UTC).isoformat(),
    }
    values.update(overrides)
    return values


def files(count=3):
    return [
        ("files", (f"p{i}.jpg", plain_jpeg(i * 50), "image/jpeg")) for i in range(count)
    ]


def headers_for(user):
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


@pytest.fixture
def citizen(db_session):
    user = User(
        phone="+919100000711",
        role="CITIZEN",
        is_active=True,
        is_verified=True,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture
def draft_incident(db_session, citizen):
    incident = Incident(
        reporter_id=citizen.id,
        description="Flood water has entered the residential area.",
        latitude=LATITUDE,
        longitude=LONGITUDE,
        district="Srinagar",
        tehsil="Srinagar North",
        status="DRAFT",
        departmental_details={},
    )
    db_session.add(incident)
    db_session.flush()
    db_session.commit()
    return incident


@pytest.fixture
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(
        photo_service.settings, "INCIDENT_PHOTO_STORAGE_DIR", str(tmp_path)
    )
    return tmp_path


@pytest.fixture(autouse=True)
def camera_only(monkeypatch):
    monkeypatch.setattr(
        photo_service.settings, "INCIDENT_PHOTO_ALLOW_EXIF_UPLOAD", False
    )


async def post_photos(client, user, incident, captures, photo_files=None):
    data = {} if captures is None else {"captures": json.dumps(captures)}
    return await client.post(
        f"/api/v1/incidents/{incident.id}/photos",
        headers=headers_for(user),
        files=photo_files or files(),
        data=data,
    )


@pytest.mark.asyncio
async def test_camera_photos_are_accepted_and_the_capture_is_stored(
    auth_client, db_session, citizen, draft_incident, storage
):
    response = await post_photos(
        auth_client, citizen, draft_incident, [capture(), capture(), capture()]
    )

    assert response.status_code == 201
    records = db_session.query(IncidentPhoto).all()
    assert len(records) == 3
    assert {r.source for r in records} == {"camera"}
    assert all(r.capture_accuracy_m == 12.0 for r in records)
    assert all(r.captured_at is not None for r in records)
    db_session.refresh(draft_incident)
    assert draft_incident.status == "REPORTED"


@pytest.mark.asyncio
async def test_photo_without_capture_details_is_refused(
    auth_client, citizen, draft_incident, storage
):
    response = await post_photos(auth_client, citizen, draft_incident, None)

    assert response.status_code == 422
    assert "in-app camera" in response.json()["detail"]
    assert list(storage.iterdir()) == []


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"latitude": LATITUDE + 0.01}, "too far"),
        ({"accuracy_m": 120.0}, "GPS signal is too weak"),
        (
            {"captured_at": (datetime.now(UTC) - timedelta(hours=2)).isoformat()},
            "too long ago",
        ),
        (
            {"captured_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
            "in the future",
        ),
        ({"captured_at": "2026-01-01T10:00:00"}, "time zone"),
    ],
)
@pytest.mark.asyncio
async def test_bad_capture_is_refused_and_nothing_is_kept(
    auth_client, db_session, citizen, draft_incident, storage, override, message
):
    captures = [capture(), capture(**override), capture()]

    response = await post_photos(auth_client, citizen, draft_incident, captures)

    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert list(storage.iterdir()) == []
    db_session.refresh(draft_incident)
    assert draft_incident.status == "DRAFT"


@pytest.mark.parametrize(
    "bad_captures",
    [
        [capture(), capture()],  # one short
        [capture()] * 4,  # one too many
        [capture(), capture(), {"latitude": 1}],  # missing fields
        [capture(), capture(), capture(extra="x")],  # unknown field
        [capture(), capture(), capture(latitude=95)],  # out of range
        [capture(), capture(), capture(accuracy_m=-1)],
    ],
)
@pytest.mark.asyncio
async def test_malformed_capture_details_are_refused(
    auth_client, citizen, draft_incident, storage, bad_captures
):
    response = await post_photos(auth_client, citizen, draft_incident, bad_captures)

    assert response.status_code == 422
    assert list(storage.iterdir()) == []


@pytest.mark.asyncio
async def test_capture_details_that_are_not_json_are_refused(
    auth_client, citizen, draft_incident, storage
):
    response = await auth_client.post(
        f"/api/v1/incidents/{draft_incident.id}/photos",
        headers=headers_for(citizen),
        files=files(),
        data={"captures": "not json"},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_the_same_photo_added_twice_is_refused(
    auth_client, citizen, draft_incident, storage
):
    same = plain_jpeg(10)
    photo_files = [("files", (f"p{i}.jpg", same, "image/jpeg")) for i in range(3)]

    response = await post_photos(
        auth_client,
        citizen,
        draft_incident,
        [capture(), capture(), capture()],
        photo_files,
    )

    assert response.status_code == 422
    assert "more than once" in response.json()["detail"]
    assert list(storage.iterdir()) == []
