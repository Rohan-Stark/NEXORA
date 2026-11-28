from enum import StrEnum


class CollectionStatus(StrEnum):
    """Outcome of one discovery probe; probes degrade to a status instead of raising."""

    OK = "ok"
    NOT_PRESENT = "not_present"
    UNSUPPORTED = "unsupported"
    PERMISSION_DENIED = "permission_denied"
    UNAVAILABLE = "unavailable"
