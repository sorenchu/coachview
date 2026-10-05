"""Interactive drawing tools.

A tool receives mouse/key input in scene coordinates from VideoOverlayView,
builds a preview item directly in the scene, and hands it to
`view.commit_new(item)` when done, which registers it through the undo stack.
"""

import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QPainterPath, QPolygonF

from .annotations import ShapeAnnotation, SpotlightItem, TextAnnotation

MIN_SIZE = 3  # in units; smaller drags are treated as accidental clicks
CLOSE_DISTANCE = 12  # screen pixels to the first vertex that closes a polygon


def snap_angle(start: QPointF, end: QPointF, step_deg=15) -> QPointF:
    line = QLineF(start, end)
    line.setAngle(round(line.angle() / step_deg) * step_deg)
    return line.p2()


def drag_rect(start: QPointF, end: QPointF, square: bool) -> QRectF:
    if square:
        side = max(abs(end.x() - start.x()), abs(end.y() - start.y()))
        end = QPointF(start.x() + math.copysign(side, end.x() - start.x()),
                      start.y() + math.copysign(side, end.y() - start.y()))
    return QRectF(start, end).normalized()


class Tool:
    cursor = Qt.CrossCursor

    def __init__(self, view):
        self.view = view
        self.item = None

    # Return True from an event handler when the tool consumed it.
    def press(self, pos: QPointF, modifiers) -> bool:
        return False

    def move(self, pos: QPointF, modifiers) -> bool:
        return False

    def release(self, pos: QPointF, modifiers) -> bool:
        return False

    def double_click(self, pos: QPointF, modifiers) -> bool:
        return False

    def key_press(self, event) -> bool:
        if event.key() == Qt.Key_Escape and self.item is not None:
            self.cancel()
            return True
        return False

    def cancel(self):
        if self.item is not None and self.item.scene() is not None:
            self.item.scene().removeItem(self.item)
        self.item = None

    def _start(self, item):
        self.item = item
        self.view.scene().addItem(item)

    def _commit(self, text):
        item, self.item = self.item, None
        self.view.commit_new(item, text)

    def _too_small(self, rect: QRectF) -> bool:
        limit = MIN_SIZE * self.view.unit
        return rect.width() < limit and rect.height() < limit


class SelectTool(Tool):
    """Selection is handled by QGraphicsView itself (rubber band + movable items)."""
    cursor = Qt.ArrowCursor


class PenTool(Tool):
    def press(self, pos, modifiers):
        path = QPainterPath(pos)
        self._last = pos
        self._start(ShapeAnnotation(path, self.view.style, self.view.unit))
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        if QLineF(self._last, pos).length() >= 1.5 * self.view.unit:
            path = self.item.path()
            path.lineTo(pos)
            self.item.set_path(path)
            self._last = pos
        return True

    def release(self, pos, modifiers):
        if self.item is None:
            return False
        path = self.item.path()
        if path.elementCount() < 2:
            path.lineTo(pos + QPointF(0.01, 0))  # a click leaves a dot
            self.item.set_path(path)
        self._commit("Lápiz")
        return True


class LineTool(Tool):
    def __init__(self, view, arrow):
        super().__init__(view)
        self.arrow = arrow

    def press(self, pos, modifiers):
        self._origin = pos
        path = QPainterPath(pos)
        path.lineTo(pos)
        self._start(ShapeAnnotation(path, self.view.style, self.view.unit, arrow=self.arrow))
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        if modifiers & Qt.ShiftModifier:
            pos = snap_angle(self._origin, pos)
        path = QPainterPath(self._origin)
        path.lineTo(pos)
        self.item.set_path(path)
        return True

    def release(self, pos, modifiers):
        if self.item is None:
            return False
        if self._too_small(self.item.path().boundingRect()):
            self.cancel()
        else:
            self._commit("Flecha" if self.arrow else "Línea")
        return True


class CurveTool(Tool):
    """Drag to set the end points, then move the mouse to bend and click to finish."""

    def __init__(self, view, arrow):
        super().__init__(view)
        self.arrow = arrow
        self._bending = False

    def press(self, pos, modifiers):
        if self._bending:
            self._bend(pos)
            self._bending = False
            self._commit("Flecha curva" if self.arrow else "Curva")
            return True
        self._p0 = self._p2 = pos
        self._start(ShapeAnnotation(self._straight(), self.view.style, self.view.unit, arrow=self.arrow))
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        if self._bending:
            self._bend(pos)
        else:
            self._p2 = snap_angle(self._p0, pos) if modifiers & Qt.ShiftModifier else pos
            self.item.set_path(self._straight())
        return True

    def release(self, pos, modifiers):
        if self.item is None or self._bending:
            return False
        if self._too_small(QRectF(self._p0, self._p2).normalized()):
            self.cancel()
        else:
            self._bending = True
        return True

    def cancel(self):
        self._bending = False
        super().cancel()

    def _straight(self):
        path = QPainterPath(self._p0)
        path.lineTo(self._p2)
        return path

    def _bend(self, through: QPointF):
        # Control point chosen so the curve passes through the mouse at t = 0.5.
        control = through * 2 - (self._p0 + self._p2) / 2
        path = QPainterPath(self._p0)
        path.quadTo(control, self._p2)
        self.item.set_path(path)


class BoxTool(Tool):
    """Rectangle / ellipse (and circular spotlight) by dragging; Shift keeps it square."""

    def __init__(self, view, kind, spotlight=False):
        super().__init__(view)
        self.kind = kind
        self.spotlight = spotlight

    def _path(self, rect):
        path = QPainterPath()
        if self.kind == "ellipse":
            path.addEllipse(rect)
        else:
            path.addRect(rect)
        return path

    def press(self, pos, modifiers):
        self._origin = pos
        path = self._path(QRectF(pos, pos))
        if self.spotlight:
            item = SpotlightItem(path, self.view.style, self.view.unit)
        else:
            item = ShapeAnnotation(path, self.view.style, self.view.unit, closed=True)
        self._start(item)
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        self.item.set_path(self._path(drag_rect(self._origin, pos, modifiers & Qt.ShiftModifier)))
        return True

    def release(self, pos, modifiers):
        if self.item is None:
            return False
        if self._too_small(self.item.path().boundingRect()):
            self.cancel()
        elif self.spotlight:
            self._commit("Foco")
        else:
            self._commit("Elipse" if self.kind == "ellipse" else "Rectángulo")
        return True


class PolygonTool(Tool):
    """Click to add vertices; double-click, Enter, right-click or clicking the first
    vertex closes it. Backspace removes the last vertex, Escape cancels."""

    def __init__(self, view, spotlight=False):
        super().__init__(view)
        self.spotlight = spotlight
        self._points = []

    def _path(self, hover=None):
        pts = self._points + ([hover] if hover is not None else [])
        path = QPainterPath()
        path.addPolygon(QPolygonF(pts))
        return path

    def press(self, pos, modifiers):
        if self._points and self._near_first(pos) and len(self._points) >= 3:
            self.finish()
            return True
        if self.item is None:
            self._points = [pos]
            cls = SpotlightItem if self.spotlight else ShapeAnnotation
            self._start(cls(self._path(pos), self.view.style, self.view.unit, closed=False))
        else:
            self._points.append(pos)
            self.item.set_path(self._path(pos))
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        self.item.set_path(self._path(pos))
        return True

    def release(self, pos, modifiers):
        return self.item is not None

    def double_click(self, pos, modifiers):
        if self.item is None:
            return False
        self.finish()
        return True

    def right_click(self, pos):
        if self.item is None:
            return False
        self.finish()
        return True

    def key_press(self, event):
        if self.item is None:
            return False
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish()
            return True
        if event.key() == Qt.Key_Backspace:
            if len(self._points) > 1:
                self._points.pop()
                self.item.set_path(self._path())
            else:
                self.cancel()
            return True
        return super().key_press(event)

    def cancel(self):
        self._points = []
        super().cancel()

    def _near_first(self, pos):
        return QLineF(self._points[0], pos).length() * self.view.zoom() <= CLOSE_DISTANCE

    def finish(self):
        # Drop consecutive duplicates (e.g. the point added by a double-click's first press).
        pts = []
        for p in self._points:
            if not pts or QLineF(pts[-1], p).length() > 0.5:
                pts.append(p)
        if len(pts) < 3:
            self.cancel()
            return
        self._points = pts
        path = self._path()
        path.closeSubpath()
        self.item.set_path(path, closed=True)
        self._points = []
        self._commit("Foco poligonal" if self.spotlight else "Polígono")


class TextTool(Tool):
    cursor = Qt.IBeamCursor

    def press(self, pos, modifiers):
        hit = self.view.annotation_at(pos)
        if isinstance(hit, TextAnnotation):
            hit.start_editing()
            return True
        item = TextAnnotation("", self.view.style, self.view.unit, self.view.on_text_edit_finished)
        item.setPos(pos)
        self.view.scene().addItem(item)
        item.start_editing()
        return True

    def release(self, pos, modifiers):
        return True


def make_tools(view) -> dict:
    return {
        "select": SelectTool(view),
        "pen": PenTool(view),
        "line": LineTool(view, arrow=False),
        "arrow": LineTool(view, arrow=True),
        "curve": CurveTool(view, arrow=False),
        "curve_arrow": CurveTool(view, arrow=True),
        "rect": BoxTool(view, "rect"),
        "ellipse": BoxTool(view, "ellipse"),
        "polygon": PolygonTool(view),
        "spotlight": BoxTool(view, "ellipse", spotlight=True),
        "spotlight_polygon": PolygonTool(view, spotlight=True),
        "text": TextTool(view),
    }
