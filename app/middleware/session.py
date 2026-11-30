import logging
from datetime import datetime, timedelta, timezone
from typing import Iterable, Set

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.database.connection import SessionLocal
from app.models.session_tracking import UserSessionLog
from app.models.user import User
from app.utils.auth_utils import decode_token

logger = logging.getLogger(__name__)

# Rows older than this are dropped the next time we'd otherwise write a new
# one for the same user, so the table doesn't grow forever without needing a
# separate cleanup job.
RETENTION = timedelta(days=90)


def _record_activity(user_id_int: int, token_version, ip, ua, path: str, idle_threshold: timedelta) -> None:
    """Blocking DB work, run off the event loop. Never raises -- a failure
    here must not fail the request it's piggy-backing on."""
    db: Session = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id_int).first()
        if not user or int(user.token_version or 1) != token_version:
            return

        now = datetime.now(timezone.utc)
        session = (
            db.query(UserSessionLog)
            .filter(
                UserSessionLog.user_id == user.id,
                UserSessionLog.user_agent == ua,
                UserSessionLog.ip_address == ip,
            )
            .first()
        )
        if session:
            # The whole point of the idle threshold is to make this write
            # rare -- skip it (and the commit) entirely when the last write
            # was recent, rather than writing every time with a timestamp
            # that happens to always be "now" either way.
            if (now - session.last_seen) < idle_threshold:
                return
            session.last_seen = now
            session.last_path = path
            session.updated_at = now
            db.add(session)
        else:
            db.query(UserSessionLog).filter(
                UserSessionLog.user_id == user.id,
                UserSessionLog.updated_at < now - RETENTION,
            ).delete(synchronize_session=False)
            session = UserSessionLog(
                user_id=user.id,
                ip_address=ip,
                user_agent=ua,
                last_path=path,
                last_seen=now,
                created_at=now,
                updated_at=now,
            )
            db.add(session)
        db.commit()
    except Exception:
        logger.exception("session tracking failed for user_id=%s", user_id_int)
    finally:
        db.close()


class UserSessionMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, ignored_paths: Iterable[str] | None = None, idle_threshold_minutes: int = 1):
        super().__init__(app)
        self.ignored_paths: Set[str] = set(ignored_paths or [])
        self.idle_threshold = timedelta(minutes=idle_threshold_minutes)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path.rstrip("/") + "/"
        if not self._is_ignored(path):
            token = self._bearer_token(request)
            payload = decode_token(token) if token else None
            if payload and payload.get("type") == "access":
                user_id_int = None
                try:
                    user_id_int = int(payload.get("sub"))
                except Exception:
                    user_id_int = None
                if user_id_int is not None:
                    client = request.client
                    ip = client.host if client else None
                    ua = request.headers.get("user-agent")
                    # Off the event loop: these are blocking SQLAlchemy calls,
                    # and a failure here must not fail the real request.
                    try:
                        await run_in_threadpool(
                            _record_activity, user_id_int, payload.get("tv"), ip, ua, path, self.idle_threshold,
                        )
                    except Exception:
                        logger.exception("session tracking threadpool call failed for user_id=%s", user_id_int)

        return await call_next(request)

    @staticmethod
    def _bearer_token(request: Request) -> str | None:
        authorization = request.headers.get("authorization") or request.headers.get("Authorization")
        if authorization and authorization.lower().startswith("bearer "):
            return authorization.split(" ", 1)[1].strip()
        return None

    def _is_ignored(self, normalized_path: str) -> bool:
        if normalized_path == "//":
            return True
        # Simple exact match on normalized paths like "/auth/login/"
        return normalized_path in self.ignored_paths
