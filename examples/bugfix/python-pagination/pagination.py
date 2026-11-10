"""Pagination d'une liste d'éléments (pages numérotées à partir de 1)."""
import math


def page_count(total: int, per_page: int) -> int:
    if per_page < 1:
        raise ValueError("per_page doit être >= 1")
    return max(1, math.ceil(total / per_page))


def paginate(items: list, page: int, per_page: int) -> list:
    """Renvoie les éléments de la page `page` (1 = première page)."""
    if page < 1 or page > page_count(len(items), per_page):
        raise ValueError(f"page hors limites : {page}")
    start = page * per_page
    return items[start:start + per_page]
