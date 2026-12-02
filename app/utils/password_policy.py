"""The one rule for new passwords (signup, reset and change). Sign-in is never checked against it.

Follows NIST SP 800-63B: length and a blocklist, no composition rules. The web app
mirrors this file in ``src/lib/password-policy.ts``; change both together.
"""
from typing import Annotated

from pydantic import AfterValidator
from pydantic_core import PydanticCustomError

PASSWORD_MIN = 8
PASSWORD_MAX = 128

# Lower case, compared without regard to case. Hand-curated, not a breach corpus.
COMMON_PASSWORDS = frozenset("""
0987654321 11223344 112233445566 12121212 123123123 123321123 123454321 123456123
12345678 123456780 123456789 1234567890 1234567891 12345678910 123456789a 12345678a
12345679 123456qwerty 1234abcd 123abc123 123qweasd 147258369 1q2w3e4r 1q2w3e4r5t
1qaz2wsx 1qazxsw2 87654321 987654321 a12345678 a123456789 abc12345 abc123456
abc123abc abcd1234 abcd@1234 abcdefg1 abcdefgh admin123 admin1234 admin@123
administrator allah786 arsenal123 asdf1234 asdfghjk asdfghjkl autumn2025 baseball
baseball1 basketball batman123 bismillah bismillah1 changeme changeme1 changeme123
charlie1 chelsea123 computer computer1 default1 dragon123 football football1
freedom1 guest123 hello123 hello1234 helloworld iloveu123 iloveyou iloveyou1
iloveyou2 india123 internet internet1 jennifer jessica1 jobsynk1 jobsynk123
jobsynk@123 jobsynkai jordan23 karachi123 killer123 lahore123 letmein!1 letmein1
letmein123 liverpool liverpool1 login123 master123 michael1 michelle monkey123
mypassword mypassword1 newpassword p@ssw0rd p@ssw0rd! p@ssw0rd1 p@ssword p@ssword1
pa55w0rd pa55word pakistan pakistan1 pakistan123 pass1234 pass@123 pass@1234
passpass passw0rd passw0rd! passw0rd1 password password! password01 password1
password1! password11 password12 password123 password123! password1234 password2 password2023
password2024 password2025 password2026 password99 password@123 pokemon123 princess princess1
q1w2e3r4 q1w2e3r4t5 qazwsxedc qweasdzxc qwer1234 qwerty1! qwerty12 qwerty123
qwerty123! qwerty1234 qwerty12345 qwertyqwerty qwertyui qwertyuiop resume123 resume1234
root1234 secret123 shadow123 spring2025 spring2026 starwars starwars1 summer123
summer2024 summer2025 summer2026 sunshine sunshine1 superman superman1 temp1234
test1234 test@123 testtest trustno1 user1234 welcome1 welcome1! welcome12
welcome123 welcome@123 whatever whatever1 winter2024 winter2025 winter2026 zaq12wsx
zxcvbnm1 zxcvbnm123
""".split())


def password_problem(password: str) -> str | None:
    """Why this may not be used as a new password, or None. The password is never altered."""
    if len(password) > PASSWORD_MAX:
        return f"Use at most {PASSWORD_MAX} characters."
    core = password.strip()
    if not core:
        return "The password cannot be blank."
    if len(core) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters, not counting spaces at the start or end."
    folded = core.casefold()
    if len(set(folded)) == 1:
        return "Do not repeat a single character."
    if folded in COMMON_PASSWORDS:
        return "That password is too common. Choose another one."
    return None


def _check(password: str) -> str:
    problem = password_problem(password)
    if problem:
        raise PydanticCustomError("password_policy", problem)
    return password


NewPassword = Annotated[str, AfterValidator(_check)]
