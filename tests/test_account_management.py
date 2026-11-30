import pytest
from sqlalchemy import select

from app.core.passwords import hash_password
from app.core.security import create_access_token
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.services.refresh_tokens import create_refresh_session

PASSWORD = "CorrectHorse#2026"


def _user(db_session, phone, role, **overrides):
    user = User(
        phone=phone,
        role=role,
        password_hash=hash_password(PASSWORD),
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
    return {
        "Authorization": f"Bearer {create_access_token(user.id, user.token_version)}"
    }


@pytest.fixture
def people(db_session):
    group = {
        "super": _user(db_session, "+919500000001", "SUPER_ADMIN"),
        "super2": _user(db_session, "+919500000002", "SUPER_ADMIN"),
        "admin": _user(db_session, "+919500000003", "ADMIN", designation="Duty Admin"),
        "admin2": _user(db_session, "+919500000004", "ADMIN"),
        "official": _user(
            db_session,
            "+919500000005",
            "OFFICIAL",
            designation="Tehsildar",
            department="Revenue",
            assigned_district="Srinagar",
            assigned_tehsil="Srinagar North",
        ),
        "official2": _user(
            db_session,
            "+919500000006",
            "OFFICIAL",
            assigned_district="Budgam",
            assigned_tehsil="Budgam",
        ),
        "citizen": User(
            phone="+919500000007",
            role="CITIZEN",
            is_active=True,
            is_verified=True,
            must_change_password=False,
        ),
    }
    db_session.add(group["citizen"])
    db_session.commit()
    return group


def _ids(response):
    return {item["id"] for item in response.json()["items"]}


# --- listing ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_lists_only_officials(auth_client, people):
    response = await auth_client.get(
        "/api/v1/admin/accounts", headers=_headers(people["admin"])
    )

    assert response.status_code == 200
    assert _ids(response) == {people["official"].id, people["official2"].id}
    assert response.json()["total"] == 2
    assert all(item["can_manage"] for item in response.json()["items"])


@pytest.mark.asyncio
async def test_super_admin_lists_all_staff_but_never_citizens(auth_client, people):
    response = await auth_client.get(
        "/api/v1/admin/accounts", headers=_headers(people["super"])
    )

    expected = {
        people[k].id
        for k in ("super", "super2", "admin", "admin2", "official", "official2")
    }
    assert _ids(response) == expected

    can_manage = {i["id"]: i["can_manage"] for i in response.json()["items"]}
    assert can_manage[people["super"].id] is False  # yourself
    assert can_manage[people["super2"].id] is False  # another super admin
    assert can_manage[people["admin"].id] is True
    assert can_manage[people["official"].id] is True


@pytest.mark.asyncio
async def test_listing_never_exposes_secrets(auth_client, people):
    response = await auth_client.get(
        "/api/v1/admin/accounts", headers=_headers(people["super"])
    )

    for item in response.json()["items"]:
        assert "password_hash" not in item
        assert "token_version" not in item


@pytest.mark.asyncio
async def test_listing_filters(auth_client, db_session, people):
    people["official2"].is_active = False
    db_session.commit()
    headers = _headers(people["super"])

    by_role = await auth_client.get(
        "/api/v1/admin/accounts", params={"role": "ADMIN"}, headers=headers
    )
    inactive = await auth_client.get(
        "/api/v1/admin/accounts", params={"is_active": "false"}, headers=headers
    )
    by_phone = await auth_client.get(
        "/api/v1/admin/accounts", params={"q": "500000005"}, headers=headers
    )
    by_text = await auth_client.get(
        "/api/v1/admin/accounts", params={"q": "tehsildar"}, headers=headers
    )
    wildcard = await auth_client.get(
        "/api/v1/admin/accounts", params={"q": "%"}, headers=headers
    )

    assert _ids(by_role) == {people["admin"].id, people["admin2"].id}
    assert _ids(inactive) == {people["official2"].id}
    assert _ids(by_phone) == {people["official"].id}
    assert _ids(by_text) == {people["official"].id}
    # A literal percent sign is searched for, not treated as "match everything".
    assert wildcard.json()["total"] == 0


@pytest.mark.asyncio
async def test_listing_is_paginated(auth_client, people):
    headers = _headers(people["super"])

    page_one = await auth_client.get(
        "/api/v1/admin/accounts", params={"limit": 4}, headers=headers
    )
    page_two = await auth_client.get(
        "/api/v1/admin/accounts", params={"limit": 4, "offset": 4}, headers=headers
    )

    assert page_one.json()["total"] == 6
    assert len(page_one.json()["items"]) == 4
    assert len(page_two.json()["items"]) == 2
    assert _ids(page_one).isdisjoint(_ids(page_two))


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["official", "citizen"])
async def test_only_admins_may_use_account_management(auth_client, people, who):
    headers = _headers(people[who])
    target = people["official2"].id

    assert (
        await auth_client.get("/api/v1/admin/accounts", headers=headers)
    ).status_code == 403
    assert (
        await auth_client.patch(
            f"/api/v1/admin/accounts/{target}/active",
            headers=headers,
            json={"is_active": False},
        )
    ).status_code == 403
    assert (
        await auth_client.post(
            f"/api/v1/admin/accounts/{target}/reset-password",
            headers=headers,
            json={"temporary_password": "AnotherLongOne#1"},
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_account_management_requires_authentication(auth_client, people):
    target = people["official"].id

    assert (await auth_client.get("/api/v1/admin/accounts")).status_code == 401
    assert (
        await auth_client.patch(
            f"/api/v1/admin/accounts/{target}/active", json={"is_active": False}
        )
    ).status_code == 401


# --- deactivate / reactivate ------------------------------------------------


@pytest.mark.asyncio
async def test_deactivating_signs_the_person_out_everywhere(
    auth_client, db_session, people
):
    official = people["official"]
    old_headers = _headers(official)
    refresh_token, _ = create_refresh_session(db_session, official)

    response = await auth_client.patch(
        f"/api/v1/admin/accounts/{official.id}/active",
        headers=_headers(people["admin"]),
        json={"is_active": False},
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is False

    # The access token they were holding stops working at once.
    me = await auth_client.get("/api/v1/me", headers=old_headers)
    assert me.status_code == 401

    # Their refresh sessions are revoked, so they cannot quietly get back in.
    sessions = db_session.scalars(
        select(RefreshToken).where(RefreshToken.user_id == official.id)
    ).all()
    assert sessions and all(s.revoked_at is not None for s in sessions)
    refreshed = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": refresh_token}
    )
    assert refreshed.status_code == 401

    login = await auth_client.post(
        "/api/v1/auth/staff/login",
        json={"phone": official.phone, "password": PASSWORD},
    )
    assert login.status_code == 401


@pytest.mark.asyncio
async def test_reactivating_lets_them_sign_in_again(auth_client, db_session, people):
    official = people["official"]
    official.is_active = False
    db_session.commit()

    response = await auth_client.patch(
        f"/api/v1/admin/accounts/{official.id}/active",
        headers=_headers(people["admin"]),
        json={"is_active": True},
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is True

    login = await auth_client.post(
        "/api/v1/auth/staff/login",
        json={"phone": official.phone, "password": PASSWORD},
    )
    assert login.status_code == 200


@pytest.mark.asyncio
async def test_setting_the_state_it_already_has_is_harmless(
    auth_client, db_session, people
):
    official = people["official"]
    version_before = official.token_version

    response = await auth_client.patch(
        f"/api/v1/admin/accounts/{official.id}/active",
        headers=_headers(people["admin"]),
        json={"is_active": True},
    )

    assert response.status_code == 200
    db_session.refresh(official)
    assert official.token_version == version_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("actor", "target"),
    [
        ("admin", "admin"),  # yourself
        ("admin", "admin2"),  # a peer
        ("admin", "super"),  # someone above you
        ("super", "super"),  # yourself
        ("super", "super2"),  # another super admin
    ],
)
async def test_nobody_manages_themselves_peers_or_superiors(
    auth_client, db_session, people, actor, target
):
    victim = people[target]

    deactivate = await auth_client.patch(
        f"/api/v1/admin/accounts/{victim.id}/active",
        headers=_headers(people[actor]),
        json={"is_active": False},
    )
    reset = await auth_client.post(
        f"/api/v1/admin/accounts/{victim.id}/reset-password",
        headers=_headers(people[actor]),
        json={"temporary_password": "AnotherLongOne#1"},
    )

    assert deactivate.status_code == 403
    assert reset.status_code == 403
    db_session.refresh(victim)
    assert victim.is_active is True
    assert victim.token_version == 0


@pytest.mark.asyncio
async def test_super_admin_can_manage_admins_and_officials(
    auth_client, db_session, people
):
    for key in ("admin", "official"):
        response = await auth_client.patch(
            f"/api/v1/admin/accounts/{people[key].id}/active",
            headers=_headers(people["super"]),
            json={"is_active": False},
        )
        assert response.status_code == 200, key


@pytest.mark.asyncio
async def test_citizens_and_unknown_ids_are_not_found(auth_client, people):
    headers = _headers(people["super"])

    citizen = await auth_client.patch(
        f"/api/v1/admin/accounts/{people['citizen'].id}/active",
        headers=headers,
        json={"is_active": False},
    )
    missing = await auth_client.patch(
        "/api/v1/admin/accounts/999999/active",
        headers=headers,
        json={"is_active": False},
    )

    assert citizen.status_code == 404
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_active_payload_is_strict(auth_client, people):
    headers = _headers(people["admin"])
    url = f"/api/v1/admin/accounts/{people['official'].id}/active"

    assert (await auth_client.patch(url, headers=headers, json={})).status_code == 422
    assert (
        await auth_client.patch(
            url, headers=headers, json={"is_active": False, "role": "ADMIN"}
        )
    ).status_code == 422


# --- password reset ---------------------------------------------------------


@pytest.mark.asyncio
async def test_reset_forces_a_new_password_and_ends_old_sessions(
    auth_client, db_session, people
):
    official = people["official"]
    old_headers = _headers(official)
    refresh_token, _ = create_refresh_session(db_session, official)
    new_password = "TempPass#Reset2026"

    response = await auth_client.post(
        f"/api/v1/admin/accounts/{official.id}/reset-password",
        headers=_headers(people["admin"]),
        json={"temporary_password": new_password},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["must_change_password"] is True
    # The password is never echoed back.
    assert new_password not in response.text
    assert "password_hash" not in body

    assert (await auth_client.get("/api/v1/me", headers=old_headers)).status_code == 401
    refreshed = await auth_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": refresh_token}
    )
    assert refreshed.status_code == 401

    old_login = await auth_client.post(
        "/api/v1/auth/staff/login",
        json={"phone": official.phone, "password": PASSWORD},
    )
    new_login = await auth_client.post(
        "/api/v1/auth/staff/login",
        json={"phone": official.phone, "password": new_password},
    )

    assert old_login.status_code == 401
    assert new_login.status_code == 200
    assert new_login.json()["must_change_password"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"temporary_password": "short"},
        {},
        {"temporary_password": "AnotherLongOne#1", "role": "ADMIN"},
    ],
)
async def test_reset_validates_the_password(auth_client, people, body):
    response = await auth_client.post(
        f"/api/v1/admin/accounts/{people['official'].id}/reset-password",
        headers=_headers(people["admin"]),
        json=body,
    )
    assert response.status_code == 422
