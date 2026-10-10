"""Graphics items for annotations drawn on top of the video.

All geometry is in scene coordinates (video pixels). `unit` scales line widths
and font sizes so a given style looks the same regardless of video resolution.

Shape annotations are defined by a `kind` and a list of control `points` (in
item coordinates); the painter path is derived from them. That pair, plus the
style and the item transform, is exactly what gets persisted.
"""

import bisect
import math
import uuid
from dataclasses import dataclass, field

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
    QTextCursor,
)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsTextItem, QStyle

OVERLAY_Z = 10
DIM_Z = OVERLAY_Z - 1
SPOTLIGHT_DIM = QColor(0, 0, 0, 170)
TEXT_BACKGROUND = QColor(0, 0, 0, 150)
FILL_ALPHA = 70
PICK_WIDTH = 12  # minimum clickable stroke width, in units
LABEL_SCALE = 0.6  # measurement labels relative to the text font size

ARROW_KINDS = {"arrow", "curve_arrow"}
CURVE_KINDS = {"curve", "curve_arrow"}
BOX_KINDS = {"rect", "ellipse", "spotlight"}
CLOSED_KINDS = {"rect", "ellipse", "polygon", "spotlight", "spotlight_polygon", "area"}
SPOTLIGHT_KINDS = {"spotlight", "spotlight_polygon"}


# How long a drawing stays on screen after the frame it was drawn on (Style.hold_ms).
HOLD_FRAME = 0       # only its own frame
HOLD_ALWAYS = -1     # until the user hides it ("Ocultar desde aquí" sets a concrete duration)
HOLD_EVENT = -2      # UI choice only: resolved to "until the end of the event" when applied


@dataclass(frozen=True)
class Style:
    color: QColor = field(default_factory=lambda: QColor("#ff3b30"))
    width: float = 4.0
    dashed: bool = False
    filled: bool = False
    font_size: int = 28
    hold_ms: int = 3000


def hold_frames(hold_ms: int, frame_ms: float) -> int | None:
    """Extra frames a drawing stays visible; None means until hidden."""
    if hold_ms == HOLD_ALWAYS:
        return None
    return max(0, round(hold_ms / frame_ms))


def visible_at(item, frame: int, frame_ms: float) -> bool:
    """Whether a (non-track) drawing registered at `item.frame` is shown at `frame`."""
    if item.frame is None or frame < item.frame:
        return False
    extra = hold_frames(item.style().hold_ms, frame_ms)
    return extra is None or frame <= item.frame + extra


class Calibration:
    """Real-world scale shared by every measurement item of a video."""

    def __init__(self, meters_per_pixel=None):
        self.meters_per_pixel = meters_per_pixel

    def is_set(self) -> bool:
        return bool(self.meters_per_pixel)

    def length(self, px: float):
        """(value, unit) for a length given in video pixels."""
        if self.is_set():
            return px * self.meters_per_pixel, "m"
        return px, "px"

    def area(self, px2: float):
        if self.is_set():
            return px2 * self.meters_per_pixel ** 2, "m²"
        return px2, "px²"

    def format_length(self, px: float) -> str:
        value, unit = self.length(px)
        return f"{value:.2f} {unit}" if unit == "m" else f"{value:.0f} {unit}"

    def format_area(self, px2: float) -> str:
        value, unit = self.area(px2)
        return f"{value:.1f} {unit}" if unit == "m²" else f"{value:.0f} {unit}"


# --- transform helpers ------------------------------------------------------

def capture_state(item):
    return (QPointF(item.pos()), QPointF(item.transformOriginPoint()), item.rotation(), item.scale())


def apply_state(item, state):
    pos, origin, rotation, scale = state
    item.setTransformOriginPoint(origin)
    item.setPos(pos)
    item.setRotation(rotation)
    item.setScale(scale)


def set_origin_keep_place(item, origin: QPointF):
    """Move the rotation/scale origin without moving the item on screen."""
    before = item.mapToScene(origin)
    item.setTransformOriginPoint(origin)
    item.setPos(item.pos() + before - item.mapToScene(origin))


def _length(p: QPointF) -> float:
    return math.hypot(p.x(), p.y())


def polygon_area(points) -> float:
    """Unsigned shoelace area."""
    total = 0.0
    for a, b in zip(points, points[1:] + points[:1]):
        total += a.x() * b.y() - b.x() * a.y()
    return abs(total) / 2


def build_path(kind: str, points, closed: bool) -> QPainterPath:
    path = QPainterPath()
    if not points:
        return path
    if kind in BOX_KINDS and len(points) >= 2:
        rect = QRectF(points[0], points[1]).normalized()
        if kind == "rect":
            path.addRect(rect)
        else:
            path.addEllipse(rect)
        return path
    path.moveTo(points[0])
    if kind in CURVE_KINDS and len(points) == 3:
        path.quadTo(points[1], points[2])
        return path
    for p in points[1:]:
        path.lineTo(p)
    if closed:
        path.closeSubpath()
    return path


# --- items ------------------------------------------------------------------

KIND_NAMES = {
    "freehand": "Trazo a mano", "line": "Línea", "arrow": "Flecha", "curve": "Curva",
    "curve_arrow": "Flecha curva", "rect": "Rectángulo", "ellipse": "Elipse", "polygon": "Polígono",
    "spotlight": "Foco", "spotlight_polygon": "Foco libre", "text": "Texto", "distance": "Distancia",
    "angle": "Ángulo", "area": "Área", "track": "Jugador seguido", "track_spotlight": "Foco que sigue",
}


class Annotation:
    """Mixin shared by every annotation item."""

    frame = None  # frame index the item belongs to, set when registered
    kind = "annotation"

    def init_annotation(self, style: Style, unit: float):
        self._style = style
        self.unit = unit
        self.uid = uuid.uuid4().hex
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable)
        self.setZValue(OVERLAY_Z)

    def style(self) -> Style:
        return self._style

    def kind_label(self) -> str:
        return KIND_NAMES.get(self.kind, self.kind)

    def set_style(self, style: Style):
        self.prepareGeometryChange()
        self._style = style
        self._style_changed()
        self.update()

    def _style_changed(self):
        pass


class ShapeAnnotation(Annotation, QGraphicsItem):
    """Any stroked shape: free-hand, lines, curves, arrows, rectangles, ellipses, polygons."""

    def __init__(self, kind: str, points, style: Style, unit: float, closed=None):
        QGraphicsItem.__init__(self)
        self.kind = kind
        self.arrow = kind in ARROW_KINDS
        self.closed = kind in CLOSED_KINDS if closed is None else closed
        self._points = [QPointF(p) for p in points]
        self._cache = None
        self.init_annotation(style, unit)
        self._path = self._build_path()

    # --- geometry -----------------------------------------------------------

    def points(self) -> list[QPointF]:
        return [QPointF(p) for p in self._points]

    def scene_points(self) -> list[QPointF]:
        return [self.mapToScene(p) for p in self._points]

    def set_points(self, points, closed=None):
        self.prepareGeometryChange()
        self._points = [QPointF(p) for p in points]
        if closed is not None:
            self.closed = closed
        self._geometry_changed()

    def path(self) -> QPainterPath:
        return QPainterPath(self._path)

    def geometry(self):
        """(kind, points, closed): everything that defines the shape, for undo."""
        return self.kind, self.points(), self.closed

    def set_geometry(self, geometry):
        kind, points, closed = geometry
        self.kind = kind
        self.arrow = kind in ARROW_KINDS
        self.set_points(points, closed)

    def _build_path(self) -> QPainterPath:
        return build_path(self.kind, self._points, self.closed)

    def _geometry_changed(self):
        self._path = self._build_path()
        self._cache = None
        self.update()

    def _style_changed(self):
        self._geometry_changed()

    # --- painting -----------------------------------------------------------

    def pen_width(self) -> float:
        return self._style.width * self.unit

    def pen(self) -> QPen:
        line = Qt.DashLine if self._style.dashed else Qt.SolidLine
        return QPen(self._style.color, self.pen_width(), line, Qt.RoundCap, Qt.RoundJoin)

    def _parts(self):
        """Return (body path, arrow head polygon or None), cached."""
        if self._cache is None:
            self._cache = self._compute_parts()
        return self._cache

    def _compute_parts(self):
        if not self.arrow:
            return self._path, None
        polys = self._path.toSubpathPolygons()
        pts = list(polys[-1]) if polys else []
        if len(pts) < 2:
            return self._path, None
        head_len = 3 * self.pen_width() + 6 * self.unit
        tip = pts[-1]

        # Walk back from the tip so the body stops at the head's base.
        remaining = head_len
        i = len(pts) - 1
        base = pts[0]
        while i > 0:
            a, b = pts[i - 1], pts[i]
            seg = _length(b - a)
            if seg >= remaining and seg > 0:
                base = b + (a - b) * (remaining / seg)
                break
            remaining -= seg
            i -= 1
        body = QPainterPath(pts[0])
        for p in pts[1:i]:
            body.lineTo(p)
        body.lineTo(base)

        direction = tip - base
        length = _length(direction)
        if length == 0:
            return body, None
        direction /= length
        normal = QPointF(-direction.y(), direction.x()) * (head_len * 0.55)
        head_base = tip - direction * head_len
        head = QPolygonF([tip, head_base + normal, head_base - normal])
        return body, head

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self.pen_width(), PICK_WIDTH * self.unit))
        stroker.setCapStyle(Qt.RoundCap)
        stroker.setJoinStyle(Qt.RoundJoin)
        shape = stroker.createStroke(self._path)
        shape.setFillRule(Qt.WindingFill)
        if self.closed:
            shape.addPath(self._path)
        _, head = self._parts()
        if head is not None:
            shape.addPolygon(head)
        return shape

    def boundingRect(self) -> QRectF:
        return self.shape().boundingRect().adjusted(-2, -2, 2, 2)

    def paint(self, painter, option, widget=None):
        self._paint_body(painter)

    def _fill_brush(self):
        if self.closed and self._style.filled:
            fill = QColor(self._style.color)
            fill.setAlpha(FILL_ALPHA)
            return QBrush(fill)
        return QBrush(Qt.NoBrush)

    def _paint_body(self, painter):
        body, head = self._parts()
        painter.setPen(self.pen())
        painter.setBrush(self._fill_brush())
        painter.drawPath(body)
        if head is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._style.color)
            painter.drawPolygon(head)


class SpotlightItem(ShapeAnnotation):
    """Marks the lit area; the darkening itself is painted by DimLayer."""

    def __init__(self, kind, points, style, unit, closed=None):
        super().__init__(kind, points, style, unit, closed)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)

    def shape(self) -> QPainterPath:
        shape = QPainterPath(self._path)
        shape.closeSubpath()
        return shape

    def boundingRect(self) -> QRectF:
        m = 4 * self.unit
        return self._path.boundingRect().adjusted(-m, -m, m, m)

    def scene_hole(self) -> QPainterPath:
        return self.sceneTransform().map(self.shape())

    def paint(self, painter, option, widget=None):
        painter.setPen(QPen(QColor(255, 255, 255, 200), 2 * self.unit))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.shape())

    def _geometry_changed(self):
        super()._geometry_changed()
        self._refresh_dim()

    def _refresh_dim(self, scene=None):
        scene = scene or self.scene()
        if scene is not None:
            scene.update()

    def itemChange(self, change, value):
        if change in (QGraphicsItem.ItemPositionHasChanged, QGraphicsItem.ItemRotationHasChanged,
                      QGraphicsItem.ItemScaleHasChanged, QGraphicsItem.ItemVisibleHasChanged,
                      QGraphicsItem.ItemTransformOriginPointHasChanged,
                      QGraphicsItem.ItemSceneHasChanged):
            self._refresh_dim()
        elif change == QGraphicsItem.ItemSceneChange:
            self._refresh_dim(self.scene())  # the scene we are leaving
        return super().itemChange(change, value)


# --- measurements -----------------------------------------------------------

class MeasurementAnnotation(ShapeAnnotation):
    """Shape with an always-upright label showing a value computed in scene space,
    so moving, rotating or scaling the item updates the measurement."""

    def __init__(self, kind, points, style, unit, calibration: Calibration, closed=None):
        self.calibration = calibration
        super().__init__(kind, points, style, unit, closed)

    def label_text(self):
        raise NotImplementedError

    def label_anchor(self) -> QPointF:
        raise NotImplementedError

    def measurement(self):
        """(value, unit) or None while the shape is incomplete."""
        raise NotImplementedError

    def refresh(self):
        """Call after the calibration changes."""
        self.prepareGeometryChange()
        self.update()

    def _label_font(self) -> QFont:
        font = QFont()
        font.setPixelSize(max(8, round(self._style.font_size * self.unit * LABEL_SCALE)))
        font.setBold(True)
        return font

    def _label_size(self, text):
        metrics = QFontMetricsF(self._label_font())
        pad = 4 * self.unit
        return metrics.horizontalAdvance(text) + 2 * pad, metrics.height() + pad

    def _label_bounds(self) -> QRectF:
        """Local-coordinate square that contains the label at any item rotation."""
        text = self.label_text()
        if not text:
            return QRectF()
        w, h = self._label_size(text)
        radius = math.hypot(w, h) / 2 / (self.scale() or 1.0)
        anchor = self.label_anchor()
        return QRectF(anchor.x() - radius, anchor.y() - radius, 2 * radius, 2 * radius)

    def shape(self) -> QPainterPath:
        shape = super().shape()
        label = self._label_bounds()
        if not label.isNull():
            shape.addRect(label)
        return shape

    def paint(self, painter, option, widget=None):
        self._paint_body(painter)
        text = self.label_text()
        if not text:
            return
        w, h = self._label_size(text)
        painter.save()
        # Undo the item's own rotation/scale so the label stays upright and constant-size.
        painter.translate(self.label_anchor())
        painter.rotate(-self.rotation())
        s = self.scale() or 1.0
        painter.scale(1 / s, 1 / s)
        rect = QRectF(-w / 2, -h / 2, w, h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(TEXT_BACKGROUND)
        painter.drawRoundedRect(rect, 4 * self.unit, 4 * self.unit)
        painter.setFont(self._label_font())
        painter.setPen(self._style.color)
        painter.drawText(rect, Qt.AlignCenter, text)
        painter.restore()


class DistanceItem(MeasurementAnnotation):
    """Measuring line with end ticks."""

    def __init__(self, points, style, unit, calibration, kind="distance", closed=None):
        super().__init__(kind, points, style, unit, calibration, closed=False)

    def _build_path(self):
        path = build_path("line", self._points, False)
        if len(self._points) == 2:
            a, b = self._points
            d = b - a
            length = _length(d)
            if length > 0:
                tick = (QPointF(-d.y(), d.x()) / length) * (1.5 * self.pen_width() + 6 * self.unit)
                for p in (a, b):
                    path.moveTo(p - tick)
                    path.lineTo(p + tick)
        return path

    def measurement(self):
        if len(self._points) != 2:
            return None
        a, b = self.scene_points()
        return self.calibration.length(QLineF(a, b).length())

    def label_text(self):
        if len(self._points) != 2:
            return ""
        a, b = self.scene_points()
        return self.calibration.format_length(QLineF(a, b).length())

    def label_anchor(self):
        a, b = self._points
        return (a + b) / 2


class AngleItem(MeasurementAnnotation):
    """Two rays from a vertex: points are [end A, vertex, end C]."""

    def __init__(self, points, style, unit, calibration, kind="angle", closed=None):
        super().__init__(kind, points, style, unit, calibration, closed=False)

    def _angles(self):
        """(start angle, span) in QLineF degrees (counter-clockwise), span in [0, 180]."""
        a, v, c = self._points
        start, end = QLineF(v, a).angle(), QLineF(v, c).angle()
        span = (end - start) % 360
        if span > 180:
            return end, 360 - span
        return start, span

    def _arc_radius(self):
        a, v, c = self._points
        shortest = min(QLineF(v, a).length(), QLineF(v, c).length())
        return max(1.0, min(40 * self.unit, 0.4 * shortest))

    def _arc_path(self):
        start, span = self._angles()
        r = self._arc_radius()
        v = self._points[1]
        path = QPainterPath(v)
        path.arcTo(QRectF(v.x() - r, v.y() - r, 2 * r, 2 * r), start, span)
        path.closeSubpath()
        return path

    def shape(self):
        shape = super().shape()
        if len(self._points) == 3:
            shape.addPath(self._arc_path())
        return shape

    def _paint_body(self, painter):
        super()._paint_body(painter)
        if len(self._points) != 3:
            return
        fill = QColor(self._style.color)
        fill.setAlpha(FILL_ALPHA)
        pen = QPen(self._style.color, max(1.0, self.pen_width() / 2))
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawPath(self._arc_path())

    def measurement(self):
        if len(self._points) != 3:
            return None
        return self._angles()[1], "°"  # rotation and uniform scale preserve angles

    def label_text(self):
        m = self.measurement()
        return f"{m[0]:.1f}°" if m else ""

    def label_anchor(self):
        start, span = self._angles()
        theta = math.radians(start + span / 2)
        r = self._arc_radius() + 14 * self.unit + 0.6 * self._style.font_size * self.unit
        v = self._points[1]
        return QPointF(v.x() + r * math.cos(theta), v.y() - r * math.sin(theta))


class AreaItem(MeasurementAnnotation):
    """Shaded polygon showing the covered surface."""

    def __init__(self, points, style, unit, calibration, kind="area", closed=None):
        super().__init__(kind, points, style, unit, calibration, closed=closed)

    def _paint_body(self, painter):
        painter.setPen(self.pen())
        fill = QColor(self._style.color)
        fill.setAlpha(FILL_ALPHA)
        painter.setBrush(fill)
        painter.drawPath(self._path)
        hatch = QColor(self._style.color)
        hatch.setAlpha(140)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(hatch, Qt.BDiagPattern))
        painter.drawPath(self._path)

    def measurement(self):
        if len(self._points) < 3:
            return None
        return self.calibration.area(polygon_area(self.scene_points()))

    def label_text(self):
        if len(self._points) < 3:
            return ""
        return self.calibration.format_area(polygon_area(self.scene_points()))

    def label_anchor(self):
        pts = self._points
        return sum(pts[1:], QPointF(pts[0])) / len(pts)


# --- layers ---------------------------------------------------------------

class DimLayer(QGraphicsItem):
    """Darkens the whole frame except the holes cut by visible spotlights."""

    def __init__(self):
        super().__init__()
        self.setZValue(DIM_Z)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self._rect = QRectF()

    def set_rect(self, rect: QRectF):
        self.prepareGeometryChange()
        self._rect = QRectF(rect)

    def boundingRect(self) -> QRectF:
        return self._rect

    def paint(self, painter, option, widget=None):
        holes = QPainterPath()
        holes.setFillRule(Qt.WindingFill)
        for item in self.scene().items():
            if isinstance(item, SpotlightItem) and item.isVisible():
                holes.addPath(item.scene_hole())
        if holes.isEmpty():
            return
        area = QPainterPath()
        area.addRect(self._rect)
        painter.fillPath(area.subtracted(holes.simplified()), SPOTLIGHT_DIM)


class TextAnnotation(Annotation, QGraphicsTextItem):
    """Editable label with a semi-transparent background."""

    kind = "text"

    def __init__(self, text: str, style: Style, unit: float, on_edit_finished=None):
        QGraphicsTextItem.__init__(self)
        self.init_annotation(style, unit)
        self.setFlag(QGraphicsItem.ItemIsFocusable)
        self.setPlainText(text)
        self.on_edit_finished = on_edit_finished
        self._edit_start = None
        self._style_changed()

    def _style_changed(self):
        font = QFont()
        font.setPixelSize(max(6, round(self._style.font_size * self.unit)))
        font.setBold(True)
        self.setFont(font)
        self.setDefaultTextColor(self._style.color)
        self.document().setDocumentMargin(6 * self.unit)

    def paint(self, painter, option, widget=None):
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(TEXT_BACKGROUND))
        radius = 6 * self.unit
        painter.drawRoundedRect(self.boundingRect(), radius, radius)
        # The selection frame is drawn by the view; skip Qt's dashed focus rectangle.
        option.state &= ~(QStyle.State_Selected | QStyle.State_HasFocus)
        super().paint(painter, option, widget)

    def is_editing(self) -> bool:
        return self._edit_start is not None

    def start_editing(self):
        if self.is_editing():
            return
        self._edit_start = self.toPlainText()
        self.setTextInteractionFlags(Qt.TextEditorInteraction)
        self.setFocus(Qt.MouseFocusReason)
        cursor = self.textCursor()
        cursor.select(QTextCursor.Document)
        self.setTextCursor(cursor)

    def finish_editing(self):
        if not self.is_editing():
            return
        old, self._edit_start = self._edit_start, None
        self.setTextInteractionFlags(Qt.NoTextInteraction)
        cursor = self.textCursor()
        cursor.clearSelection()
        self.setTextCursor(cursor)
        if self.hasFocus():
            self.clearFocus()
        if self.on_edit_finished:
            self.on_edit_finished(self, old, self.toPlainText())

    def mouseDoubleClickEvent(self, event):
        if not self.is_editing():
            self.start_editing()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.finish_editing()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.finish_editing()


# --- player tracking --------------------------------------------------------

TRACK_KINDS = {"track", "track_spotlight"}

# Tracking status of a TrackMixin item.
IDLE = "idle"           # open: positions known up to some frame, can be extended
TRACKING = "tracking"   # a background job is adding positions
LOST = "lost"           # the tracker lost the player; reposition it to continue
ENDED = "ended"         # finished by the user (or at the end of the video)


class TrackMixin:
    """A highlight that follows a player: one center position per video frame.

    The item's local geometry is centered on (0, 0) and its scene position is the
    player's position at the frame being shown (see `apply_frame`)."""

    def init_track(self, start_frame: int, center: QPointF):
        self.start_frame = start_frame
        self.end_frame = None
        self.positions = {start_frame: QPointF(center)}
        self.keyframes = {start_frame}
        self.status = IDLE
        self.job_id = 0
        self._keys = None
        self.setTransformOriginPoint(QPointF(0, 0))
        self.setPos(center)

    # state ---------------------------------------------------------------
    def state(self):
        return (self.start_frame, self.end_frame, dict(self.positions), set(self.keyframes), self.status)

    def set_state(self, state):
        self.start_frame, self.end_frame, positions, keyframes, self.status = state
        self.positions = dict(positions)
        self.keyframes = set(keyframes)
        self._keys = None

    def _sorted_keys(self):
        if self._keys is None:
            self._keys = sorted(self.positions)
        return self._keys

    def last_known_frame(self) -> int:
        return self._sorted_keys()[-1]

    def last_frame(self) -> int:
        """Last frame where the highlight is shown."""
        last = self.last_known_frame()
        return min(last, self.end_frame) if self.end_frame is not None else last

    def is_open(self) -> bool:
        return self.end_frame is None and self.status in (IDLE, TRACKING)

    def add_positions(self, positions: dict):
        for frame, (x, y) in positions.items():
            if frame >= self.start_frame and (self.end_frame is None or frame <= self.end_frame):
                self.positions[frame] = QPointF(x, y)
        self._keys = None

    def truncate_after(self, frame: int):
        self.positions = {f: p for f, p in self.positions.items() if f <= frame}
        self.keyframes = {f for f in self.keyframes if f <= frame}
        self._keys = None

    def set_keyframe(self, frame: int, center: QPointF):
        self.truncate_after(frame)
        self.positions[frame] = QPointF(center)
        self.keyframes.add(frame)
        self.start_frame = min(self.start_frame, frame)
        if self.end_frame is not None and self.end_frame < frame:
            self.end_frame = None
        self._keys = None

    # geometry --------------------------------------------------------------
    def position_at(self, frame: int):
        if frame < self.start_frame or frame > self.last_frame():
            return None
        point = self.positions.get(frame)
        if point is not None:
            return QPointF(point)
        keys = self._sorted_keys()
        i = bisect.bisect_left(keys, frame)
        a, b = keys[i - 1], keys[i]
        t = (frame - a) / (b - a)
        return self.positions[a] + (self.positions[b] - self.positions[a]) * t

    def apply_frame(self, frame: int) -> bool:
        """Move to the player's position at `frame`; returns whether it is shown."""
        point = self.position_at(frame)
        if point is None:
            self.setVisible(False)
            return False
        if self.pos() != point:
            self.setPos(point)
        self.setVisible(True)
        return True

    def tracking_box(self):
        """(width, height) in scene pixels of the area used to recognise the player."""
        rect = self._path.boundingRect()
        return rect.width() * self.scale(), rect.height() * self.scale()


def _ellipse_points(rx, ry):
    return [QPointF(-rx, -ry), QPointF(rx, ry)]


class TrackRing(TrackMixin, ShapeAnnotation):
    """Ring around a player that follows them."""

    def __init__(self, rx, ry, style, unit, start_frame, center):
        ShapeAnnotation.__init__(self, "track", _ellipse_points(rx, ry), style, unit, closed=True)
        self.init_track(start_frame, center)

    def _build_path(self):
        path = QPainterPath()
        if len(self._points) >= 2:
            path.addEllipse(QRectF(self._points[0], self._points[1]).normalized())
        return path

    def _paint_body(self, painter):
        # Dark halo under the colored ring keeps it readable on any background.
        halo = QPen(QColor(0, 0, 0, 120), self.pen_width() * 2.2)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(halo)
        painter.drawPath(self._path)
        super()._paint_body(painter)


class TrackSpotlight(TrackMixin, SpotlightItem):
    """Spotlight that follows a player (the rest of the frame is darkened)."""

    def __init__(self, rx, ry, style, unit, start_frame, center):
        SpotlightItem.__init__(self, "track_spotlight", _ellipse_points(rx, ry), style, unit)
        self.init_track(start_frame, center)

    def _build_path(self):
        path = QPainterPath()
        if len(self._points) >= 2:
            path.addEllipse(QRectF(self._points[0], self._points[1]).normalized())
        return path


def create_track(kind, rx, ry, style, unit, start_frame, center):
    cls = TrackSpotlight if kind == "track_spotlight" else TrackRing
    return cls(rx, ry, style, unit, start_frame, center)


# --- factory ----------------------------------------------------------------

SHAPE_KINDS = {"freehand", "line", "arrow", "curve", "curve_arrow", "rect", "ellipse", "polygon"}
MEASUREMENT_CLASSES = {"distance": DistanceItem, "angle": AngleItem, "area": AreaItem}
ALL_KINDS = SHAPE_KINDS | SPOTLIGHT_KINDS | set(MEASUREMENT_CLASSES) | TRACK_KINDS | {"text"}


def create_shape(kind, points, style, unit, calibration=None, closed=None):
    """Build the shape item for `kind` (everything except text)."""
    if kind in SPOTLIGHT_KINDS:
        return SpotlightItem(kind, points, style, unit, closed)
    if kind in MEASUREMENT_CLASSES:
        return MEASUREMENT_CLASSES[kind](points, style, unit, calibration, closed=closed)
    if kind in SHAPE_KINDS:
        return ShapeAnnotation(kind, points, style, unit, closed)
    raise ValueError(f"Tipo de anotación desconocido: {kind}")
