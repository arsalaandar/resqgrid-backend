import logging
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.passwords import hash_password
from app.core.permissions import require_roles
from app.core.roles import STAFF_ROLES, Role
from app.db.dependencies import get_db
from app.models.incident import Incident
from app.models.user import User
from app.schemas.admin import (
    AccountActiveUpdate,
    AccountListItem,
    AccountListResponse,
    AdminAccountCreate,
    ManagedAccountResponse,
    OfficialAccountCreate,
    PasswordResetRequest,
)
from app.schemas.admin_incidents import (
    AdminIncidentItem,
    AdminIncidentListResponse,
)
from app.services.refresh_tokens import revoke_all_user_sessions

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["Admin"],
)


@router.get("/check-access")
def check_admin_access(
    current_user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
):
    return {
        "message": "Admin access granted",
        "user_id": current_user.id,
        "role": current_user.role.upper(),
    }


@router.post(
    "/admins",
    response_model=ManagedAccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_admin(
    payload: AdminAccountCreate,
    current_user: User = Depends(require_roles(Role.SUPER_ADMIN)),
    db: Session = Depends(get_db),
):
    existing = db.scalar(select(User.id).where(User.phone == payload.phone))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this phone number already exists.",
        )

    account = User(
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        role=Role.ADMIN.value,
        designation=payload.designation,
        department=payload.department,
        assigned_district=None,
        assigned_tehsil=None,
        must_change_password=True,
        created_by_id=current_user.id,
        is_active=True,
        is_verified=True,
    )

    try:
        db.add(account)
        db.commit()
        db.refresh(account)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this phone number already exists.",
        ) from exc

    return account


@router.post(
    "/officials",
    response_model=ManagedAccountResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_official(
    payload: OfficialAccountCreate,
    current_user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    db: Session = Depends(get_db),
):
    existing = db.scalar(select(User.id).where(User.phone == payload.phone))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this phone number already exists.",
        )

    account = User(
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        role=Role.OFFICIAL.value,
        designation=payload.designation,
        department=payload.department,
        assigned_district=payload.assigned_district,
        assigned_tehsil=payload.assigned_tehsil,
        must_change_password=True,
        created_by_id=current_user.id,
        is_active=True,
        is_verified=True,
    )

    try:
        db.add(account)
        db.commit()
        db.refresh(account)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this phone number already exists.",
        ) from exc

    return account


@router.get(
    "/incidents",
    response_model=AdminIncidentListResponse,
)
def list_state_incidents(
    status_filter: str | None = Query(default=None, alias="status"),
    district: str | None = Query(default=None, max_length=100),
    tehsil: str | None = Query(default=None, max_length=100),
    category: str | None = Query(default=None, max_length=100),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    db: Session = Depends(get_db),
):
    # Build one reusable filtered query.
    filters = []

    if status_filter:
        filters.append(Incident.status == status_filter.strip().upper())

    if district:
        filters.append(func.lower(Incident.district) == district.strip().casefold())

    if tehsil:
        filters.append(func.lower(Incident.tehsil) == tehsil.strip().casefold())

    if category:
        filters.append(
            func.lower(Incident.incident_category) == category.strip().casefold()
        )

    if date_from:
        filters.append(Incident.created_at >= date_from)

    if date_to:
        filters.append(Incident.created_at <= date_to)

    # Count matching incidents before pagination.
    count_statement = select(func.count(Incident.id)).where(*filters)
    total = db.scalar(count_statement) or 0

    # Fetch incidents together with their reporter's public details.
    statement = (
        select(Incident, User)
        .join(User, User.id == Incident.reporter_id)
        .where(*filters)
        .order_by(Incident.created_at.desc(), Incident.id.desc())
        .limit(limit)
        .offset(offset)
    )

    rows = db.execute(statement).all()

    items = []

    for incident, reporter in rows:
        items.append(
            AdminIncidentItem(
                id=incident.id,
                reporter_id=incident.reporter_id,
                reporter_phone=reporter.phone,
                reporter_role=reporter.role.upper(),
                reporter_designation=reporter.designation,
                description=incident.description,
                latitude=incident.latitude,
                longitude=incident.longitude,
                status=incident.status,
                created_at=incident.created_at,
                incident_category=incident.incident_category,
                is_drill=incident.is_drill,
                incident_datetime=incident.incident_datetime,
                district=incident.district,
                tehsil=incident.tehsil,
                incident_location=incident.incident_location,
                incident_details=incident.incident_details,
                village_or_ward=incident.village_or_ward,
                damage_situation=incident.damage_situation,
                severity_level=incident.severity_level,
                casualties=incident.casualties,
                people_missing=incident.people_missing,
                minor_injuries=incident.minor_injuries,
                major_injuries=incident.major_injuries,
                houses_completely_damaged=(incident.houses_completely_damaged),
                houses_partially_damaged=(incident.houses_partially_damaged),
                roads_damaged_over_50_percent=(incident.roads_damaged_over_50_percent),
                additional_remarks=incident.additional_remarks,
                voice_message_required=(incident.voice_message_required),
                medical_support_required=(incident.medical_support_required),
                departmental_details=(incident.departmental_details or {}),
            )
        )

    return AdminIncidentListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=items,
    )


# ---------------------------------------------------------------------------
# Account management
# ---------------------------------------------------------------------------


def _manageable_roles(actor: User) -> frozenset[str]:
    """Roles the actor may deactivate or reset.

    An admin looks after field officials. Only a super admin looks after admins.
    Nobody manages a super admin through the API, and nobody manages themselves,
    so one mistaken click cannot lock everyone out.
    """
    if actor.role.upper() == Role.SUPER_ADMIN:
        return frozenset({Role.ADMIN.value, Role.OFFICIAL.value})
    return frozenset({Role.OFFICIAL.value})


def _load_managed_account(db: Session, actor: User, account_id: int) -> User:
    # Locked so two admins acting on the same account are applied one at a time.
    target = db.scalar(select(User).where(User.id == account_id).with_for_update())

    if target is None or target.role.upper() not in STAFF_ROLES:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Account not found.",
        )

    if target.id == actor.id or target.role.upper() not in _manageable_roles(actor):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot manage this account.",
        )

    return target


@router.get(
    "/accounts",
    response_model=AccountListResponse,
)
def list_accounts(
    role: Literal["ADMIN", "OFFICIAL", "SUPER_ADMIN"] | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    db: Session = Depends(get_db),
):
    """List staff accounts. Admins see officials, super admins see all staff."""
    if current_user.role.upper() == Role.SUPER_ADMIN:
        visible = {r.value for r in STAFF_ROLES}
    else:
        visible = {Role.OFFICIAL.value}

    filters = [func.upper(User.role).in_(visible)]

    if role is not None:
        filters.append(func.upper(User.role) == role)

    if is_active is not None:
        filters.append(User.is_active == is_active)

    if q and q.strip():
        term = q.strip()
        filters.append(
            User.phone.contains(term, autoescape=True)
            | User.designation.icontains(term, autoescape=True)
            | User.department.icontains(term, autoescape=True)
            | User.assigned_district.icontains(term, autoescape=True)
            | User.assigned_tehsil.icontains(term, autoescape=True)
        )

    total = db.scalar(select(func.count(User.id)).where(*filters)) or 0

    accounts = db.scalars(
        select(User)
        .where(*filters)
        .order_by(User.created_at.desc(), User.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    manageable = _manageable_roles(current_user)

    items = [
        AccountListItem(
            id=a.id,
            phone=a.phone,
            role=a.role.upper(),
            designation=a.designation,
            department=a.department,
            assigned_district=a.assigned_district,
            assigned_tehsil=a.assigned_tehsil,
            must_change_password=a.must_change_password,
            is_active=a.is_active,
            created_by_id=a.created_by_id,
            created_at=a.created_at,
            can_manage=a.id != current_user.id and a.role.upper() in manageable,
        )
        for a in accounts
    ]

    return AccountListResponse(total=total, limit=limit, offset=offset, items=items)


@router.patch(
    "/accounts/{account_id}/active",
    response_model=ManagedAccountResponse,
)
def set_account_active(
    account_id: int,
    payload: AccountActiveUpdate,
    current_user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    db: Session = Depends(get_db),
):
    """Deactivate or reactivate an account.

    Deactivating signs the person out everywhere at once: their access token
    stops working and every refresh session is revoked.
    """
    target = _load_managed_account(db, current_user, account_id)

    if target.is_active == payload.is_active:
        return target

    try:
        target.is_active = payload.is_active
        if not payload.is_active:
            target.token_version += 1
            revoke_all_user_sessions(db, target.id)
        db.commit()
        db.refresh(target)
    except Exception:
        db.rollback()
        raise

    logger.info(
        "Account %s %s by user %s",
        target.id,
        "reactivated" if target.is_active else "deactivated",
        current_user.id,
    )

    return target


@router.post(
    "/accounts/{account_id}/reset-password",
    response_model=ManagedAccountResponse,
)
def reset_account_password(
    account_id: int,
    payload: PasswordResetRequest,
    current_user: User = Depends(require_roles(Role.SUPER_ADMIN, Role.ADMIN)),
    db: Session = Depends(get_db),
):
    """Set a new temporary password. The person must change it at next sign-in.

    Old sessions end immediately. The password is never returned or logged.
    """
    target = _load_managed_account(db, current_user, account_id)

    try:
        target.password_hash = hash_password(payload.temporary_password)
        target.must_change_password = True
        target.token_version += 1
        revoke_all_user_sessions(db, target.id)
        db.commit()
        db.refresh(target)
    except Exception:
        db.rollback()
        raise

    logger.info("Password reset for account %s by user %s", target.id, current_user.id)

    return target
