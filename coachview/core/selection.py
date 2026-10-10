"""Selection outline with handles.

For a single selected drawing:
  * shapes defined by points (lines, arrows, polygons, areas, angles, distances,
    rectangles, ellipses) get one square handle per vertex to reshape them;
    straight lines/arrows also get a round "bend" handle in the middle that turns
    them into curves (and curves can be re-bent or straightened with it);
  * other drawings (free-hand, text, tracks) get four corner handles to scale them;
  * everything gets a rotate handle above the top edge.
"""

import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem

from .annotations import (
    BOX_KINDS,
    CURVE_KINDS,
    Annotation,
    ShapeAnnotation,
    TrackMixin,
    capture_state,
    set_origin_keep_place,
)
from .commands import GeometryCommand, TransformCommand

HANDLE_Z = 1000
HANDLE_SIZE = 10  # screen pixels
ROTATE_OFFSET = 28  # screen pixels above the top edge
ACCENT = QColor("#0a84ff")
BEND_COLOR = QColor("#ff9500")
STRAIGHTEN_PX = 6  # bending closer than this to the chord straightens the line again

STRAIGHT_TO_CURVE = {"line": "curve", "arrow": "curve_arrow"}
CURVE_TO_STRAIGHT = {v: k for k, v in STRAIGHT_TO_CURVE.items()}
VERTEX_KINDS = {"line", "arrow", "curve", "curve_arrow", "polygon", "spotlight_polygon", "area",
                "distance", "angle"} | BOX_KINDS


def editable_vertices(item) -> bool:
    return isinstance(item, ShapeAnnotation) and not isinstance(item, TrackMixin) and item.kind in VERTEX_KINDS


class Handle(QGraphicsPathItem):
    def __init__(self, owner, kind, cursor, round_=False, color=ACCENT):
        super().__init__()
        self.owner = owner
        self.kind = kind
        self.index = 0
        path = QPainterPath()
        r = QRectF(-HANDLE_SIZE / 2, -HANDLE_SIZE / 2, HANDLE_SIZE, HANDLE_SIZE)
        path.addEllipse(r) if round_ else path.addRect(r)
        self.setPath(path)
        self.setBrush(QBrush(Qt.white))
        pen = QPen(color, 2 if kind == "bend" else 1.5)
        pen.setCosmetic(True)
        self.setPen(pen)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue(HANDLE_Z)
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        self.owner.begin(self, event.scenePos())
        event.accept()

    def mouseMoveEvent(self, event):
        self.owner.drag(event.scenePos(), event.modifiers())

    def mouseReleaseEvent(self, event):
        self.owner.end()


class SelectionFrame(QGraphicsItem):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setZValue(HANDLE_Z - 1)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self._polys = []
        self._rotate_line = QLineF()
        self._bounds = QRectF()
        self.target = None
        self._drag = None

        corner_cursors = [Qt.SizeFDiagCursor, Qt.SizeBDiagCursor, Qt.SizeFDiagCursor, Qt.SizeBDiagCursor]
        self.corners = [Handle(self, "scale", c) for c in corner_cursors]
        self.rotator = Handle(self, "rotate", Qt.PointingHandCursor, round_=True)
        self.bender = Handle(self, "bend", Qt.SizeAllCursor, round_=True, color=BEND_COLOR)
        self.bender.setToolTip("Arrastra para curvar (vuelve a recta si lo llevas al centro)")
        self.vertices = []
        for h in self.corners + [self.rotator, self.bender]:
            h.setParentItem(self)
            h.hide()

    def _vertex_handle(self, index):
        while len(self.vertices) <= index:
            h = Handle(self, "vertex", Qt.CrossCursor)
            h.setToolTip("Arrastra para mover este punto")
            h.setParentItem(self)
            h.hide()
            self.vertices.append(h)
        handle = self.vertices[index]
        handle.index = index
        return handle

    # --- geometry -----------------------------------------------------------

    @staticmethod
    def vertex_points(item) -> list[QPointF]:
        """Local positions of the draggable points of `item`."""
        pts = item.points()
        if item.kind in BOX_KINDS:
            r = QRectF(pts[0], pts[1]).normalized()
            return [r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft()]
        if item.kind in CURVE_KINDS and len(pts) == 3:
            return [pts[0], pts[2]]
        return pts

    @staticmethod
    def bend_point(item):
        """Local position of the bend handle, or None if the item can't be bent."""
        pts = item.points()
        if item.kind in STRAIGHT_TO_CURVE and len(pts) == 2:
            return (pts[0] + pts[1]) / 2
        if item.kind in CURVE_KINDS and len(pts) == 3:
            return (pts[0] + pts[1] * 2 + pts[2]) / 4  # quadratic Bézier at t = 0.5
        return None

    def sync(self):
        scene = self.scene()
        if scene is None:
            return
        items = [i for i in scene.selectedItems() if isinstance(i, Annotation) and i.isVisible()]
        polys = [i.mapToScene(i.boundingRect()) for i in items]
        target = items[0] if len(items) == 1 else None

        rotate_line = QLineF()
        if target is not None:
            p = polys[0]  # top-left, top-right, bottom-right, bottom-left
            top_mid = (p[0] + p[1]) / 2
            up = p[0] - p[3]
            length = math.hypot(up.x(), up.y()) or 1.0
            rotate_line = QLineF(top_mid, top_mid + up * (ROTATE_OFFSET / self.view.zoom() / length))

        if polys != self._polys or rotate_line != self._rotate_line:
            self.prepareGeometryChange()
            self._polys = polys
            self._rotate_line = rotate_line
            bounds = QRectF()
            for poly in polys:
                bounds = bounds.united(poly.boundingRect())
            if target is not None:
                bounds = bounds.united(QRectF(rotate_line.p1(), rotate_line.p2()).normalized())
            self._bounds = bounds.adjusted(-2, -2, 2, 2)

        if self._drag is None:
            self.target = target
        shown = target if target is not None else (self._drag["item"] if self._drag else None)
        vertex_mode = shown is not None and editable_vertices(shown)
        for h in self.corners:
            h.setVisible(shown is not None and not vertex_mode)
        self.rotator.setVisible(shown is not None)
        if target is not None:
            if not vertex_mode:
                for handle, point in zip(self.corners, polys[0]):
                    handle.setPos(point)
            self.rotator.setPos(rotate_line.p2())
        used = 0
        if vertex_mode:
            for i, point in enumerate(self.vertex_points(shown)):
                handle = self._vertex_handle(i)
                handle.setPos(shown.mapToScene(point))
                handle.show()
                used = i + 1
        for handle in self.vertices[used:]:
            handle.hide()
        bend = self.bend_point(shown) if vertex_mode else None
        self.bender.setVisible(bend is not None)
        if bend is not None:
            self.bender.setPos(shown.mapToScene(bend))

    def boundingRect(self) -> QRectF:
        return self._bounds

    def paint(self, painter, option, widget=None):
        pen = QPen(ACCENT, 1, Qt.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        for poly in self._polys:
            painter.drawPolygon(poly)
        if not self._rotate_line.isNull():
            painter.drawLine(self._rotate_line)

    # --- dragging -----------------------------------------------------------

    def begin(self, handle, scene_pos: QPointF):
        item = self.target
        if item is None:
            return
        if handle.kind in ("vertex", "bend"):
            self._drag = {"kind": handle.kind, "index": handle.index, "item": item, "old": item.geometry()}
            return
        old_state = capture_state(item)
        set_origin_keep_place(item, item.boundingRect().center())
        center = item.mapToScene(item.transformOriginPoint())
        self._drag = {
            "kind": handle.kind,
            "item": item,
            "old": old_state,
            "center": center,
            "start_vec": scene_pos - center,
            "scale": item.scale(),
            "rotation": item.rotation(),
        }

    def drag(self, scene_pos: QPointF, modifiers):
        d = self._drag
        if d is None:
            return
        item = d["item"]
        if d["kind"] == "vertex":
            self._move_vertex(item, d["index"], item.mapFromScene(scene_pos))
            return
        if d["kind"] == "bend":
            self._bend(item, item.mapFromScene(scene_pos))
            return
        vec = scene_pos - d["center"]
        start = d["start_vec"]
        if d["kind"] == "scale":
            start_len = math.hypot(start.x(), start.y())
            if start_len > 0:
                factor = math.hypot(vec.x(), vec.y()) / start_len
                item.setScale(min(50.0, max(0.05, d["scale"] * factor)))
        else:
            delta = math.degrees(math.atan2(vec.y(), vec.x()) - math.atan2(start.y(), start.x()))
            angle = d["rotation"] + delta
            if modifiers & Qt.ShiftModifier:
                angle = round(angle / 15) * 15
            item.setRotation(angle % 360)

    def _move_vertex(self, item, index, local: QPointF):
        pts = item.points()
        if item.kind in BOX_KINDS:
            corners = self.vertex_points(item)
            opposite = corners[(index + 2) % 4]
            item.set_points([opposite, local])
        elif item.kind in CURVE_KINDS and len(pts) == 3:
            pts[0 if index == 0 else 2] = local
            item.set_points(pts)
        else:
            pts[index] = local
            item.set_points(pts)

    def _bend(self, item, through: QPointF):
        pts = item.points()
        p0, p2 = (pts[0], pts[-1])
        chord_mid = (p0 + p2) / 2
        offset = through - chord_mid
        straight_kind = CURVE_TO_STRAIGHT.get(item.kind, item.kind)
        if math.hypot(offset.x(), offset.y()) * item.scale() * self.view.zoom() < STRAIGHTEN_PX:
            item.set_geometry((straight_kind, [p0, p2], False))
            return
        control = through * 2 - chord_mid  # the curve passes through `through` at t = 0.5
        item.set_geometry((STRAIGHT_TO_CURVE.get(straight_kind, item.kind), [p0, control, p2], False))

    def end(self):
        d, self._drag = self._drag, None
        if d is None:
            return
        item = d["item"]
        if d["kind"] in ("vertex", "bend"):
            new = item.geometry()
            if new != d["old"]:
                text = "Curvar" if d["kind"] == "bend" else "Mover punto"
                self.view.undo_stack.push(GeometryCommand(item, d["old"], new, text))
        else:
            new_state = capture_state(item)
            if new_state[2:] != d["old"][2:]:
                text = "Escalar" if d["kind"] == "scale" else "Rotar"
                self.view.undo_stack.push(TransformCommand(item, d["old"], new_state, text))
        self.sync()
