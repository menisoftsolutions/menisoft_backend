import re
from typing import Annotated, List, Optional

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from ninja import Schema
from pydantic import AfterValidator, Field, StringConstraints

from accounts.models import normalize_phone
from core.schemas import ListMeta


def _check_email(value):
    if value:
        try:
            validate_email(value)
        except ValidationError:
            raise ValueError('Enter a valid email address.')
    return value


def _check_phone(value):
    if not value:
        return value
    phone = normalize_phone(value)
    if not re.fullmatch(r'\+?[\d\s().-]+', value) or not re.fullmatch(r'[2-9][0-9]{9}', phone):
        raise ValueError('Enter a valid 10-digit phone number.')
    return phone


def _text(min_length=0, max_length=150):
    return Annotated[str, StringConstraints(
        strip_whitespace=True, min_length=min_length, max_length=max_length)]


Name = _text(2, 150)
Code = _text(1, 30)
Phone = Annotated[_text(0, 20), AfterValidator(_check_phone)]
Address = _text(0, 500)
Email = Annotated[_text(0, 254), AfterValidator(_check_email)]

Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
Radius = Annotated[int, Field(ge=20, le=5000)]


class BranchOut(Schema):
    id: int
    name: str
    code: str
    phone: str
    email: str
    address: str
    is_online: bool
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    radius_m: int
    is_active: bool


class BranchChoiceOut(Schema):
    id: int
    name: str
    is_active: bool


class BranchChoiceListOut(Schema):
    success: bool
    message: str
    data: Optional[List[BranchChoiceOut]] = None


class BranchListOut(Schema):
    success: bool
    message: str
    data: Optional[List[BranchOut]] = None
    meta: Optional[ListMeta] = None


class BranchResponse(Schema):
    success: bool
    message: str
    data: Optional[BranchOut] = None


class PointIn(Schema):
    latitude: Latitude
    longitude: Longitude


class AddressOut(Schema):
    address: str


class AddressResponse(Schema):
    success: bool
    message: str
    data: Optional[AddressOut] = None


class BranchCreateIn(Schema):
    name: Name
    code: Code
    phone: Phone = ''
    email: Email = ''
    address: Address = ''
    is_online: bool = False
    latitude: Optional[Latitude] = None
    longitude: Optional[Longitude] = None
    radius_m: Radius = 150
    is_active: bool = True


class BranchUpdateIn(Schema):
    """Every field optional: only what is sent changes."""

    name: Optional[Name] = None
    code: Optional[Code] = None
    phone: Optional[Phone] = None
    email: Optional[Email] = None
    address: Optional[Address] = None
    is_online: Optional[bool] = None
    # null clears the location
    latitude: Optional[Latitude] = None
    longitude: Optional[Longitude] = None
    radius_m: Optional[Radius] = None
    is_active: Optional[bool] = None
