"""Per-session token issue and rotation.

Each login creates one AuthSession. Refreshing rotates only that session's
refresh token. `users.token_version` stays the "sign out everywhere" switch.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Roles, jwt_settings
from app.models.auth_session import AuthSession
from app.models.user import User
from app.schemas.user_schema import TokenPair
from app.utils.auth_utils import create_access_token, create_refresh_token

# Two tabs, or a retry after a lost response, may present the token that was
# just replaced. Inside this window that is a race, not theft.
REUSE_GRACE = timedelta(seconds=30)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expiry(now: datetime) -> datetime:
    return now + timedelta(minutes=jwt_settings.refresh_expire_minutes)


def _token_pair(user: User, sid: str, jti: str, is_new_user: bool = False) -> TokenPair:
    version = int(user.token_version or 1)
    return TokenPair(
        access_token=create_access_token(
            subject=str(user.id), token_version=version,
            additional_claims={"email": user.email, "role": user.role or Roles.user, "sid": sid},
        ),
        refresh_token=create_refresh_token(
            subject=str(user.id), token_version=version, additional_claims={"sid": sid, "jti": jti},
        ),
        token_type="bearer",
        is_new_user=is_new_user,
    )


def start_session(db: Session, user: User, *, is_new_user: bool = False) -> TokenPair:
    now = _now()
    db.query(AuthSession).filter(AuthSession.user_id == user.id, AuthSession.expires_at < now).delete(
        synchronize_session=False
    )
    sid, jti = secrets.token_hex(16), secrets.token_hex(16)
    db.add(AuthSession(id=sid, user_id=user.id, refresh_jti=jti, rotated_at=now, expires_at=_expiry(now)))
    db.commit()
    return _token_pair(user, sid, jti, is_new_user)


def is_session_active(db: Session, user_id: int, sid: str) -> bool:
    return db.query(AuthSession.id).filter(
        AuthSession.id == sid, AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
    ).first() is not None


def end_session(db: Session, user_id: int, sid: str) -> None:
    db.query(AuthSession).filter(AuthSession.id == sid, AuthSession.user_id == user_id).update(
        {AuthSession.revoked_at: _now()}, synchronize_session=False
    )
    db.commit()


def _adopt_legacy_token(db: Session, user: User, raw_token: str) -> str:
    """Give a refresh token issued before sessions existed exactly one session."""
    sid = hashlib.sha256(raw_token.encode()).hexdigest()[:32]
    if db.query(AuthSession.id).filter(AuthSession.id == sid).first() is None:
        now = _now()
        db.add(AuthSession(id=sid, user_id=user.id, refresh_jti="", rotated_at=now, expires_at=_expiry(now)))
        try:
            db.commit()
        except IntegrityError:  # a parallel refresh of the same token created it first
            db.rollback()
    return sid


def rotate_session(db: Session, user: User, payload: dict, raw_token: str) -> TokenPair:
    sid = payload.get("sid") or _adopt_legacy_token(db, user, raw_token)
    presented = payload.get("jti", "")
    now = _now()
    replacement = secrets.token_hex(16)
    mine = (AuthSession.id == sid, AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
    # Compare-and-swap, so only one of several parallel refreshes can rotate.
    rotated = db.query(AuthSession).filter(*mine, AuthSession.refresh_jti == presented).update(
        {
            AuthSession.refresh_jti: replacement, AuthSession.previous_jti: presented,
            AuthSession.rotated_at: now, AuthSession.expires_at: _expiry(now),
        },
        synchronize_session=False,
    )
    db.commit()
    if rotated:
        return _token_pair(user, sid, replacement)

    session = db.query(AuthSession).filter(*mine).first()
    if session and session.previous_jti == presented:
        rotated_at = session.rotated_at
        if rotated_at.tzinfo is None:
            rotated_at = rotated_at.replace(tzinfo=timezone.utc)
        if now - rotated_at <= REUSE_GRACE:
            return _token_pair(user, sid, session.refresh_jti)
    if session:  # an old token replayed late: assume it leaked and end this session only
        end_session(db, user.id, sid)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token revoked")
