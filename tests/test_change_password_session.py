from app.core.security import get_current_user
from app.routers.profile import change_password
from app.schemas.user_schema import PasswordChange
from app.utils import auth_sessions
from app.utils.auth_utils import hash_password

from test_auth_sessions import _rejected, db, user  # noqa: F401 - shared fixtures


def test_password_change_returns_working_tokens_and_ends_other_sessions(db, user):  # noqa: F811
    user.password_hash = hash_password("OldPassw0rd!")
    db.commit()
    here, elsewhere = auth_sessions.start_session(db, user), auth_sessions.start_session(db, user)

    fresh = change_password(
        PasswordChange(old_password="OldPassw0rd!", new_password="NewPassw0rd!", confirm_password="NewPassw0rd!"),
        db=db, user=user,
    )

    assert get_current_user(fresh.access_token, db).id == user.id
    _rejected(lambda: get_current_user(here.access_token, db))
    _rejected(lambda: get_current_user(elsewhere.access_token, db))
