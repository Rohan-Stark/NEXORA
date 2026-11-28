import hashlib
import hmac
import secrets

NODE_TOKEN_PREFIX = "dmn_"  # noqa: S105 - a public prefix, not a credential


def generate_node_token() -> str:
    return NODE_TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def tokens_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode(), right.encode())
