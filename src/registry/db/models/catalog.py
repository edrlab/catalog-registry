"""The catalog aggregate: the row, its four value collections, and its links.

Every relationship sets ``lazy="raise_on_sql"``. Under async a lazy load raises
``MissingGreenlet``, whose message points nowhere useful; ``raise_on_sql`` fails at the
access site with a clear error, during development, which is where you want it. It also
means an N+1 cannot happen silently, a query that forgot ``selectinload`` raises rather
than quietly issuing N+1.
"""

import datetime
import uuid

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    Enum,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from registry.db.base import Base
from registry.db.models.link import Link
from registry.domain.enums import (
    CatalogColor,
    CatalogKind,
    CatalogStatus,
    CoverageScope,
    PublicationType,
)


def _pg_enum(enum_type: type, name: str) -> Enum:
    """Native Postgres enum, keyed on the member *values* rather than their Python names."""
    return Enum(enum_type, name=name, values_callable=lambda enum: [m.value for m in enum])


class Catalog(Base):
    __tablename__ = "catalogs"
    __table_args__ = (
        CheckConstraint("length(trim(title)) > 0", name="title_not_blank"),
        CheckConstraint("country_code = upper(country_code)", name="country_uppercase"),
        CheckConstraint(
            "status <> 'published' OR published_at IS NOT NULL", name="published_when_published"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        # A point is both coordinates or neither, finite and in range (NaN sorts above every
        # number, so the ranges refuse it), and never on a catalog that claims the whole world.
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="point_is_a_pair"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_in_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_in_range"),
        CheckConstraint(
            "coverage IS DISTINCT FROM 'global' OR latitude IS NULL", name="global_has_no_point"
        ),
        # The top-level feed's only query. A partial index is the right shape over ten rows
        # and stays right as the table grows.
        Index(
            "ix_catalogs_recommended",
            "recommended",
            postgresql_where=text("recommended AND status = 'published'"),
        ),
        Index("ix_catalogs_status", "status"),
        Index("ix_catalogs_country_code", "country_code"),
    )

    #: The catalog's only UUID. `metadata.identifier` in the OPDS output is rendered from it
    #: (`urn:uuid:{id}`), so it is not stored twice. See `rendering/catalog_renderer.py`.
    #:
    #: **The import supplies this value; it does not let the default fire.** `gen_random_uuid()`
    #: stays because the merged migration cannot be edited, but a random id is what the derived id
    #: exists to prevent: it is unaddressable for any catalog no feed lists. Any new write path
    #: goes through `cli/seed.py:resolve_catalog_id`.
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    status: Mapped[CatalogStatus] = mapped_column(
        _pg_enum(CatalogStatus, "catalog_status"), nullable=False, server_default="draft"
    )
    #: Optimistic-lock counter the admin API returns and checks. The write endpoints increment it.
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    recommended: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    color: Mapped[CatalogColor] = mapped_column(
        _pg_enum(CatalogColor, "catalog_color"), nullable=False, server_default="gray"
    )
    #: Nullable, a global catalog belongs to no country.
    country_code: Mapped[str | None] = mapped_column(
        CHAR(2), ForeignKey("countries.alpha2"), nullable=True
    )
    #: Free text, for display. Distance uses the point below, never the city.
    city: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The catalog's place, WGS84 degrees: where distance to a reader is measured from. Required
    #: for `local` coverage (checked with the document rules), optional for `subdivisions` and
    #: `country`, refused for `global`. Never in public JSON.
    latitude: Mapped[float | None] = mapped_column(Double, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Double, nullable=True)
    #: Nullable, no default. NULL means *not declared*; `global` means *worldwide*.
    #: Defaulting to `global` would be the registry asserting worldwide reach on a catalog's
    #: behalf, and it collapses a distinction geographic ranking will depend on.
    coverage: Mapped[CoverageScope | None] = mapped_column(
        _pg_enum(CoverageScope, "coverage_scope"), nullable=True
    )
    submitter_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitter_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: Maintained by a trigger, not an ORM `onupdate`: the trigger also fires for the direct
    #: SQL the seed script and any future data migration perform.
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    published_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    kinds: Mapped[list["CatalogKindRow"]] = relationship(
        cascade="all, delete-orphan", lazy="raise_on_sql"
    )
    publication_types: Mapped[list["CatalogPublicationTypeRow"]] = relationship(
        cascade="all, delete-orphan", lazy="raise_on_sql"
    )
    languages: Mapped[list["CatalogLanguageRow"]] = relationship(
        cascade="all, delete-orphan",
        lazy="raise_on_sql",
        order_by="(CatalogLanguageRow.position, CatalogLanguageRow.language_tag)",
    )
    subdivisions: Mapped[list["CatalogSubdivisionRow"]] = relationship(
        cascade="all, delete-orphan", lazy="raise_on_sql"
    )
    links: Mapped[list[Link]] = relationship(cascade="all, delete-orphan", lazy="raise_on_sql")


#: The child tables have no separate `catalog_id` index: their primary key starts with it, and
#: serves every "children of this catalog" lookup.


class CatalogKindRow(Base):
    """At least one kind per catalog. Enforced in the service, a table-level constraint
    cannot express "the collection is non-empty" without a deferred trigger."""

    __tablename__ = "catalog_kinds"

    catalog_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalogs.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[CatalogKind] = mapped_column(
        _pg_enum(CatalogKind, "catalog_kind"), primary_key=True
    )


class CatalogPublicationTypeRow(Base):
    __tablename__ = "catalog_publication_types"

    catalog_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalogs.id", ondelete="CASCADE"), primary_key=True
    )
    publication_type: Mapped[PublicationType] = mapped_column(
        _pg_enum(PublicationType, "publication_type"), primary_key=True
    )


class CatalogLanguageRow(Base):
    __tablename__ = "catalog_languages"
    __table_args__ = (
        # Lowercasing made structural: an uppercase tag cannot be stored, so a comparison
        # against a lowercase Accept-Language cannot silently return an empty feed.
        CheckConstraint("language_tag = lower(language_tag)", name="language_tag_lowercase"),
    )

    catalog_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalogs.id", ondelete="CASCADE"), primary_key=True
    )
    #: RFC 5646's practical maximum for a well-formed tag. A sanity bound, not a business rule.
    language_tag: Mapped[str] = mapped_column(String(35), primary_key=True)
    #: The editor's order, 0 first: a reading app cannot tell which language matters most.
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")


class CatalogSubdivisionRow(Base):
    __tablename__ = "catalog_subdivisions"
    __table_args__ = (
        CheckConstraint(
            "subdivision_code = upper(subdivision_code)", name="subdivision_code_uppercase"
        ),
        #: Reverse lookup, "which catalogs use this subdivision": name reloads, future filters.
        Index("ix_catalog_subdivisions_subdivision_code", "subdivision_code"),
    )

    catalog_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalogs.id", ondelete="CASCADE"), primary_key=True
    )
    subdivision_code: Mapped[str] = mapped_column(
        String(6), ForeignKey("subdivisions.code"), primary_key=True
    )
