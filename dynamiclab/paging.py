"""Split long lists into pages (50 rows by default)."""

from django.core.paginator import Paginator

PER_PAGE = 50


def paginate(request, queryset, per_page=PER_PAGE):
    """Return (page, query_prefix): the current page of rows, and the other
    URL parameters (filters, search) to keep when moving between pages."""
    page = Paginator(queryset, per_page).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    prefix = params.urlencode()
    return page, (prefix + "&") if prefix else ""
