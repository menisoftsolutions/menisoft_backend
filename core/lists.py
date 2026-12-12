from django.core.paginator import Paginator
from django.db.models import Q

from core.responses import success


def list_response(message, queryset, params, search_fields, **filters):
    """Search, filter and paginate a queryset whose model has `is_active`."""
    all_count = queryset.count()
    active_count = queryset.filter(is_active=True).count()

    if params.search:
        match = Q()
        for field in search_fields:
            match |= Q(**{f'{field}__icontains': params.search})
        # a search across a relation can match a record more than once
        queryset = queryset.filter(match).distinct()
    if params.active is not None:
        queryset = queryset.filter(is_active=params.active)

    queryset = queryset.filter(**filters)

    if params.page is None:
        rows = list(queryset)
        page, page_size, total_pages, total = 1, max(len(rows), 1), 1, len(rows)
    else:
        paginator = Paginator(queryset, params.page_size)
        # a page past the end gives the last one
        current = paginator.get_page(params.page)
        rows = list(current)
        page, page_size = current.number, params.page_size
        total_pages, total = paginator.num_pages, paginator.count

    return {
        **success(message, rows),
        'meta': {
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
            'total': total,
            'all_count': all_count,
            'active_count': active_count,
            'inactive_count': all_count - active_count,
        },
    }
