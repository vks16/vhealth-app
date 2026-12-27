"""The SQLAlchemy declarative base every model inherits from."""
from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all ORM models; ``Base.metadata`` is what Alembic and the BYO schema builder read."""
    pass
