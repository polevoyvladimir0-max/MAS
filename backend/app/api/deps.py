"""Shared API dependencies — auth stub, db session."""

import logging

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.user import User
from app.models.enums import UserRole

logger = logging.getLogger(__name__)


async def get_current_user(
    db: AsyncSession = Depends(get_db),
) -> User:
    """Auth stub — returns the first doctor from demo seed.

    In Phase 3 this will be replaced with JWT validation.
    """
    result = await db.execute(
        select(User).where(User.role == UserRole.DOCTOR.value).limit(1)
    )
    user = result.scalar_one_or_none()
    if user is None:
        logger.error("No demo doctor found. Run seed first: python -m app.db.seed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No demo doctor found. Run the seed script first.",
        )
    return user
