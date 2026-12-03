import hashlib
import os
import secrets
from datetime import datetime, timezone, timedelta
import random

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Roles
from app.core.security import require_roles
from app.database.connection import get_db
from app.models.user import User
from app.schemas.user_schema import (
    ForgotPasswordRequest,
    GoogleAuthRequest,
    ProfileUpdate,
    ResetPasswordRequest,
    SignupOtpSend,
    SignupOtpSent,
    SignupOtpVerify,
    SignupOtpVerified,
    TokenPair,
    TokenRefresh,
    UserCreate,
    UserLogin,
    UserPublic,
)
from app.utils.auth_utils import create_access_token, create_refresh_token, decode_token, hash_password, verify_password
from app.utils.email_utils import (
    send_password_changed_email,
    send_password_reset_email,
    send_signup_existing_account_email,
    send_signup_otp_email,
)
from app.utils import signup_verification
from app.utils.turnstile import verify_turnstile

# A constant hash to compare against when the account doesn't exist or has no
# password set (Google-only accounts), so that branch costs the same bcrypt
# work as a real password check -- otherwise a failed login for an unknown
# email returns in ~5ms while a wrong password for a real account takes
# ~185ms, letting an attacker enumerate registered emails by timing alone.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))

PASSWORD_RESET_COOLDOWN_SECONDS = 60
PASSWORD_RESET_TOKEN_TTL_MINUTES = 30

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/signup/send-otp", response_model=SignupOtpSent)
def signup_send_otp(payload: SignupOtpSend, request: Request, db: Session = Depends(get_db)):
    verify_turnstile(
        payload.turnstile_token,
        request.client.host if request.client else None,
        expected_actions={"signup"},
    )
    email = payload.email.lower()
    # A registered address must look exactly like a new one: same limits, same
    # delivery, same reply. Only the mailbox owner learns the difference.
    registered = db.query(User.id).filter(User.email == email).first() is not None

    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = secrets.token_urlsafe(18)
    # For a registered address store a digest no 6-digit input can match.
    digest = signup_verification.otp_digest(email, challenge, secrets.token_hex(16) if registered else code)
    retry_at = signup_verification.reserve_send(db, email, challenge, signup_verification.utc_now())
    if registered:
        frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
        sent = send_signup_existing_account_email(email, f"{frontend_url}/login", f"{frontend_url}/forgot-password", challenge)
    else:
        sent = send_signup_otp_email(email, code, signup_verification.CODE_MINUTES, challenge)
    if not sent:
        raise signup_verification.signup_error(
            503, "signup_email_unavailable", "Could not send a verification code. Please try again.",
            signup_verification.utc_now(), retry_at,
        )
    now = signup_verification.utc_now()
    expires = signup_verification.activate_code(db, email, challenge, digest, now)
    return SignupOtpSent(
        message="OTP sent to your email", challenge_id=challenge, expires_at=expires,
        resend_available_at=retry_at, server_now=now,
    )


@router.post("/signup/verify-otp", response_model=SignupOtpVerified)
def signup_verify_otp(payload: SignupOtpVerify, db: Session = Depends(get_db)):
    proof, expires, now = signup_verification.verify_code(db, payload.email.lower(), payload.challenge_id, payload.otp_code)
    return SignupOtpVerified(
        message="Email verified successfully", signup_token=proof, signup_expires_at=expires, server_now=now,
    )

@router.post("/signup", response_model=TokenPair)
def signup(user: UserCreate, db: Session = Depends(get_db)):
    email_normalized = user.email.lower()

    signup_verification.consume_grant(db, email_normalized, user.signup_token)
    hashed_pw = hash_password(user.password)
    instance = User(
        name=user.name,
        email=email_normalized,
        password_hash=hashed_pw,
        role=Roles.user,
        token_version=1,
    )
    db.add(instance)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == "ix_users_email":
            raise HTTPException(status_code=400, detail="Email already registered") from exc
        raise
    db.refresh(instance)

    # Return tokens so the user is logged in immediately
    token_version = int(instance.token_version or 1)
    user_id = str(instance.id)
    access_token = create_access_token(
        subject=user_id,
        token_version=token_version,
        additional_claims={"email": instance.email, "role": instance.role or Roles.user},
    )
    refresh_token = create_refresh_token(
        subject=user_id,
        token_version=token_version,
    )
    return TokenPair(access_token=access_token, refresh_token=refresh_token, token_type="bearer")


@router.post("/login", response_model=TokenPair)
def login(payload: UserLogin, request: Request, db: Session = Depends(get_db)):
    """Verify Turnstile and issue a session for valid email/password credentials."""
    verify_turnstile(
        payload.turnstile_token,
        request.client.host if request.client else None,
        expected_actions={"login"},
    )
    email_normalized = payload.email.lower()
    user = db.query(User).filter(User.email == email_normalized, User.is_deleted == False).first()  # noqa: E712
    password_hash = user.password_hash if user and user.password_hash else _DUMMY_PASSWORD_HASH
    password_ok = verify_password(payload.password, password_hash)
    if not user or not user.password_hash or not password_ok:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    token_version = int(user.token_version or 1)
    user_id = str(user.id)
    access_token = create_access_token(
        subject=user_id,
        token_version=token_version,
        additional_claims={"email": user.email, "role": user.role or Roles.user},
    )
    refresh_token = create_refresh_token(
        subject=user_id,
        token_version=token_version,
    )
    return TokenPair(access_token=access_token, refresh_token=refresh_token, token_type="bearer")


@router.post("/google", response_model=TokenPair)
def google_auth(payload: GoogleAuthRequest, request: Request, db: Session = Depends(get_db)):
    """
    Authenticate with Google. Accepts a Google access token from the frontend.
    Verifies it by calling Google's userinfo API.
    - If the Google account is already linked to a user, logs them in.
    - If the email exists but isn't linked to Google yet, links the account and logs in.
    - If the user doesn't exist, creates a new account.
    """
    # Verify the access token by fetching user info from Google
    verify_turnstile(
        payload.turnstile_token,
        request.client.host if request.client else None,
        expected_actions={"login", "signup"},
    )
    try:
        resp = httpx.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {payload.credential}"},
            timeout=10.0,
        )
        if resp.status_code != 200:
            raise ValueError("Invalid token")
        idinfo = resp.json()
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Google token")

    google_sub = idinfo["sub"]
    email = idinfo.get("email", "").lower()
    name = idinfo.get("name", email.split("@")[0])

    if not email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Google account has no email")
    if idinfo.get("email_verified") is not True:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Google email is not verified")

    # 1. Check if user exists by google_sub
    user = db.query(User).filter(User.google_sub == google_sub, User.is_deleted == False).first()  # noqa: E712
    is_new_user = False

    if not user:
        # 2. Check if user exists by email (link Google to existing account)
        user = db.query(User).filter(User.email == email, User.is_deleted == False).first()  # noqa: E712
        if user:
            user.google_sub = google_sub
            db.add(user)
            db.commit()
            db.refresh(user)
        else:
            # 3. Create new user
            is_new_user = True
            user = User(
                name=name,
                email=email,
                password_hash=None,
                google_sub=google_sub,
                role=Roles.user,
                token_version=1,
            )
            db.add(user)
            db.commit()
            db.refresh(user)

    token_version = int(user.token_version or 1)
    user_id = str(user.id)
    access_token = create_access_token(
        subject=user_id,
        token_version=token_version,
        additional_claims={"email": user.email, "role": user.role or Roles.user},
    )
    refresh_token = create_refresh_token(
        subject=user_id,
        token_version=token_version,
    )
    return TokenPair(access_token=access_token, refresh_token=refresh_token, token_type="bearer", is_new_user=is_new_user)


@router.post("/refresh", response_model=TokenPair)
def refresh_tokens(data: TokenRefresh, db: Session = Depends(get_db)):
    payload = decode_token(data.refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    user_id = payload.get("sub")
    token_version = payload.get("tv")
    try:
        user_id_int = int(user_id)
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    user = db.query(User).filter(User.id == user_id_int, User.is_deleted == False).first()  # noqa: E712
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    if int(user.token_version or 1) != token_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token revoked")

    # Rotate token version on refresh to prevent reuse of stolen refresh tokens
    user.token_version = int(user.token_version or 1) + 1
    db.add(user)
    db.commit()
    db.refresh(user)

    access_token = create_access_token(
        subject=str(user.id),
        token_version=user.token_version,
        additional_claims={"email": user.email, "role": user.role or Roles.user},
    )
    refresh_token = create_refresh_token(
        subject=str(user.id),
        token_version=user.token_version,
    )
    return TokenPair(access_token=access_token, refresh_token=refresh_token, token_type="bearer")


@router.post("/logout-all")
def logout_all(db: Session = Depends(get_db), user = Depends(require_roles(Roles.user, Roles.admin))):
    user.token_version = int(user.token_version or 1) + 1
    db.add(user)
    db.commit()
    return {"message": "Logged out from all sessions"}


_FORGOT_PASSWORD_RESPONSE = {"message": "If an account exists for this email, a reset link has been sent."}


@router.post("/forgot-password")
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """
    Request a password reset link.

    Always returns the same response whether or not the email is registered,
    so this endpoint can't be used to find registered accounts. The email
    itself is sent via BackgroundTasks (after the response is sent) so the
    "exists" and "doesn't exist" paths also take the same amount of time --
    the slow part (talking to the email provider) never runs on the request
    path either way.
    """
    verify_turnstile(
        payload.turnstile_token,
        request.client.host if request.client else None,
        expected_actions={"forgot_password"},
    )
    email_normalized = payload.email.lower()
    user = db.query(User).filter(User.email == email_normalized, User.is_deleted == False).first()  # noqa: E712
    if user:
        now = datetime.now(timezone.utc)
        requested_at = user.password_reset_requested_at
        if requested_at is not None and requested_at.tzinfo is None:
            requested_at = requested_at.replace(tzinfo=timezone.utc)
        on_cooldown = (
            requested_at is not None
            and (now - requested_at).total_seconds() < PASSWORD_RESET_COOLDOWN_SECONDS
        )
        if not on_cooldown:
            # A new request invalidates any previous token (single active token per user).
            raw_token = secrets.token_urlsafe(32)
            user.password_reset_token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
            user.password_reset_expires_at = now + timedelta(minutes=PASSWORD_RESET_TOKEN_TTL_MINUTES)
            user.password_reset_requested_at = now
            db.add(user)
            db.commit()

            frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
            reset_link = f"{frontend_url}/reset-password?token={raw_token}"
            background_tasks.add_task(send_password_reset_email, user.email, reset_link)
        # On cooldown: skip silently -- same response, no new email, no DB write.
    return _FORGOT_PASSWORD_RESPONSE


@router.post("/reset-password")
def reset_password(
    payload: ResetPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """
    Set a new password from a forgot-password link.

    Works for Google-only accounts too (password_hash is NULL) -- a reset
    simply sets one, so those users aren't locked out of ever having a
    password. The token is single-use: cleared on success, and a mismatch or
    expiry both return the same generic error so neither leaks which check
    failed.
    """
    token_hash = hashlib.sha256(payload.token.encode()).hexdigest()
    now = datetime.now(timezone.utc)
    user = (
        db.query(User)
        .filter(
            User.password_reset_token_hash == token_hash,
            User.password_reset_expires_at > now,
            User.is_deleted == False,  # noqa: E712
        )
        .first()
    )
    if not user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link is invalid or has expired")

    user.password_hash = hash_password(payload.new_password)
    user.password_reset_token_hash = None
    user.password_reset_expires_at = None
    user.token_version = int(user.token_version or 1) + 1
    db.add(user)
    db.commit()

    background_tasks.add_task(send_password_changed_email, user.email)
    return {"message": "Password has been reset"}


