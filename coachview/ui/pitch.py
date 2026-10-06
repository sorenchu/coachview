"""Playing-field drawing (rugby or football) and the interactive pitch used to record (x, y)."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..models.pitch import PitchSpec, primitives

LINES = QColor(255, 255, 255, 220)


def pitch_rect(bounds: QRectF, spec: PitchSpec, margin=6.0) -> QRectF:
    """Largest rectangle with the field's aspect ratio centered in `bounds`."""
    avail = bounds.adjusted(margin, margin, -margin, -margin)
    ratio = spec.total_length / spec.width_m
    w = max(1.0, min(avail.width(), avail.height() * ratio))
    h = w / ratio
    return QRectF(avail.center().x() - w / 2, avail.center().y() - h / 2, w, h)


def paint_pitch(painter: QPainter, rect: QRectF, spec: PitchSpec, grass="#2e7d32"):
    """Draw the field filling `rect` (already at the right aspect ratio)."""
    grass = QColor(grass)
    sx = rect.width() / spec.total_length
    sy = rect.height() / spec.width_m

    def pt(x, y):
        return QPointF(rect.left() + x * sx, rect.top() + y * sy)

    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(grass)
    painter.drawRect(rect.adjusted(-4, -4, 4, 4))
    width = max(1.0, rect.width() / 320)
    solid = QPen(LINES, width)
    dashed = QPen(LINES, width, Qt.DashLine)
    post = QPen(QColor("#ffffff"), width * 2.5, Qt.SolidLine, Qt.RoundCap)
    for prim in primitives(spec):
        kind, style = prim[0], prim[-1]
        if kind == "rect":
            _, x, y, w, h, _ = prim
            r = QRectF(pt(x, y), pt(x + w, y + h))
            if style == "fill":
                painter.setPen(Qt.NoPen)
                painter.setBrush(grass.darker(115))
            else:
                painter.setPen(solid)
                painter.setBrush(Qt.NoBrush)
            painter.drawRect(r)
        elif kind == "line":
            _, x1, y1, x2, y2, _ = prim
            painter.setPen({"dashed": dashed, "post": post}.get(style, solid))
            painter.drawLine(pt(x1, y1), pt(x2, y2))
        elif kind == "circle":
            _, cx, cy, radius, _ = prim
            painter.setPen(solid)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(pt(cx, cy), radius * sx, radius * sy)
        elif kind == "dot":
            _, x, y, _ = prim
            painter.setPen(Qt.NoPen)
            painter.setBrush(LINES)
            painter.drawEllipse(pt(x, y), 1.5, 1.5)
    painter.restore()


class PitchWidget(QWidget):
    """Click to report a normalized position (0..1, 0..1); x runs along the length."""

    clicked = Signal(float, float)

    def __init__(self, spec: PitchSpec, color="#2e7d32", parent=None):
        super().__init__(parent)
        self.spec = spec
        self.grass = QColor(color)
        self.marker = None          # highlighted location
        self.others = []            # faint locations of other events
        self.setMinimumSize(120, 80)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("Haz clic para registrar la posición del evento seleccionado")

    def set_marker(self, location, others=()):
        self.marker = location
        self.others = list(others)
        self.update()

    def _rect(self):
        return pitch_rect(QRectF(self.rect()), self.spec)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self._rect()
        paint_pitch(painter, rect, self.spec, self.grass)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 90))
        for x, y in self.others:
            painter.drawEllipse(QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height()), 3, 3)
        if self.marker:
            x, y = self.marker
            painter.setPen(QPen(Qt.black, 1.5))
            painter.setBrush(QColor("#ffcc00"))
            painter.drawEllipse(QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height()), 6, 6)
        if not self.isEnabled():
            painter.fillRect(self.rect(), QColor(0, 0, 0, 90))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        rect = self._rect()
        p = event.position()
        if rect.contains(p):
            self.clicked.emit((p.x() - rect.left()) / rect.width(), (p.y() - rect.top()) / rect.height())
