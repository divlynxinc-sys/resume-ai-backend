from typing import Annotated

from pydantic import BaseModel, EmailStr, Field, StringConstraints

from app.schemas.resume_limits import Location, Phone, Url


DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class UserCreate(BaseModel):
    name: DisplayName
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class SignupOtpSend(BaseModel):
    email: EmailStr
    turnstile_token: str | None = None


class SignupOtpVerify(BaseModel):
    email: EmailStr
    otp_code: str


CURRENT_PASSWORD_MAX_LENGTH = 1024


class UserLogin(BaseModel):
    email: EmailStr
    # Allow legacy passwords longer than the limit for new passwords.
    password: str = Field(max_length=CURRENT_PASSWORD_MAX_LENGTH)
    turnstile_token: str


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    is_new_user: bool = False


class TokenRefresh(BaseModel):
    refresh_token: str


class UserPublic(BaseModel):
    id: str
    name: str
    email: str
    role: str = "user"
    phone: str | None = None
    location: str | None = None
    linkedin_url: str | None = None
    portfolio_url: str | None = None
    credits_remaining: int = 0
    onboarding_completed: bool = True


class ProfileUpdate(BaseModel):
    name: DisplayName | None = None
    phone: Phone | None = None
    location: Location | None = None
    linkedin_url: Url | None = None
    portfolio_url: Url | None = None


class PasswordChange(BaseModel):
    old_password: str = Field(max_length=CURRENT_PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(max_length=128)


class GoogleAuthRequest(BaseModel):
    credential: str  # Google ID token from frontend
    turnstile_token: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    turnstile_token: str


class ResetPasswordRequest(BaseModel):
    token: str = Field(max_length=256)
    new_password: str = Field(min_length=8, max_length=128)
