from typing import Annotated, Optional

from ninja import Schema
from pydantic import Field, StringConstraints


class ListParams(Schema):
    """Query params every list takes. Without `page` it returns every match."""

    search: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    active: Optional[bool] = None
    page: Annotated[Optional[int], Field(ge=1)] = None
    page_size: Annotated[int, Field(ge=1, le=100)] = 10


class ListMeta(Schema):
    page: int
    page_size: int
    total_pages: int
    # records that match the search and filter
    total: int
    # all records, whatever the search
    all_count: int
    active_count: int
    inactive_count: int
