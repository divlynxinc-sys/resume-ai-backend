import hashlib

import pytest
from pydantic import ValidationError

from app.schemas.user_schema import PasswordChange, ResetPasswordRequest, UserCreate, UserLogin
from app.utils.password_policy import COMMON_PASSWORDS, password_problem

# Same value as the web app's test: the two copies of the list must not drift.
LIST_SHA256 = "38da829a5161a634a70a8cfcf4db1aa5b6fb07e49bd4e95d7f05cf882fba59c6"


def entry_points(password):
    return [
        lambda: UserCreate(name="A", email="a@example.com", password=password),
        lambda: ResetPasswordRequest(token="t", new_password=password),
        lambda: PasswordChange(old_password="x", new_password=password, confirm_password=password),
    ]


@pytest.mark.parametrize("password, reason", [
    ("", "blank"), ("        ", "blank"), ("\t\n      ", "blank"), ("short7!", "at least 8"),
    ("  ab    ", "at least 8"), ("   abcdefg   ", "at least 8"), ("aaaaaaaa", "single character"),
    ("AaAaAaAa", "single character"), ("11111111111111", "single character"), ("  zzzzzzzzz  ", "single character"),
    ("password", "too common"), ("PASSWORD123", "too common"), ("Password1!", "too common"),
    ("  qwerty123  ", "too common"), ("12345678", "too common"), ("x1" * 65, "at most 128"),
])
def test_every_entry_point_refuses_with_the_same_message(password, reason):
    for build in entry_points(password):
        with pytest.raises(ValidationError) as caught:
            build()
        error = caught.value.errors()[0]
        assert error["type"] == "password_policy" and reason in error["msg"], error["msg"]
        assert not error["msg"].startswith("Value error")


@pytest.mark.parametrize("password", [
    "correct horse battery staple", "qzmvplrt", "Passw0rd!q9", "password123-but-longer", " padded passphrase ",
    "\u0633\u064a\u0631\u0629 \u0630\u0627\u062a\u064a\u0629", "\U0001F600\U0001F680" * 4, "ab" * 64,
])
def test_good_passwords_pass_everywhere_unaltered(password):
    assert password_problem(password) is None
    for build in entry_points(password):
        model = build()
        assert getattr(model, "password", None) in (password, None)
        assert getattr(model, "new_password", None) in (password, None)


@pytest.mark.parametrize("password", ["password", "aaaaaaaa", "x"])
def test_sign_in_still_accepts_older_weak_passwords(password):
    assert UserLogin(email="a@example.com", password=password, turnstile_token="t").password == password


def test_list_is_lower_case_long_enough_and_matches_the_web_copy():
    assert all(word == word.casefold() and len(word) >= 8 for word in COMMON_PASSWORDS)
    assert hashlib.sha256("\n".join(sorted(COMMON_PASSWORDS)).encode()).hexdigest() == LIST_SHA256
