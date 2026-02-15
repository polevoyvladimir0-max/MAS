"""Shared schema components — FDI validation, base configs."""

from pydantic import ConfigDict, field_validator

# Valid FDI tooth numbers: 11-18, 21-28, 31-38, 41-48
VALID_FDI_NUMBERS: set[int] = set()
for quadrant_start in (11, 21, 31, 41):
    for offset in range(8):
        VALID_FDI_NUMBERS.add(quadrant_start + offset)


def validate_fdi_number(v: int) -> int:
    """Validate FDI tooth number is within valid dental quadrants."""
    if v not in VALID_FDI_NUMBERS:
        raise ValueError(
            f"Invalid FDI number {v}. Must be in ranges: 11-18, 21-28, 31-38, 41-48"
        )
    return v


# Common model config for all ORM-based response schemas
ORM_CONFIG = ConfigDict(from_attributes=True)
