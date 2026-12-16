"""Declarative base and the metadata naming convention.

The convention must be set before the first migration. Without it Postgres names constraints
itself and Alembic cannot reliably drop them later, a ``DROP CONSTRAINT`` that works on one
machine and not another.
"""

from typing import Any

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


#: Tables autogenerate must leave alone: PostGIS's own coordinate systems, and `boundaries`, whose
#: `geometry` column SQLAlchemy cannot reflect; it is written in raw SQL by its migration.
UNMODELLED_TABLES = frozenset({"spatial_ref_sys", "boundaries"})


def include_name(name: str | None, type_: str, _parent_names: Any) -> bool:
    """Alembic's `include_name` hook: compare every table but the unmodelled ones."""
    return not (type_ == "table" and name in UNMODELLED_TABLES)
