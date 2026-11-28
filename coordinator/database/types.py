from enum import StrEnum
from typing import Any

import sqlalchemy as sa


class EnumText[E: StrEnum](sa.types.TypeDecorator[E]):
    """Stores a StrEnum as plain text; the value set is enforced by a named CHECK constraint (DM-0018)."""

    impl = sa.Text
    cache_ok = True

    def __init__(self, enum_class: type[E]) -> None:
        super().__init__()
        self.enum_class = enum_class

    def process_bind_param(self, value: E | str | None, dialect: sa.Dialect) -> str | None:
        if value is None:
            return None
        return self.enum_class(value).value

    def process_result_value(self, value: Any, dialect: sa.Dialect) -> E | None:
        return None if value is None else self.enum_class(value)


def in_values(column: str, enum_class: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum_class)
    return f"{column} IN ({values})"
