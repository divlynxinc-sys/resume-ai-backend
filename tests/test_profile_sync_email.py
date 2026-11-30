from app.routers import profile as profile_router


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

    def refresh(self, *a, **k):
        pass


class _FakeResume:
    def __init__(self, content):
        self.content = content


class _FakeUser:
    def __init__(self):
        self.id = 1
        self.name = "Original Name"
        self.email = "owner@example.com"
        self.phone = None
        self.location = None
        self.linkedin_url = None
        self.portfolio_url = None
        self.role = "user"
        self.credits_remaining = 0
        self.onboarding_completed = True


def test_sync_from_resume_does_not_change_the_login_email():
    resume = _FakeResume({"info": {
        "full_name": "New Name",
        "email": "someone@other.com",
        "phone": "+1 555 0100",
    }})
    user = _FakeUser()
    db = _FakeDb(resume)

    result = profile_router.sync_profile_from_resume(resume_id=1, db=db, user=user)

    assert user.email == "owner@example.com"
    assert result.email == "owner@example.com"
    assert user.name == "New Name"
    assert user.phone == "+1 555 0100"
    assert db.committed is True


def test_sync_from_resume_truncates_an_overlong_name():
    resume = _FakeResume({"info": {"full_name": "N" * 400}})
    user = _FakeUser()
    db = _FakeDb(resume)

    profile_router.sync_profile_from_resume(resume_id=1, db=db, user=user)

    assert len(user.name) == 255
