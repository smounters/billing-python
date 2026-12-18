import hashlib
import hmac
import secrets
import time


def hmac_hex(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def new_nonce() -> str:
    return secrets.token_urlsafe(16)


def sign_request(
    secret: str,
    procedure: str,
    body: bytes,
    *,
    timestamp: int | str | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """Signature headers for one POST.

    `procedure` is "<service>/<method>"; the body must be the exact bytes sent.
    """
    ts = str(int(time.time()) if timestamp is None else timestamp)
    nonce = nonce or new_nonce()
    to_sign = f"{ts}\n{nonce}\n{procedure}\n{hashlib.sha256(body).hexdigest()}"
    return {
        "sm-timestamp": ts,
        "sm-nonce": nonce,
        "sm-signature": hmac_hex(secret, to_sign.encode()),
    }
