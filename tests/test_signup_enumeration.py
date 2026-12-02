import importlib
import pkgutil
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.routers import auth
from app.schemas.user_schema import SignupOtpSend
from app.utils import email_utils, signup_verification as verification

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


class _Db:
    def __init__(self, registered):
        self.registered = registered

    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def first(self):
        return (1,) if self.registered else None


class _Request:
    client = None


def _send(monkeypatch, registered, delivered=True):
    monkeypatch.setenv("SIGNUP_OTP_HMAC_KEY", "signup-code-test-key-local-only-unique")
    monkeypatch.setenv("FRONTEND_URL", "https://app.example.test/")
    seen = {"steps": []}
    monkeypatch.setattr(auth, "verify_turnstile", lambda *a, **k: seen["steps"].append("turnstile"))
    monkeypatch.setattr(verification, "utc_now", lambda: NOW)
    monkeypatch.setattr(verification, "reserve_send", lambda *a: seen["steps"].append("reserve") or NOW + timedelta(seconds=60))

    def activate(_db, email, challenge, digest, now):
        seen.update(digest=digest, challenge=challenge)
        seen["steps"].append("activate")
        return now + timedelta(minutes=10)

    monkeypatch.setattr(verification, "activate_code", activate)
    monkeypatch.setattr(auth, "send_signup_otp_email", lambda email, code, *a: seen.update(mail="code", code=code) or delivered)
    monkeypatch.setattr(auth, "send_signup_existing_account_email",
                        lambda email, login, reset, _id: seen.update(mail="existing", links=(login, reset)) or delivered)
    payload = SignupOtpSend(email="Someone@Example.com", turnstile_token="t")
    seen["reply"] = lambda: auth.signup_send_otp(payload, _Request(), _Db(registered))
    return seen


def test_registered_and_new_addresses_get_the_same_reply_and_do_the_same_work(monkeypatch):
    replies, steps = [], []
    for registered in (False, True):
        seen = _send(monkeypatch, registered)
        reply = seen["reply"]().model_dump()
        reply.pop("challenge_id")  # random in both cases
        replies.append(reply)
        steps.append(seen["steps"])
    assert replies[0] == replies[1]
    assert steps[0] == steps[1] == ["turnstile", "reserve", "activate"]


def test_registered_address_gets_an_account_email_and_an_unusable_code(monkeypatch):
    seen = _send(monkeypatch, True)
    seen["reply"]()
    assert seen["mail"] == "existing"
    assert seen["links"] == ("https://app.example.test/login", "https://app.example.test/forgot-password")
    guesses = {verification.otp_digest("someone@example.com", seen["challenge"], f"{n:06d}") for n in range(0, 1_000_000, 997)}
    assert seen["digest"] not in guesses


def test_new_address_still_gets_a_code_that_matches(monkeypatch):
    seen = _send(monkeypatch, False)
    seen["reply"]()
    assert seen["mail"] == "code"
    assert seen["digest"] == verification.otp_digest("someone@example.com", seen["challenge"], seen["code"])


@pytest.mark.parametrize("registered", [False, True])
def test_delivery_failure_looks_the_same_for_both(monkeypatch, registered):
    seen = _send(monkeypatch, registered, delivered=False)
    with pytest.raises(HTTPException) as failure:
        seen["reply"]()
    assert failure.value.status_code == 503 and failure.value.detail["code"] == "signup_email_unavailable"


def test_account_email_has_its_links_and_no_code(monkeypatch):
    sent = {}
    monkeypatch.setattr(email_utils, "_deliver_signup_email",
                        lambda to, subject, html, text, _id: sent.update(subject=subject, html=html, text=text) or True)
    assert email_utils.send_signup_existing_account_email("a@example.com", "https://x/login", "https://x/forgot-password", "id")
    for body in (sent["html"], sent["text"]):
        assert "https://x/login" in body and "https://x/forgot-password" in body and "{{" not in body
