from typing import Any

from fastapi import APIRouter, Depends, Header, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..config import settings
from ..schemas.auth import (
    ChangePasswordRequest,
    LinkConsumeRequest,
    LinkRequest,
    LoginRequest,
    RegisterRequest,
)
from ..services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])
bearer_scheme = HTTPBearer(auto_error=False)


def _bearer_header(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    if credentials is None or not credentials.credentials:
        return None
    return f"{credentials.scheme} {credentials.credentials}"


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
) -> dict[str, Any]:
    user = auth_service.authenticate_request(
        _bearer_header(credentials),
        x_device_key,
        required=True,
        require_device=False,
    )
    assert user is not None
    return user


def get_current_user_with_device(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
) -> dict[str, Any]:
    user = auth_service.authenticate_request(
        _bearer_header(credentials),
        x_device_key,
        required=True,
        require_device=True,
    )
    assert user is not None
    return user


def require_data_access(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
) -> dict[str, Any] | None:
    return auth_service.authenticate_request(
        _bearer_header(credentials),
        x_device_key,
        required=settings.auth_required_for_data,
        require_device=settings.auth_required_for_data,
    )


@router.post("/register", status_code=201)
def register(payload: RegisterRequest) -> dict[str, Any]:
    return auth_service.register_user(payload.email, payload.password, payload.full_name)


@router.post("/links/request")
def request_link(payload: LinkRequest) -> dict[str, Any]:
    return auth_service.request_auth_link(payload.email, payload.purpose)


@router.get("/links/verify")
def verify_link(token: str) -> dict[str, Any]:
    return auth_service.verify_auth_link(token)


@router.post("/links/consume")
def consume_link(payload: LinkConsumeRequest) -> dict[str, Any]:
    return auth_service.consume_auth_link(payload.token, payload.new_password)


@router.post("/login")
def login(payload: LoginRequest) -> dict[str, Any]:
    return auth_service.login_user(payload.email, payload.password, payload.device_id)


@router.post("/logout")
def logout() -> dict[str, Any]:
    return {"ok": True, "message": "Сессия завершена на клиенте."}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return auth_service.change_user_password(
        current_user, payload.current_password, payload.new_password
    )


@router.get("/me")
def me(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return auth_service.get_me_profile(current_user)