"""Graphics items for annotations drawn on top of the video.

All geometry is in scene coordinates (video pixels). `unit` scales line widths
and font sizes so a given style looks the same regardless of video resolution.
"""

import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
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


@dataclass(frozen=True)
class Style:
    color: QColor = field(default_factory=lambda: QColor("#ff3b30"))
    width: float = 4.0
    dashed: bool = False
    filled: bool = False
    font_size: int = 28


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


# --- items ------------------------------------------------------------------

class Annotation:
    """Mixin shared by every annotation item."""

    frame = None  # frame index the item belongs to, set when registered

    def init_annotation(self, style: Style, unit: float):
        self._style = style
        self.unit = unit
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable)
        self.setZValue(OVERLAY_Z)

    def style(self) -> Style:
        return self._style

    def set_style(self, style: Style):
        self.prepareGeometryChange()
        self._style = style
        self._style_changed()
        self.update()

    def _style_changed(self):
        pass


class ShapeAnnotation(Annotation, QGraphicsItem):
    """Any stroked path: free-hand, lines, curves, arrows, rectangles, ellipses, polygons."""

    def __init__(self, path: QPainterPath, style: Style, unit: float, closed=False, arrow=False):
        QGraphicsItem.__init__(self)
        self._path = QPainterPath(path)
        self.closed = closed
        self.arrow = arrow
        self._cache = None
        self.init_annotation(style, unit)

    def path(self) -> QPainterPath:
        return QPainterPath(self._path)

    def set_path(self, path: QPainterPath, closed=None):
        self.prepareGeometryChange()
        self._path = QPainterPath(path)
        if closed is not None:
            self.closed = closed
        self._cache = None
        self.update()

    def _style_changed(self):
        self._cache = None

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
        body, head = self._parts()
        painter.setPen(self.pen())
        if self.closed and self._style.filled:
            fill = QColor(self._style.color)
            fill.setAlpha(FILL_ALPHA)
            painter.setBrush(fill)
        else:
            painter.setBrush(Qt.NoBrush)
        painter.drawPath(body)
        if head is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._style.color)
            painter.drawPolygon(head)


class SpotlightItem(ShapeAnnotation):
    """Marks the lit area; the darkening itself is painted by DimLayer."""

    def __init__(self, path: QPainterPath, style: Style, unit: float, closed=True):
        super().__init__(path, style, unit, closed=closed)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)

    def shape(self) -> QPainterPath:
        shape = QPainterPath(self._path)
        shape.closeSubpath()
        return shape

    def boundingRect(self) -> QRectF:
        return self._path.boundingRect().adjusted(-4 * self.unit, -4 * self.unit, 4 * self.unit, 4 * self.unit)

    def scene_hole(self) -> QPainterPath:
        hole = QPainterPath(self._path)
        hole.closeSubpath()
        return self.sceneTransform().map(hole)

    def paint(self, painter, option, widget=None):
        painter.setPen(QPen(QColor(255, 255, 255, 200), 2 * self.unit))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.shape())

    def set_path(self, path, closed=None):
        super().set_path(path, closed)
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
