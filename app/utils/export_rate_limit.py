"""
Per-user rate limit for the resume export endpoints.

Export shares a single process-wide renderer lock (see app/utils/pdf_renderer.py),
so one account hammering /resumes/export/pdf can stall exports for every other
user. There is no rate limiter anywhere else in the backend, so this adds the
smallest useful one: reuse AIUsageEvent (already a shared, DB-backed, per-user
event log -- works correctly with multiple API replicas, unlike an in-memory
counter) with a dedicated feature key and a short rolling window, independent of
the weekly AI usage caps and their plan multipliers.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import Roles
from app.models.ai_usage import AIUsageEvent
from app.models.user import User

EXPORT_WINDOW_SECONDS = 60
EXPORT_LIMIT_PER_WINDOW = 10


def enforce_export_rate_limit(db: Session, user: User, feature: str) -> None:
    """Raise 429 once `user` has made EXPORT_LIMIT_PER_WINDOW calls to `feature`
    in the last EXPORT_WINDOW_SECONDS. Admins bypass, matching the existing
    usage-limit convention. Records the event up front, like enforce_usage_limit,
    so the slot is spent even if the render itself later fails."""
    if (user.role or Roles.user) == Roles.admin:
        return

    now = datetime.now(timezone.utc)
    window_start = now - timedelta(seconds=EXPORT_WINDOW_SECONDS)

    used = (
        db.query(func.count(AIUsageEvent.id))
        .filter(
            AIUsageEvent.user_id == user.id,
            AIUsageEvent.feature == feature,
            AIUsageEvent.created_at >= window_start,
        )
        .scalar()
        or 0
    )
    if used >= EXPORT_LIMIT_PER_WINDOW:
        oldest = (
            db.query(func.min(AIUsageEvent.created_at))
            .filter(
                AIUsageEvent.user_id == user.id,
                AIUsageEvent.feature == feature,
                AIUsageEvent.created_at >= window_start,
            )
            .scalar()
        )
        if oldest is not None and oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=timezone.utc)
        retry_at = (oldest or now) + timedelta(seconds=EXPORT_WINDOW_SECONDS)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "export_rate_limited",
                "message": "Too many exports. Please wait a moment and try again.",
                "retry_at": retry_at.isoformat(),
            },
            headers={"Retry-After": str(max(1, int((retry_at - now).total_seconds())))},
        )

    db.add(AIUsageEvent(user_id=user.id, feature=feature, created_at=now))
    db.commit()
