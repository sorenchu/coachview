"""Interactive drawing tools.

A tool receives mouse/key input in scene coordinates from VideoOverlayView,
builds a preview item directly in the scene, and hands it to
`view.commit_new(item)` when done, which registers it through the undo stack.
"""

import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor

from .annotations import Style, TextAnnotation, create_shape, create_track

MIN_SIZE = 3  # in units; smaller drags are treated as accidental clicks
CLOSE_DISTANCE = 12  # screen pixels to the first vertex that closes a polygon
CALIBRATION_STYLE = Style(color=QColor("#ffcc00"), width=3, dashed=True)

TOOL_NAMES = {
    "select": "Seleccionar", "pen": "Lápiz", "line": "Línea", "arrow": "Flecha", "curve": "Curva",
    "curve_arrow": "Flecha curva", "rect": "Rectángulo", "ellipse": "Elipse", "polygon": "Polígono",
    "spotlight": "Foco", "spotlight_polygon": "Foco libre", "text": "Texto", "calibrate": "Calibrar",
    "distance": "Distancia", "angle": "Ángulo", "area": "Área", "track": "Seguir jugador",
    "track_spotlight": "Foco que sigue",
}

TOOL_LABELS = {
    "freehand": "Lápiz", "line": "Línea", "arrow": "Flecha", "curve": "Curva",
    "curve_arrow": "Flecha curva", "rect": "Rectángulo", "ellipse": "Elipse",
    "polygon": "Polígono", "spotlight": "Foco", "spotlight_polygon": "Foco poligonal",
    "distance": "Distancia", "angle": "Ángulo", "area": "Área",
}


def snap_angle(start: QPointF, end: QPointF, step_deg=15) -> QPointF:
    line = QLineF(start, end)
    line.setAngle(round(line.angle() / step_deg) * step_deg)
    return line.p2()


def square_corner(start: QPointF, end: QPointF) -> QPointF:
    side = max(abs(end.x() - start.x()), abs(end.y() - start.y()))
    return QPointF(start.x() + math.copysign(side, end.x() - start.x()),
                   start.y() + math.copysign(side, end.y() - start.y()))


class Tool:
    cursor = Qt.CrossCursor
    help = ""  # one-line instructions shown over the video

    def hint(self) -> str:
        """What to do next (may depend on how far the drawing has got)."""
        return self.help

    def busy(self) -> bool:
        """A drawing is in progress (so clicks belong to it)."""
        return self.item is not None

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

    def _new(self, kind, points, closed=None, style=None):
        v = self.view
        self.item = create_shape(kind, points, style or v.style, v.unit, v.calibration, closed)
        v.scene().addItem(self.item)

    def _commit(self):
        item, self.item = self.item, None
        self.view.commit_new(item, TOOL_LABELS.get(item.kind, item.kind))

    def _too_small(self, a: QPointF, b: QPointF) -> bool:
        limit = MIN_SIZE * self.view.unit
        return abs(b.x() - a.x()) < limit and abs(b.y() - a.y()) < limit


class SelectTool(Tool):
    """Selection is handled by QGraphicsView itself (rubber band + movable items)."""
    cursor = Qt.ArrowCursor
    help = ("Clic en un dibujo para seleccionarlo y arrástralo para moverlo · cuadrados: mover puntos · "
            "● naranja: curvar · ● azul: girar · Supr: borrar")


class PenTool(Tool):
    help = "Arrastra para dibujar a mano alzada"
    def press(self, pos, modifiers):
        self._new("freehand", [pos])
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        points = self.item.points()
        if QLineF(points[-1], pos).length() >= 1.5 * self.view.unit:
            self.item.set_points(points + [pos])
        return True

    def release(self, pos, modifiers):
        if self.item is None:
            return False
        points = self.item.points()
        if len(points) < 2:
            self.item.set_points(points + [pos + QPointF(0.01, 0)])  # a click leaves a dot
        self._commit()
        return True


class SegmentTool(Tool):
    """Drag a straight two-point shape: line, arrow, distance. Shift snaps to 15°."""

    def __init__(self, view, kind):
        super().__init__(view)
        self.kind = kind

    def hint(self):
        if self.kind == "distance":
            return "Arrastra de un punto a otro para medir la distancia · Mayús: ángulos de 15°"
        return ("Arrastra desde el inicio hasta el final · Mayús: ángulos de 15° · "
                "luego, con el ● naranja, puedes curvarla")

    def press(self, pos, modifiers):
        self._origin = pos
        self._new(self.kind, [pos, pos])
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        if modifiers & Qt.ShiftModifier:
            pos = snap_angle(self._origin, pos)
        self.item.set_points([self._origin, pos])
        return True

    def release(self, pos, modifiers):
        if self.item is None:
            return False
        a, b = self.item.points()
        if self._too_small(a, b):
            self.cancel()
        else:
            self._finish()
        return True

    def _finish(self):
        self._commit()


class CalibrateTool(SegmentTool):
    """Drag along a known distance, then type its real length."""

    def hint(self):
        return "Arrastra a lo largo de una distancia conocida (p. ej. de la línea de 22 a la de 10) y escribe los metros"

    def __init__(self, view):
        super().__init__(view, "line")

    def press(self, pos, modifiers):
        self._origin = pos
        self._new("line", [pos, pos], style=CALIBRATION_STYLE)
        return True

    def _finish(self):
        a, b = self.item.points()
        self.cancel()
        # Leave the mouse handler before opening a modal dialog.
        QTimer.singleShot(0, lambda: self.view.request_calibration(QLineF(a, b).length()))


class CurveTool(Tool):
    """Drag to set the end points, then move the mouse to bend and click to finish."""

    def hint(self):
        if self._bending:
            return "Mueve el ratón para curvar y haz clic para terminar"
        return "Arrastra desde el inicio hasta el final de la curva"

    def __init__(self, view, kind):
        super().__init__(view)
        self.kind = kind
        self._bending = False

    def press(self, pos, modifiers):
        if self._bending:
            self._bend(pos)
            self._bending = False
            self._commit()
            return True
        self._p0 = self._p2 = pos
        self._new(self.kind, [pos, pos])
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        if self._bending:
            self._bend(pos)
        else:
            self._p2 = snap_angle(self._p0, pos) if modifiers & Qt.ShiftModifier else pos
            self.item.set_points([self._p0, self._p2])
        return True

    def release(self, pos, modifiers):
        if self.item is None or self._bending:
            return False
        if self._too_small(self._p0, self._p2):
            self.cancel()
        else:
            self._bending = True
        return True

    def cancel(self):
        self._bending = False
        super().cancel()

    def _bend(self, through: QPointF):
        # Control point chosen so the curve passes through the mouse at t = 0.5.
        control = through * 2 - (self._p0 + self._p2) / 2
        self.item.set_points([self._p0, control, self._p2])


class BoxTool(Tool):
    """Rectangle / ellipse / circular spotlight by dragging; Shift keeps it square."""

    def __init__(self, view, kind):
        super().__init__(view)
        self.kind = kind

    def hint(self):
        if self.kind == "spotlight":
            return "Arrastra sobre la zona a iluminar; el resto se oscurece · Mayús: círculo"
        return "Arrastra para dibujar · Mayús: " + ("cuadrado" if self.kind == "rect" else "círculo")

    def press(self, pos, modifiers):
        self._origin = pos
        self._new(self.kind, [pos, pos])
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        if modifiers & Qt.ShiftModifier:
            pos = square_corner(self._origin, pos)
        self.item.set_points([self._origin, pos])
        return True

    def release(self, pos, modifiers):
        if self.item is None:
            return False
        a, b = self.item.points()
        if self._too_small(a, b):
            self.cancel()
        else:
            # Store the normalized rectangle so saved coordinates are top-left / bottom-right.
            rect = QRectF(a, b).normalized()
            self.item.set_points([rect.topLeft(), rect.bottomRight()])
            self._commit()
        return True


class TrackTool(BoxTool):
    """Drag a circle around a player; it is then followed automatically."""

    def hint(self):
        return ("Arrastra un círculo alrededor del jugador: lo seguirá al reproducir · "
                "clic derecho sobre él para terminar o corregir")

    def __init__(self, view, kind):
        super().__init__(view, "ellipse")
        self.track_kind = kind

    def release(self, pos, modifiers):
        if self.item is None:
            return False
        a, b = self.item.points()
        self.cancel()  # drop the preview ellipse
        if self._too_small(a, b):
            return True
        rect = QRectF(a, b).normalized()
        v = self.view
        track = create_track(self.track_kind, rect.width() / 2, rect.height() / 2, v.style, v.unit,
                             v.current_frame(), rect.center())
        v.scene().addItem(track)
        v.commit_new(track, "Seguir jugador")
        return True


class ClickPointsTool(Tool):
    """Shapes built by clicking vertices, with a live rubber-band point."""

    def __init__(self, view, kind):
        super().__init__(view)
        self.kind = kind
        self._points = []

    def press(self, pos, modifiers):
        if self.item is None:
            self._points = [pos]
            self._new(self.kind, [pos, pos], closed=False)
        else:
            self._points.append(pos)
            self._preview(pos)
            if self._complete():
                self.finish()
        return True

    def move(self, pos, modifiers):
        if self.item is None:
            return False
        self._preview(pos)
        return True

    def release(self, pos, modifiers):
        return self.item is not None

    def key_press(self, event):
        if self.item is None:
            return False
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish()
            return True
        if event.key() == Qt.Key_Backspace:
            if len(self._points) > 1:
                self._points.pop()
                self.item.set_points(self._points)
            else:
                self.cancel()
            return True
        return super().key_press(event)

    def cancel(self):
        self._points = []
        super().cancel()

    def _preview(self, hover):
        self.item.set_points(self._points + [hover])

    def _complete(self) -> bool:
        return False

    def finish(self):
        raise NotImplementedError


class AngleTool(ClickPointsTool):
    """Click one end, the vertex and the other end."""

    def hint(self):
        steps = ["Clic en el extremo de la primera línea", "Clic en el vértice del ángulo",
                 "Clic en el extremo de la segunda línea"]
        text = f"Paso {len(self._points) + 1} de 3: {steps[min(len(self._points), 2)]}"
        return text + (" · Esc: cancelar" if self._points else "")

    def __init__(self, view):
        super().__init__(view, "angle")

    def _preview(self, hover):
        pts = self._points + [hover]
        # Until the vertex is placed, show just the first ray.
        self.item.set_points(pts if len(pts) == 3 else pts[:2])

    def _complete(self):
        return len(self._points) == 3

    def finish(self):
        if len(self._points) != 3:
            self.cancel()
            return
        self.item.set_points(self._points)
        self._points = []
        self._commit()


class PolygonTool(ClickPointsTool):
    """Click to add vertices; double-click, Enter, right-click or clicking the first
    vertex closes it. Backspace removes the last vertex, Escape cancels."""

    def hint(self):
        n = len(self._points)
        if n == 0:
            what = {"area": "del área", "spotlight_polygon": "de la zona a iluminar"}.get(self.kind, "del polígono")
            return f"Clic para colocar el primer vértice {what}"
        if n < 3:
            return f"Vértice {n + 1}: haz clic donde va · Retroceso: quitar el último · Esc: cancelar"
        return "Clic: otro vértice · Doble clic, Intro o clic en el primero: cerrar · Retroceso: quitar el último"

    def press(self, pos, modifiers):
        if self.item is not None and len(self._points) >= 3 and self._near_first(pos):
            self.finish()
            return True
        return super().press(pos, modifiers)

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
        self._points = []
        self.item.set_points(pts, closed=True)
        self._commit()


class TextTool(Tool):
    cursor = Qt.IBeamCursor
    help = "Clic donde quieras escribir · doble clic sobre un texto para editarlo · Esc: terminar"

    def busy(self):
        return False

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
        "line": SegmentTool(view, "line"),
        "arrow": SegmentTool(view, "arrow"),
        "curve": CurveTool(view, "curve"),
        "curve_arrow": CurveTool(view, "curve_arrow"),
        "rect": BoxTool(view, "rect"),
        "ellipse": BoxTool(view, "ellipse"),
        "polygon": PolygonTool(view, "polygon"),
        "spotlight": BoxTool(view, "spotlight"),
        "spotlight_polygon": PolygonTool(view, "spotlight_polygon"),
        "text": TextTool(view),
        "calibrate": CalibrateTool(view),
        "distance": SegmentTool(view, "distance"),
        "angle": AngleTool(view),
        "area": PolygonTool(view, "area"),
        "track": TrackTool(view, "track"),
        "track_spotlight": TrackTool(view, "track_spotlight"),
    }
