from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Primary and foreign keys are named by convention; unique constraints, checks and indexes carry explicit names.
NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
