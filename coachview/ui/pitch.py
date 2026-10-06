"""Football pitch drawing and the interactive pitch used to record (x, y)."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

GRASS = QColor("#2e7d32")
LINES = QColor(255, 255, 255, 220)


def pitch_rect(bounds: QRectF, length_m: float, width_m: float, margin=6.0) -> QRectF:
    """Largest rectangle with the pitch's aspect ratio centered in `bounds`."""
    avail = bounds.adjusted(margin, margin, -margin, -margin)
    ratio = length_m / width_m
    w = min(avail.width(), avail.height() * ratio)
    h = w / ratio
    return QRectF(avail.center().x() - w / 2, avail.center().y() - h / 2, w, h)


def paint_pitch(painter: QPainter, rect: QRectF, length_m=105.0, width_m=68.0, grass=GRASS):
    """Draw a horizontal football pitch filling `rect` (already at the right aspect ratio)."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(grass)
    painter.drawRect(rect.adjusted(-4, -4, 4, 4))
    sx = rect.width() / length_m
    sy = rect.height() / width_m

    def r(x, y, w, h):
        return QRectF(rect.left() + x * sx, rect.top() + y * sy, w * sx, h * sy)

    pen = QPen(LINES, max(1.0, rect.width() / 300))
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawRect(rect)
    mid = rect.left() + rect.width() / 2
    painter.drawLine(QPointF(mid, rect.top()), QPointF(mid, rect.bottom()))
    painter.drawEllipse(QPointF(mid, rect.center().y()), 9.15 * sx, 9.15 * sy)
    cy = width_m / 2
    for left in (True, False):
        box_x = 0 if left else length_m - 16.5
        small_x = 0 if left else length_m - 5.5
        painter.drawRect(r(box_x, cy - 20.16, 16.5, 40.32))
        painter.drawRect(r(small_x, cy - 9.16, 5.5, 18.32))
        spot = 11 if left else length_m - 11
        painter.setBrush(LINES)
        painter.drawEllipse(QPointF(rect.left() + spot * sx, rect.center().y()), 1.5, 1.5)
        painter.setBrush(Qt.NoBrush)
    painter.setBrush(LINES)
    painter.drawEllipse(rect.center(), 1.5, 1.5)
    painter.restore()


class PitchWidget(QWidget):
    """Click to report a normalized position (0..1, 0..1); x runs along the length."""

    clicked = Signal(float, float)

    def __init__(self, length_m=105.0, width_m=68.0, color="#2e7d32", parent=None):
        super().__init__(parent)
        self.length_m = length_m
        self.width_m = width_m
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
        return pitch_rect(QRectF(self.rect()), self.length_m, self.width_m)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self._rect()
        paint_pitch(painter, rect, self.length_m, self.width_m, self.grass)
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
