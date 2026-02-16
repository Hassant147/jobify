from __future__ import annotations

import json
import time
from typing import Any

import jwt
import requests
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWTError
from jwt.algorithms import RSAAlgorithm

from core.config import settings

_JWKS_CACHE_SECONDS = 60 * 30
_JWKS_CACHE: dict[str, Any] = {"expires_at": 0.0, "keys": {}}

security = HTTPBearer(auto_error=False)


class AuthenticatedUser(dict):
    @property
    def user_id(self) -> str:
        return str(self["user_id"])

    @property
    def email(self) -> str | None:
        value = self.get("email")
        if not isinstance(value, str):
            return None
        email = value.strip()
        return email or None


def _fetch_jwks() -> dict[str, Any]:
    if not settings.supabase_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY.",
        )

    now = time.time()
    if _JWKS_CACHE["keys"] and _JWKS_CACHE["expires_at"] > now:
        return _JWKS_CACHE["keys"]

    jwks_url = f"{settings.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
    try:
        response = requests.get(jwks_url, timeout=10)
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unable to fetch Supabase JWKS: {exc}",
        ) from exc

    keys = payload.get("keys") if isinstance(payload, dict) else None
    if not isinstance(keys, list):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase JWKS payload is invalid.",
        )

    key_by_kid: dict[str, dict[str, Any]] = {}
    for key in keys:
        if isinstance(key, dict):
            kid = key.get("kid")
            if isinstance(kid, str) and kid:
                key_by_kid[kid] = key

    _JWKS_CACHE["keys"] = key_by_kid
    _JWKS_CACHE["expires_at"] = now + _JWKS_CACHE_SECONDS
    return key_by_kid


def _verify_token(token: str) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(token)
    except PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token header") from exc

    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token is missing key id")

    jwks = _fetch_jwks()
    jwk = jwks.get(kid)
    if not jwk:
        # Refresh cache once in case of key rotation.
        _JWKS_CACHE["expires_at"] = 0.0
        jwks = _fetch_jwks()
        jwk = jwks.get(kid)
        if not jwk:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown token key id")

    try:
        public_key = RSAAlgorithm.from_jwk(json.dumps(jwk))
        payload = jwt.decode(
            token,
            key=public_key,
            algorithms=["RS256"],
            issuer=f"{settings.supabase_url.rstrip('/')}/auth/v1" if settings.supabase_url else None,
            options={"verify_aud": False},
        )
    except PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token") from exc

    return payload


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> AuthenticatedUser:
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY.",
        )

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

    claims = _verify_token(credentials.credentials)
    user_id = claims.get("sub")
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token missing subject")

    email = claims.get("email")
    normalized_email = email.strip() if isinstance(email, str) else None

    return AuthenticatedUser(user_id=user_id, email=normalized_email)
