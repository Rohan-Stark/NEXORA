import hashlib
import hmac
import secrets

NODE_TOKEN_PREFIX = "dmn_"  # noqa: S105 - a public prefix, not a credential
INVITE_TOKEN_PREFIX = "dmi_"  # noqa: S105 - a public prefix, not a credential
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_node_token() -> str:
    return NODE_TOKEN_PREFIX + secrets.token_urlsafe(32)


def generate_invite_token() -> str:
    return INVITE_TOKEN_PREFIX + secrets.token_urlsafe(32)


def generate_invite_code() -> str:
    """Short human-readable code (no ambiguous 0/O/1/I), e.g. NXR-4K9P."""
    body = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))
    return f"NXR-{body}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def tokens_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode(), right.encode())
