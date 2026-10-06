"""JSON analysis files: annotations keyed by video timestamp, tagged events,
the dashboard used to tag them and a few analysis settings.

The format is described formally in `schema/annotations.schema.json`. All
drawing coordinates are in video pixels (origin at the top-left of the frame).
Version 1 files (annotations only) are still readable.
"""

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor

from .annotations import (
    ALL_KINDS,
    MeasurementAnnotation,
    ShapeAnnotation,
    Style,
    TextAnnotation,
    apply_state,
    create_shape,
)
from ..models.dashboard import Dashboard, DashboardError
from ..models.event import Event

FORMAT = "coachview-annotations"
VERSION = 2
REFERENCE_HEIGHT = 720
SIDECAR_SUFFIX = ".coachview.json"


def sidecar_path(video_path) -> Path:
    """Default annotations file stored next to the video."""
    video_path = Path(video_path)
    return video_path.with_name(video_path.name + SIDECAR_SUFFIX)


def _xy(p: QPointF):
    return [round(p.x(), 2), round(p.y(), 2)]


def _point(value) -> QPointF:
    x, y = value
    return QPointF(float(x), float(y))


# --- export -----------------------------------------------------------------

def style_to_dict(style: Style) -> dict:
    return {
        "color": style.color.name(),
        "width": style.width,
        "dashed": style.dashed,
        "filled": style.filled,
        "font_size": style.font_size,
    }


def annotation_to_dict(item, frame_ms: float) -> dict:
    data = {
        "id": item.uid,
        "timestamp_ms": round(item.frame * frame_ms),
        "frame": item.frame,
        "type": item.kind,
        "points": [],
        "transform": {
            "position": _xy(item.pos()),
            "origin": _xy(item.transformOriginPoint()),
            "rotation": round(item.rotation(), 3),
            "scale": round(item.scale(), 5),
        },
        "scene_points": [],
        "style": style_to_dict(item.style()),
        "attributes": {},
    }
    if isinstance(item, ShapeAnnotation):
        data["points"] = [_xy(p) for p in item.points()]
        data["scene_points"] = [_xy(p) for p in item.scene_points()]
        data["attributes"]["closed"] = item.closed
    if isinstance(item, MeasurementAnnotation):
        measurement = item.measurement()
        if measurement:
            value, unit = measurement
            data["attributes"]["value"] = round(value, 4)
            data["attributes"]["unit"] = unit
    if isinstance(item, TextAnnotation):
        data["scene_points"] = [_xy(item.pos())]
        data["attributes"]["text"] = item.toPlainText()
    return data


def export_document(view, video_path, fps: float, duration_ms: int, events=None, dashboard=None) -> dict:
    """`events`: an EventManager (or None); `dashboard`: the Dashboard in use."""
    frame_ms = 1000.0 / fps
    size = view.video_size
    return {
        "format": FORMAT,
        "version": VERSION,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "video": {
            "file": Path(video_path).name if video_path else None,
            "width": round(size.width()),
            "height": round(size.height()),
            "fps": round(fps, 4),
            "duration_ms": duration_ms,
        },
        "calibration": (
            {"meters_per_pixel": view.calibration.meters_per_pixel}
            if view.calibration.is_set() else None
        ),
        "annotations": [annotation_to_dict(item, frame_ms) for item in view.all_annotations()],
        "events": [e.to_dict() for e in events.events()] if events is not None else [],
        "dashboard": dashboard.to_dict() if dashboard is not None else None,
        "settings": {
            "point_before_ms": events.point_before_ms,
            "point_after_ms": events.point_after_ms,
        } if events is not None else {},
    }


def save(path, document: dict):
    Path(path).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")


# --- import -----------------------------------------------------------------

class FormatError(ValueError):
    pass


def style_from_dict(data: dict) -> Style:
    default = Style()
    color = QColor(data.get("color", default.color.name()))
    return Style(
        color=color if color.isValid() else default.color,
        width=float(data.get("width", default.width)),
        dashed=bool(data.get("dashed", default.dashed)),
        filled=bool(data.get("filled", default.filled)),
        font_size=int(data.get("font_size", default.font_size)),
    )


def annotation_from_dict(data: dict, frame_ms: float, unit: float, view):
    """Return (item, frame) for one serialized annotation."""
    kind = data["type"]
    if kind not in ALL_KINDS:
        raise FormatError(f"tipo desconocido «{kind}»")
    style = style_from_dict(data.get("style", {}))
    attributes = data.get("attributes", {})
    if kind == "text":
        item = TextAnnotation(attributes.get("text", ""), style, unit, view.on_text_edit_finished)
    else:
        points = [_point(p) for p in data.get("points", [])]
        if not points:
            raise FormatError(f"«{kind}» sin puntos")
        item = create_shape(kind, points, style, unit, view.calibration, attributes.get("closed"))

    t = data.get("transform", {})
    apply_state(item, (
        _point(t.get("position", [0, 0])),
        _point(t.get("origin", [0, 0])),
        float(t.get("rotation", 0)),
        float(t.get("scale", 1)),
    ))
    if data.get("id"):
        item.uid = str(data["id"])

    # The timestamp is authoritative; `frame` is only a fallback.
    if "timestamp_ms" in data:
        frame = round(float(data["timestamp_ms"]) / frame_ms)
    else:
        frame = int(data["frame"])
    return item, frame


def load(path) -> dict:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FormatError(f"JSON no válido: {exc}") from exc
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise FormatError("no es un archivo de anotaciones de CoachView")
    if document.get("version", 0) > VERSION:
        raise FormatError(f"versión {document.get('version')} no soportada (máximo {VERSION})")
    return document


def import_document(view, document: dict, fps: float):
    """Replace the view's annotations with the document's.

    Returns the number of annotations that could not be read.
    """
    frame_ms = 1000.0 / fps
    height = (document.get("video") or {}).get("height") or view.video_size.height()
    unit = height / REFERENCE_HEIGHT if height else view.unit

    loaded, skipped = [], 0
    for data in document.get("annotations", []):
        try:
            loaded.append(annotation_from_dict(data, frame_ms, unit, view))
        except (FormatError, KeyError, TypeError, ValueError):
            skipped += 1

    calibration = (document.get("calibration") or {}).get("meters_per_pixel")
    if calibration is not None and not (isinstance(calibration, (int, float)) and math.isfinite(calibration)
                                        and calibration > 0):
        calibration = None
    view.replace_annotations(loaded, calibration)
    return skipped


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
