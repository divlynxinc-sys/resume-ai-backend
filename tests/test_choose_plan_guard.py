from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

import pytest

from app.core.config import SubscriptionState
from app.routers import pricing as pricing_router


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._result


class _FakeDb:
    def __init__(self, result):
        self._result = result
        self.committed = False

    def query(self, *a, **k):
        return _FakeQuery(self._result)

    def add(self, *a, **k):
        pass

    def commit(self):
        self.committed = True


class _FakePlan:
    id = 1
    name = "Free"
    price = 0
    credits = 5
    is_active = True


class _FakeUser:
    def __init__(self, *, plan_id, subscription_state, role="user"):
        self.plan_id = plan_id
        self.subscription_state = subscription_state
        self.subscription_period_end = None
        self.role = role
        self.credits_remaining = 999


def test_active_subscriber_cannot_downgrade_to_free_via_choose_plan():
    user = _FakeUser(plan_id=7, subscription_state=SubscriptionState.active)
    db = _FakeDb(_FakePlan())

    with pytest.raises(HTTPException) as exc:
        pricing_router.choose_plan(plan_id=1, db=db, user=user)

    assert exc.value.status_code == 400
    assert user.plan_id == 7  # unchanged
    assert user.credits_remaining == 999  # unchanged
    assert db.committed is False


def test_never_subscribed_user_can_still_choose_the_free_plan():
    user = _FakeUser(plan_id=None, subscription_state=SubscriptionState.expired)
    db = _FakeDb(_FakePlan())

    result = pricing_router.choose_plan(plan_id=1, db=db, user=user)

    assert user.plan_id == 1
    assert user.credits_remaining == 5
    assert db.committed is True
    assert result["credits"] == 5


@pytest.mark.parametrize("days_until_end", [1, -1])
def test_reserved_subscription_keeps_paid_plan_until_its_period_ends(days_until_end):
    user = _FakeUser(plan_id=7, subscription_state=SubscriptionState.canceled_reserved)
    user.subscription_period_end = datetime.now(timezone.utc) + timedelta(days=days_until_end)
    db = _FakeDb(_FakePlan())

    if days_until_end > 0:
        with pytest.raises(HTTPException) as exc:
            pricing_router.choose_plan(plan_id=1, db=db, user=user)
        assert exc.value.status_code == 400
        assert (user.plan_id, user.credits_remaining, db.committed) == (7, 999, False)
    else:
        pricing_router.choose_plan(plan_id=1, db=db, user=user)
        assert (user.plan_id, user.credits_remaining, db.committed) == (1, 5, True)
