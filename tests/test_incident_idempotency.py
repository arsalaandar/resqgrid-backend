from datetime import UTC, datetime

import pytest

from app.core.security import create_access_token
from app.models.user import User
from app.schemas.incident import IncidentCreate
from app.services import incident as incident_service
from app.services.incident import create_incident_once

KEY = "report-key-0001"


def _user(db_session, phone):
    user = User(
        phone=phone,
        role="CITIZEN",
        is_active=True,
        is_verified=True,
        must_change_password=False,
        token_version=0,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _headers(user, key=None):
    headers = {"Authorization": f"Bearer {create_access_token(user.id, 0)}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _payload(**overrides):
    body = {
        "incident_category": "Flood",
        "is_drill": False,
        "incident_datetime": datetime.now(UTC).isoformat(),
        "district": "Srinagar",
        "tehsil": "Srinagar North",
        "description": "Flood water has entered the residential area.",
        "latitude": 34.0837,
        "longitude": 74.7973,
        "damage_situation": "Moderate",
        "severity_level": "L1",
        "additional_remarks": "Immediate assessment required.",
        "departmental_details": {},
    }
    body.update(overrides)
    return body


@pytest.fixture
def people(db_session):
    first = _user(db_session, "9500000001")
    second = _user(db_session, "9500000002")
    db_session.commit()
    return first, second


async def _my_incidents(client, user):
    response = await client.get("/api/v1/incidents/my", headers=_headers(user))
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
async def test_retry_with_the_same_key_returns_the_same_incident(auth_client, people):
    user, _ = people
    body = _payload()

    first = await auth_client.post(
        "/api/v1/incidents", headers=_headers(user, KEY), json=body
    )
    second = await auth_client.post(
        "/api/v1/incidents", headers=_headers(user, KEY), json=body
    )

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert len(await _my_incidents(auth_client, user)) == 1


@pytest.mark.asyncio
async def test_same_key_with_different_data_is_refused(auth_client, people):
    user, _ = people

    first = await auth_client.post(
        "/api/v1/incidents", headers=_headers(user, KEY), json=_payload()
    )
    second = await auth_client.post(
        "/api/v1/incidents",
        headers=_headers(user, KEY),
        json=_payload(description="A completely different report."),
    )

    assert first.status_code == 201
    assert second.status_code == 409
    assert len(await _my_incidents(auth_client, user)) == 1


@pytest.mark.asyncio
async def test_keys_are_separate_for_each_user(auth_client, people):
    first_user, second_user = people
    body = _payload()

    one = await auth_client.post(
        "/api/v1/incidents", headers=_headers(first_user, KEY), json=body
    )
    two = await auth_client.post(
        "/api/v1/incidents", headers=_headers(second_user, KEY), json=body
    )

    assert one.status_code == 201
    assert two.status_code == 201
    assert one.json()["id"] != two.json()["id"]


@pytest.mark.asyncio
async def test_without_a_key_every_request_creates_an_incident(auth_client, people):
    user, _ = people

    first = await auth_client.post(
        "/api/v1/incidents", headers=_headers(user), json=_payload()
    )
    second = await auth_client.post(
        "/api/v1/incidents", headers=_headers(user), json=_payload()
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] != second.json()["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key",
    ["short", "has spaces in it", "x" * 65, "bad/key/chars"],
)
async def test_malformed_keys_are_rejected(auth_client, people, key):
    user, _ = people

    response = await auth_client.post(
        "/api/v1/incidents", headers=_headers(user, key), json=_payload()
    )

    assert response.status_code == 422
    assert await _my_incidents(auth_client, user) == []


@pytest.mark.asyncio
async def test_the_key_is_never_returned_to_clients(auth_client, people):
    user, _ = people

    response = await auth_client.post(
        "/api/v1/incidents", headers=_headers(user, KEY), json=_payload()
    )

    assert "idempotency_key" not in response.json()
    assert "idempotency_hash" not in response.json()


def test_losing_a_race_returns_the_winners_incident(db_session, people, monkeypatch):
    user, _ = people
    body = IncidentCreate(**_payload())

    winner, created = create_incident_once(db_session, user.id, body, KEY)
    assert created is True

    # Make the first lookup miss, as if another request had not committed yet,
    # so the insert runs into the unique constraint.
    real_lookup = incident_service._find_by_key
    calls = {"count": 0}

    def blind_the_first_lookup(db, reporter_id, key):
        calls["count"] += 1
        return None if calls["count"] == 1 else real_lookup(db, reporter_id, key)

    monkeypatch.setattr(incident_service, "_find_by_key", blind_the_first_lookup)

    again, created = create_incident_once(db_session, user.id, body, KEY)

    assert created is False
    assert again.id == winner.id
