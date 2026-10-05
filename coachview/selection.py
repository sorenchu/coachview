"""Selection outline with scale and rotate handles."""

import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem

from .annotations import Annotation, capture_state, set_origin_keep_place
from .commands import TransformCommand

HANDLE_Z = 1000
HANDLE_SIZE = 10  # screen pixels
ROTATE_OFFSET = 28  # screen pixels above the top edge
ACCENT = QColor("#0a84ff")


class Handle(QGraphicsPathItem):
    def __init__(self, owner, kind, cursor):
        super().__init__()
        self.owner = owner
        self.kind = kind
        path = QPainterPath()
        r = QRectF(-HANDLE_SIZE / 2, -HANDLE_SIZE / 2, HANDLE_SIZE, HANDLE_SIZE)
        if kind == "rotate":
            path.addEllipse(r)
        else:
            path.addRect(r)
        self.setPath(path)
        self.setBrush(QBrush(Qt.white))
        pen = QPen(ACCENT, 1.5)
        pen.setCosmetic(True)
        self.setPen(pen)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue(HANDLE_Z)
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        self.owner.begin(self.kind, event.scenePos())
        event.accept()

    def mouseMoveEvent(self, event):
        self.owner.drag(event.scenePos(), event.modifiers())

    def mouseReleaseEvent(self, event):
        self.owner.end()


class SelectionFrame(QGraphicsItem):
    """Outlines selected annotations; with a single selection it adds four scale
    handles (corners) and a rotate handle above the top edge."""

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
        self.rotator = Handle(self, "rotate", Qt.PointingHandCursor)
        for h in self.handles():
            h.setParentItem(self)
            h.hide()

    def handles(self):
        return self.corners + [self.rotator]

    # --- geometry -----------------------------------------------------------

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
        show = target is not None or self._drag is not None
        for h in self.handles():
            h.setVisible(show)
        if target is not None:
            for handle, point in zip(self.corners, polys[0]):
                handle.setPos(point)
            self.rotator.setPos(rotate_line.p2())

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

    # --- scale / rotate drag ------------------------------------------------

    def begin(self, kind, scene_pos: QPointF):
        item = self.target
        if item is None:
            return
        old_state = capture_state(item)
        set_origin_keep_place(item, item.boundingRect().center())
        center = item.mapToScene(item.transformOriginPoint())
        self._drag = {
            "kind": kind,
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
        vec = scene_pos - d["center"]
        start = d["start_vec"]
        if d["kind"] == "scale":
            start_len = math.hypot(start.x(), start.y())
            if start_len > 0:
                factor = math.hypot(vec.x(), vec.y()) / start_len
                d["item"].setScale(min(50.0, max(0.05, d["scale"] * factor)))
        else:
            delta = math.degrees(math.atan2(vec.y(), vec.x()) - math.atan2(start.y(), start.x()))
            angle = d["rotation"] + delta
            if modifiers & Qt.ShiftModifier:
                angle = round(angle / 15) * 15
            d["item"].setRotation(angle % 360)

    def end(self):
        d, self._drag = self._drag, None
        if d is None:
            return
        new_state = capture_state(d["item"])
        if new_state[2:] != d["old"][2:]:
            text = "Escalar" if d["kind"] == "scale" else "Rotar"
            self.view.undo_stack.push(TransformCommand(d["item"], d["old"], new_state, text))
        self.sync()
