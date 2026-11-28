import base64
import binascii
import hmac
import json
from datetime import datetime
from uuid import UUID

from nexora_coordinator.core.exceptions import ValidationFailed

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


def encode_cursor(sort_key: datetime, item_id: UUID, secret: str) -> str:
    raw = json.dumps({"t": sort_key.isoformat(), "i": str(item_id)}, separators=(",", ":")).encode()
    signature = hmac.digest(secret.encode(), raw, "sha256")
    return base64.urlsafe_b64encode(signature + raw).decode().rstrip("=")


def decode_cursor(cursor: str, secret: str) -> tuple[datetime, UUID]:
    try:
        if len(cursor) > 512:
            raise ValueError("cursor too long")
        padded = cursor + "=" * (-len(cursor) % 4)
        signed = base64.b64decode(padded, altchars=b"-_", validate=True)
        signature, raw = signed[:32], signed[32:]
        if not hmac.compare_digest(signature, hmac.digest(secret.encode(), raw, "sha256")):
            raise ValueError("invalid signature")
        data = json.loads(raw)
        sort_key = datetime.fromisoformat(data["t"])
        if sort_key.tzinfo is None:
            raise ValueError("naive timestamp")
        return sort_key, UUID(data["i"])
    except (binascii.Error, ValueError, KeyError, TypeError, UnicodeDecodeError) as error:
        raise ValidationFailed(field="cursor", problem="is not a valid cursor") from error
