from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import CurrentPassword, FullName, LoginPassword, MAX_ID, NormalizedEmail, Password, to_camel, validate_password_not_personal

LinkPurpose = Literal["verify_email", "magic_login", "password_reset"]


class RegisterRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    email: NormalizedEmail
    password: Password
    full_name: FullName = "user"

    @model_validator(mode="after")
    def _check_password_not_personal(self) -> "RegisterRequest":
        err = validate_password_not_personal(self.password, email=self.email, full_name=self.full_name)
        if err:
            raise ValueError(err)
        return self


class LoginRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    email: NormalizedEmail
    password: LoginPassword
    device_id: int | None = Field(default=None, ge=1, le=MAX_ID)


class LinkRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    email: NormalizedEmail
    purpose: LinkPurpose = "magic_login"


class LinkConsumeRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    token: str = Field(min_length=10, max_length=512)
    new_password: Password | None = None


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    current_password: CurrentPassword
    new_password: Password


class DeviceCreateRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    device_name: str = Field(min_length=1, max_length=120)
    device_key: str | None = Field(default=None, min_length=8, max_length=128)
