from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import NormalizedEmail, to_camel

PaidPlanCode = Literal[
    "single_export",
    "solo",
    "solo_6m",
    "solo_12m",
    "team_3",
    "team_3_6m",
    "team_3_12m",
    "unlimited",
    "unlimited_6m",
    "unlimited_12m",
]


class CreateOrderRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    plan_code: PaidPlanCode


class OrgInviteRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    email: NormalizedEmail


class OrgInviteAcceptRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    token: str = Field(min_length=10, max_length=512)