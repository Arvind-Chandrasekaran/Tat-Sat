"""SQLAlchemy models for the `domain` schema.

Alembic compares these with the database to autogenerate migrations. Functions, triggers,
row level security, grants and policies are not visible to it: write those by hand.
"""

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "domain"


class Base(DeclarativeBase):
    # Same names Postgres generates by default. Check constraints need an explicit name.
    metadata = MetaData(
        schema=SCHEMA,
        naming_convention={
            "pk": "%(table_name)s_pkey",
            "fk": "%(table_name)s_%(column_0_N_name)s_fkey",
            "uq": "%(table_name)s_%(column_0_N_name)s_key",
            "ix": "%(table_name)s_%(column_0_N_name)s_idx",
        },
    )
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
    }


# Owned by Supabase. Declared only so foreign keys can point at it; env.py keeps it out
# of migrations.
Table("users", Base.metadata, Column("id", Uuid, primary_key=True), schema="auth")


class UserStatus(enum.Enum):
    ACTIVE = "active"
    DEACTIVATED = "deactivated"
    ARCHIVED = "archived"
    DELETED = "deleted"


class PostStatus(enum.Enum):
    ACTIVE = "active"
    DELETED = "deleted"
    PENDING = "pending"
    REJECTED = "rejected"


class PostVisibility(enum.Enum):
    PUBLIC = "public"
    PRIVATE = "private"


class MediaType(enum.Enum):
    VIDEO = "video"
    IMAGE = "image"
    AUDIO = "audio"
    UNKNOWN = "UNKNOWN"


class PostMediaStatus(enum.Enum):
    ACTIVE = "active"
    REJECTED = "rejected"
    PENDING = "pending"
    DELETED = "deleted"


def pg_enum(cls: type[enum.Enum], name: str) -> Enum:
    """Map to a Postgres enum using the member values, not the Python names."""
    return Enum(
        cls, name=name, schema=SCHEMA, values_callable=lambda e: [m.value for m in e]
    )


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"comment": "direct one to one mapping with auth.users"}

    id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    username: Mapped[str] = mapped_column(String, unique=True)
    status: Mapped[UserStatus] = mapped_column(
        pg_enum(UserStatus, "user_status"), server_default=UserStatus.ACTIVE.value
    )




class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (
        CheckConstraint(
            "char_length(text) >= 1 AND char_length(text) <= 280", name="posts_text_length_check"
        ),
        CheckConstraint(
            "long_text IS NULL OR char_length(long_text) <= 10000",
            name="posts_long_text_length_check",
        ),
        UniqueConstraint(
            "messaging_queue_name",
            "messaging_queue_post_id",
            name="posts_queue_name_post_id_unique",
        ),
        {"comment": "Posts represent a node in our knowledge graph"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=func.gen_random_uuid()
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("domain.users.id"), server_default=func.gen_random_uuid()
    )
    text: Mapped[str]
    long_text: Mapped[str | None]
    external_link: Mapped[str | None]
    parent_post_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("domain.posts.id"))
    post_status: Mapped[PostStatus] = mapped_column(pg_enum(PostStatus, "post_status"))
    post_user_visibility: Mapped[PostVisibility] = mapped_column(
        pg_enum(PostVisibility, "post_user_status")
    )
    messaging_queue_post_id: Mapped[str | None] = mapped_column(
        comment="unique id of post within a messaging queue"
    )
    messaging_queue_name: Mapped[str | None] = mapped_column(
        comment="name of the messaging queue from with this post was inserted"
    )


class PostMedia(Base):
    __tablename__ = "post_media"
    __table_args__ = (
        CheckConstraint(
            "display_order >= 1 AND display_order <= 4", name="post_media_display_order_check"
        ),
        UniqueConstraint(
            "post_id", "display_order", name="post_media_post_id_display_order_key"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=func.gen_random_uuid()
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    post_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("domain.posts.id", name="media_post_id_fkey"),
        server_default=func.gen_random_uuid(),
    )
    media_type: Mapped[MediaType] = mapped_column(
        pg_enum(MediaType, "media_type"), server_default=MediaType.UNKNOWN.value
    )
    storage_path: Mapped[str]
    display_order: Mapped[int]
    post_media_status: Mapped[PostMediaStatus] = mapped_column(
        pg_enum(PostMediaStatus, "post_media_status")
    )


class PostLink(Base):
    __tablename__ = "post_links"
    __table_args__ = (
        UniqueConstraint("up_post_id", "down_post_id", name="unique_up_post_down_post_order"),
        {"comment": "Relations between 2 nodes (aka posts)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=func.gen_random_uuid()
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    up_post_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("domain.posts.id"))
    down_post_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("domain.posts.id"))
    weight: Mapped[Decimal | None] = mapped_column(Numeric, server_default=text("1"))
    count: Mapped[int | None] = mapped_column(BigInteger, server_default=text("0"))


class PostLinkUser(Base):
    __tablename__ = "post_links_users"

    link_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("domain.post_links.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("domain.users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        server_default=text("timezone('utc'::text, now())")
    )
