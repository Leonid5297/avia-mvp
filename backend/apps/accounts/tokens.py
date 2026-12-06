"""JWT (HS256) на стандартной библиотеке — без внешних зависимостей.

Формат стандартный (header.payload.signature, base64url), поэтому токены читаются
любым JWT-инструментом. Здесь только подпись и проверка; что лежит в claims, решает
`services`. Алгоритм жёстко HS256: токены с alg=none и любым другим отклоняются.
"""

import base64
import hashlib
import hmac
import json
import time

from django.conf import settings

ALGORITHM = "HS256"
_HEADER = {"alg": ALGORITHM, "typ": "JWT"}


class TokenError(Exception):
    """Токен повреждён, подделан, просрочен или не того типа."""


def _b64encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text):
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError) as exc:
        raise TokenError("Токен повреждён.") from exc


def _json(data):
    return json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _sign(signing_input, key):
    return hmac.new(key.encode("utf-8"), signing_input, hashlib.sha256).digest()


def _key(key):
    return key or getattr(settings, "JWT_SIGNING_KEY", "") or settings.SECRET_KEY


def encode(payload, key=None):
    signing_input = (_b64encode(_json(_HEADER)) + "." + _b64encode(_json(payload))).encode("ascii")
    return signing_input.decode("ascii") + "." + _b64encode(_sign(signing_input, _key(key)))


def decode(token, expected_type=None, key=None, now=None):
    """Проверить подпись, срок и тип; вернуть claims. Любая проблема — TokenError."""
    parts = str(token or "").split(".")
    if len(parts) != 3:
        raise TokenError("Токен повреждён.")
    header_b64, payload_b64, signature_b64 = parts

    try:
        header = json.loads(_b64decode(header_b64))
        payload = json.loads(_b64decode(payload_b64))
    except (ValueError, UnicodeDecodeError) as exc:
        raise TokenError("Токен повреждён.") from exc
    if not isinstance(header, dict) or header.get("alg") != ALGORITHM:
        raise TokenError("Неподдерживаемый алгоритм подписи.")
    if not isinstance(payload, dict):
        raise TokenError("Токен повреждён.")

    expected = _sign((header_b64 + "." + payload_b64).encode("ascii"), _key(key))
    if not hmac.compare_digest(expected, _b64decode(signature_b64)):
        raise TokenError("Неверная подпись токена.")

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or (time.time() if now is None else now) >= exp:
        raise TokenError("Срок действия токена истёк.")
    if expected_type and payload.get("type") != expected_type:
        raise TokenError("Токен другого типа.")
    return payload


def make_token(subject, token_type, version, ttl, key=None, now=None):
    issued = int(time.time() if now is None else now)
    return encode(
        {"sub": str(subject), "type": token_type, "ver": version, "iat": issued, "exp": issued + int(ttl)},
        key,
    )
