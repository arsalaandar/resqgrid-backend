import pytest

from app.core.passwords import hash_password
from app.core.security import create_access_token
from app.models.user import User

PASSWORD = "CorrectHorse#2026"


@pytest.fixture
def official(db_session):
    user = User(
        phone="+919600000001",
        role="OFFICIAL",
        password_hash=hash_password(PASSWORD),
        designation="Tehsildar",
        department="Revenue",
        assigned_district="Srinagar",
        assigned_tehsil="Srinagar North",
        is_active=True,
        is_verified=True,
        must_change_password=False,
        token_version=0,
    )
    db_session.add(user)
    db_session.commit()
    return user


@pytest.mark.asyncio
async def test_me_returns_the_officials_assigned_area(auth_client, official):
    token = create_access_token(official.id, 0)

    response = await auth_client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["designation"] == "Tehsildar"
    assert body["department"] == "Revenue"
    assert body["assigned_district"] == "Srinagar"
    assert body["assigned_tehsil"] == "Srinagar North"


@pytest.mark.asyncio
async def test_me_has_no_area_for_a_citizen(auth_client, db_session):
    citizen = User(
        phone="+919600000002",
        role="CITIZEN",
        is_active=True,
        is_verified=True,
        must_change_password=False,
    )
    db_session.add(citizen)
    db_session.commit()

    response = await auth_client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {create_access_token(citizen.id, 0)}"},
    )

    assert response.status_code == 200
    assert response.json()["assigned_district"] is None
    assert response.json()["assigned_tehsil"] is None


@pytest.mark.asyncio
async def test_staff_login_returns_the_assigned_area(auth_client, official):
    response = await auth_client.post(
        "/api/v1/auth/staff/login",
        json={"phone": official.phone, "password": PASSWORD},
    )

    assert response.status_code == 200
    assert response.json()["assigned_district"] == "Srinagar"
    assert response.json()["assigned_tehsil"] == "Srinagar North"
