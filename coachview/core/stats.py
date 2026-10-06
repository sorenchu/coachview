"""Aggregations over tagged events (shared by the matrix, charts and reports)."""

from collections import Counter

NO_VALUE = "Sin valor"


def categories(events, dashboard=None) -> list[str]:
    """Dashboard button order first, then any other category found in the events."""
    order = [e.label for e in dashboard.event_buttons()] if dashboard else []
    present = {e.category for e in events}
    result = [c for c in order if c in present]
    result += sorted(present - set(result))
    return result


def category_colors(events) -> dict[str, str]:
    colors = {}
    for e in events:
        colors.setdefault(e.category, e.color)
    return colors


def category_counts(events, dashboard=None) -> list[tuple[str, int]]:
    counts = Counter(e.category for e in events)
    return [(c, counts[c]) for c in categories(events, dashboard)]


def descriptor_names(events, dashboard=None) -> list[str]:
    order = [d.label for d in dashboard.descriptors()] if dashboard else []
    present = {k for e in events for k in e.qualifiers}
    return order + sorted(present - set(order))


def descriptor_values(events, name, dashboard=None) -> list[str]:
    order = []
    if dashboard:
        for d in dashboard.descriptors():
            if d.label == name:
                order = [o.label for o in d.options]
    present = {e.qualifiers[name] for e in events if name in e.qualifiers}
    return order + sorted(present - set(order))


def qualifier_distribution(events, name, dashboard=None, include_missing=False) -> list[tuple[str, int]]:
    counts = Counter(e.qualifiers.get(name, NO_VALUE) for e in events)
    result = [(v, counts[v]) for v in descriptor_values(events, name, dashboard) if counts[v]]
    if include_missing and counts[NO_VALUE]:
        result.append((NO_VALUE, counts[NO_VALUE]))
    return result


def matrix_columns(events, dashboard=None, descriptor=None) -> list[tuple[str, str | None]]:
    """(descriptor name, value) pairs; value None means "event without that descriptor"."""
    names = [descriptor] if descriptor else descriptor_names(events, dashboard)
    columns = []
    for name in names:
        columns += [(name, v) for v in descriptor_values(events, name, dashboard)]
        if descriptor:
            columns.append((name, None))
    return columns


def matches(event, column) -> bool:
    name, value = column
    return event.qualifiers.get(name) == value if value is not None else name not in event.qualifiers


def cross_table(events, rows, columns) -> dict:
    """{(category, column): [events]} for every row/column intersection."""
    table = {}
    for category in rows:
        in_row = [e for e in events if e.category == category]
        for column in columns:
            table[(category, column)] = [e for e in in_row if matches(e, column)]
    return table


def locations(events, category=None) -> list[tuple[float, float]]:
    return [e.location for e in events if e.location and (category is None or e.category == category)]
