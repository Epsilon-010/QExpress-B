from datetime import datetime
from uuid import UUID, uuid4

import jwt

from app.modules.auth.domain.session import AccessClaims
from app.modules.users.domain.user import Role

_ALGORITHM = "HS256"
_REQUIRED_CLAIMS = ["sub", "role", "sv", "sid", "exp", "jti"]


class JwtAccessTokenCodec:
    """Access tokens as HS256 JWTs. Only this algorithm is accepted, whatever the token header says."""

    def __init__(self, secret: str) -> None:
        self._secret = secret

    def encode(self, claims: AccessClaims, expires_at: datetime) -> str:
        payload = {
            "sub": str(claims.user_id),
            "role": claims.role.value,
            "sv": claims.session_version,
            "sid": str(claims.session_id),
            "exp": expires_at,
            "jti": uuid4().hex,
        }
        return jwt.encode(payload, self._secret, algorithm=_ALGORITHM)

    def decode(self, token: str) -> AccessClaims | None:
        try:
            payload = jwt.decode(token, self._secret, algorithms=[_ALGORITHM], options={"require": _REQUIRED_CLAIMS})
            return AccessClaims(
                user_id=UUID(payload["sub"]),
                role=Role(payload["role"]),
                session_version=int(payload["sv"]),
                session_id=UUID(payload["sid"]),
            )
        except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
            return None
