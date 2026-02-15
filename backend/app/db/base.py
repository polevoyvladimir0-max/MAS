"""Re-export Base from models for backward compatibility."""

from app.models.base import Base  # noqa: F401

__all__ = ["Base"]
