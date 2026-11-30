from fastapi import APIRouter, Depends

from app.api.dependencies import get_current_user
from app.models.user import User

router = APIRouter(
    prefix="/api/v1",
    tags=["Authentication"],
)


@router.get("/me")
def get_my_profile(
    current_user: User = Depends(get_current_user),
):
    return {
        "id": current_user.id,
        "phone": current_user.phone,
        "email": current_user.email,
        "role": current_user.role,
        "designation": current_user.designation,
        "department": current_user.department,
        "assigned_district": current_user.assigned_district,
        "assigned_tehsil": current_user.assigned_tehsil,
        "is_active": current_user.is_active,
        "is_verified": current_user.is_verified,
    }
