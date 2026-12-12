from typing import Annotated, List, Optional

from ninja import Schema
from pydantic import StringConstraints

from core.schemas import ListMeta

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class OptionOut(Schema):
    id: int
    name: str
    description: str
    is_active: bool


class OptionListOut(Schema):
    success: bool
    message: str
    data: Optional[List[OptionOut]] = None
    meta: Optional[ListMeta] = None


class OptionResponse(Schema):
    success: bool
    message: str
    data: Optional[OptionOut] = None


class OptionCreateIn(Schema):
    name: Name
    description: Description = ''
    is_active: bool = True


class OptionUpdateIn(Schema):
    """Every field optional: only what is sent changes."""

    name: Optional[Name] = None
    description: Optional[Description] = None
    is_active: Optional[bool] = None


class WorkTypeOut(OptionOut):
    asks_days: bool


class WorkTypeListOut(Schema):
    success: bool
    message: str
    data: Optional[List[WorkTypeOut]] = None
    meta: Optional[ListMeta] = None


class WorkTypeResponse(Schema):
    success: bool
    message: str
    data: Optional[WorkTypeOut] = None


class WorkTypeCreateIn(OptionCreateIn):
    asks_days: bool = False


class WorkTypeUpdateIn(OptionUpdateIn):
    asks_days: Optional[bool] = None
