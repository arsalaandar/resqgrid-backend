import pytest

from app.core.security import create_access_token
from app.models.incident import Incident
from app.models.user import User


def make_user(db_session, phone, role, **extra):
    user = User(
        phone=phone,
        role=role,
        is_active=True,
        is_verified=True,
        must_change_password=False,
        **extra,
    )
    db_session.add(user)
    db_session.flush()
    return user


def make_incident(db_session, reporter, status="REPORTED", **overrides):
    values = {
        "reporter_id": reporter.id,
        "description": "Flood water has entered the residential area.",
        "latitude": 34.0837,
        "longitude": 74.7973,
        "district": "Srinagar",
        "tehsil": "Srinagar North",
        "status": status,
        "departmental_details": {},
    }
    values.update(overrides)
    incident = Incident(**values)
    db_session.add(incident)
    db_session.flush()
    return incident


def headers(user):
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def citizen(db_session):
    return make_user(db_session, "+919100000901", "CITIZEN")


@pytest.fixture
def official(db_session):
    return make_user(
        db_session,
        "+919100000902",
        "OFFICIAL",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar North",
    )


@pytest.mark.asyncio
async def test_counts_only_reported_incidents_in_the_officials_area(
    auth_client, db_session, citizen, official
):
    mine = make_incident(db_session, citizen)
    make_incident(db_session, citizen, status="DRAFT")
    make_incident(db_session, citizen, status="ACKNOWLEDGED")
    make_incident(db_session, citizen, tehsil="Srinagar South")
    make_incident(db_session, citizen, district="Baramulla")

    response = await auth_client.get(
        "/api/v1/incidents/assigned/summary", headers=headers(official)
    )

    assert response.status_code == 200
    assert response.json() == {"new_count": 1, "latest_id": mine.id}


@pytest.mark.asyncio
async def test_does_not_count_the_officials_own_reports(
    auth_client, db_session, official
):
    make_incident(db_session, official)

    response = await auth_client.get(
        "/api/v1/incidents/assigned/summary", headers=headers(official)
    )

    assert response.json() == {"new_count": 0, "latest_id": None}


@pytest.mark.asyncio
async def test_citizen_cannot_use_the_summary(auth_client, citizen):
    response = await auth_client.get(
        "/api/v1/incidents/assigned/summary", headers=headers(citizen)
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_summary_requires_sign_in(auth_client):
    response = await auth_client.get("/api/v1/incidents/assigned/summary")

    assert response.status_code in (401, 403)
