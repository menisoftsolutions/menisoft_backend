import datetime
from typing import Annotated, List, Optional

from ninja import Field, Schema
from pydantic import StringConstraints

Year = Annotated[int, Field(ge=2000, le=2100)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)]


class YearIn(Schema):
    year: Year


class HolidayIn(Schema):
    date: datetime.date
    name: Name


class HolidayNameIn(Schema):
    name: Name


class HolidayOut(Schema):
    id: int
    date: datetime.date
    name: str
    source: str


class HolidayResponse(Schema):
    success: bool
    message: str
    data: Optional[HolidayOut] = None


class YearOut(Schema):
    holidays: List[HolidayOut]
    # whether the government's list for the year has been stored
    fetched: bool


class YearResponse(Schema):
    success: bool
    message: str
    data: Optional[YearOut] = None


class MessageOut(Schema):
    success: bool
    message: str
    data: None = None
