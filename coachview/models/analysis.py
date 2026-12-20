"""Analysis files (`format: coachview-annotations`) without any Qt dependency:
where they live, reading and writing them, and the parts that do not need
graphics items (events, dashboard). Drawings are converted to Qt items in
`core.project_io`; the web server keeps them as plain JSON.
"""

import json
import os
from pathlib import Path

from .dashboard import Dashboard, DashboardError
from .event import Event

FORMAT = "coachview-annotations"
VERSION = 2
REFERENCE_HEIGHT = 720
SIDECAR_SUFFIX = ".coachview.json"


class FormatError(ValueError):
    pass


def sidecar_path(video_path) -> Path:
    """Default annotations file stored next to the video."""
    video_path = Path(video_path)
    return video_path.with_name(video_path.name + SIDECAR_SUFFIX)


def save(path, document: dict):
    """Write atomically, so a crash or a full disk never leaves half a file."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def check(document) -> dict:
    """Raise FormatError unless `document` is an analysis this version can read."""
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise FormatError("no es un archivo de anotaciones de CoachView")
    if document.get("version", 0) > VERSION:
        raise FormatError(f"versión {document.get('version')} no soportada (máximo {VERSION})")
    return document


def load(path) -> dict:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FormatError(f"JSON no válido: {exc}") from exc
    return check(document)


def events_from_document(document: dict):
    """Return (events, skipped count)."""
    events, skipped = [], 0
    for data in document.get("events") or []:
        try:
            events.append(Event.from_dict(data))
        except (KeyError, TypeError, ValueError):
            skipped += 1
    return events, skipped


def dashboard_from_document(document: dict):
    data = document.get("dashboard")
    if not data:
        return None
    try:
        return Dashboard.from_dict(data)
    except (DashboardError, KeyError, TypeError, ValueError):
        return None
