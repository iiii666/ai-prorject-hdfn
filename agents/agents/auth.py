"""Local accounts for an explicitly enabled shared agent-lab deployment."""
import base64
import contextvars
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

ITERATIONS = 600_000
SESSION_SECONDS = 8 * 60 * 60
USERNAME = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")


@dataclass(frozen=True)
class Principal:
    username: str
    role: str = "user"


LOCAL = Principal("local", "admin")
_principal = contextvars.ContextVar("lab_principal", default=LOCAL)


def current_principal():
    return _principal.get()


def set_principal(principal):
    return _principal.set(principal)


def reset_principal(token):
    _principal.reset(token)


def password_hash(password, salt=None):
    if not isinstance(password, str) or not 12 <= len(password) <= 512:
        raise ValueError("비밀번호는 12~512자여야 한다")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password, encoded):
    try:
        algorithm, rounds, salt, expected = encoded.split("$")
        rounds = int(rounds)
        if algorithm != "pbkdf2_sha256" or not 600_000 <= rounds <= 2_000_000 or len(password) > 512:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt, validate=True), rounds)
        return hmac.compare_digest(actual, base64.b64decode(expected, validate=True))
    except (ValueError, TypeError):
        return False


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class AuthService:
    def __init__(self, store):
        self.store = store
        # Same password derivation is performed for unknown users.
        self.dummy_hash = password_hash("not-a-valid-password", b"\0" * 16)

    def login(self, username, password):
        if not self.store.auth_allow_attempt(username):
            raise ValueError("로그인 시도가 너무 많습니다. 잠시 후 다시 시도하세요.")
        user = self.store.auth_user(username) if USERNAME.fullmatch(username or "") else None
        valid = verify_password(password or "", user["password_hash"] if user else self.dummy_hash)
        if not user or not valid or user["disabled"]:
            raise ValueError("아이디 또는 비밀번호가 올바르지 않습니다.")
        token = secrets.token_urlsafe(32)
        self.store.auth_create_session(token_hash(token), user["username"], SESSION_SECONDS)
        return token

    def authenticate(self, token):
        if not token or len(token) > 128:
            return None
        user = self.store.auth_session(token_hash(token))
        return Principal(user["username"], user["role"]) if user and not user["disabled"] else None

    def logout(self, token):
        if token and len(token) <= 128:
            self.store.auth_delete_session(token_hash(token))
