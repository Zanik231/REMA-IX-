from typing import Any

from fastapi import APIRouter, Depends, Header, Path, Request

from ..schemas.auth import DeviceCreateRequest
from ..schemas.common import MAX_ID
from ..services import auth as auth_service
from .auth import get_current_user

router = APIRouter(prefix="/devices", tags=["devices"])


@router.get("")
def list_devices(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return auth_service.list_user_devices(current_user)


@router.post("", status_code=201)
def add_device(
    payload: DeviceCreateRequest,
    request: Request,
    user_agent: str | None = Header(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    client_ip = request.client.host if request.client else None
    return auth_service.add_user_device(
        user=current_user,
        device_name=payload.device_name,
        device_key=payload.device_key,
        user_agent=user_agent,
        last_ip=client_ip,
    )


@router.delete("/{device_id}")
def delete_device(
    device_id: int = Path(ge=1, le=MAX_ID),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return auth_service.remove_user_device(current_user, device_id)