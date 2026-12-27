"""Pydantic types shared by the API schemas of several features."""

from typing import Annotated

from pydantic import Field

Weekday = Annotated[int, Field(ge=0, le=6, description="0=Monday .. 6=Sunday")]
