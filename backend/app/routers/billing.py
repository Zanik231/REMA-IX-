from typing import Any

from fastapi import APIRouter, Depends, Header, Path, Request

from ..schemas.billing import (
    CreateOrderRequest,
    OrgInviteAcceptRequest,
    OrgInviteRequest,
)
from ..schemas.common import MAX_ID
from ..services import billing as billing_service
from .auth import get_current_user

router = APIRouter(tags=["billing & org"])


@router.get("/plans")
def get_plans() -> dict[str, Any]:
    return billing_service.list_plans()


@router.get("/org")
def get_org(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return billing_service.get_my_organization(current_user)


@router.post("/org/invite")
def invite_member(
    payload: OrgInviteRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return billing_service.invite_org_member(current_user, payload.email)


@router.post("/org/invite/accept")
def accept_invite(
    payload: OrgInviteAcceptRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return billing_service.accept_org_invite(current_user, payload.token)


@router.delete("/org/members/{user_id}")
def remove_member(
    user_id: int = Path(ge=1, le=MAX_ID),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return billing_service.kick_org_member(current_user, user_id)


@router.post("/billing/orders", status_code=201)
def create_order(
    payload: CreateOrderRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return billing_service.create_sbp_order(current_user, payload.plan_code)


@router.get("/billing/orders")
def list_orders(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return billing_service.list_my_orders(current_user)


@router.delete("/billing/orders/{order_uid}")
def delete_order(
    order_uid: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return billing_service.delete_my_order(current_user, order_uid)


@router.get("/billing/orders/pending")
def list_pending_orders(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    return billing_service.list_admin_orders(x_admin_token, only_open=True, authorization=authorization)


@router.post("/billing/orders/{order_uid}/mark-paid")
def mark_paid(
    order_uid: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return billing_service.mark_order_paid_by_user(current_user, order_uid)


@router.post("/billing/orders/{order_uid}/confirm")
def confirm_order(
    order_uid: str,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    return billing_service.confirm_order_by_admin(order_uid, x_admin_token, authorization)


@router.post("/billing/webhook/yookassa")
async def yookassa_webhook(request: Request) -> dict[str, Any]:
    payload = await request.json()
    return billing_service.handle_yookassa_webhook(payload)