"""Seek bar that shows where the events (colored bands) and drawings (orange marks) are."""

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPolygonF
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider

DRAWING_COLOR = QColor("#ff9500")


class TimelineSlider(QSlider):
    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setMinimumHeight(30)
        self._drawings = []   # [ms]
        self._events = []     # [(start_ms, end_ms, color)]

    def set_markers(self, drawings, events):
        self._drawings = list(drawings)
        self._events = list(events)
        self.update()

    def _groove(self) -> QRect:
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        groove = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        # The handle's center travels between these x positions.
        return QRect(groove.left() + handle.width() // 2, groove.top(),
                     groove.width() - handle.width(), groove.height())

    def _x(self, value, groove) -> float:
        span = max(1, self.maximum() - self.minimum())
        return groove.left() + (value - self.minimum()) / span * groove.width()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.maximum() <= self.minimum():
            return
        groove = self._groove()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        top = 1
        for start, end, color in self._events:
            if end < self.minimum() or start > self.maximum():
                continue
            x1 = self._x(max(start, self.minimum()), groove)
            x2 = max(x1 + 2, self._x(min(end, self.maximum()), groove))
            fill = QColor(color)
            fill.setAlpha(200)
            painter.setBrush(fill)
            painter.drawRect(QRect(int(x1), top, int(x2 - x1), 5))
        bottom = self.height() - 1
        painter.setBrush(DRAWING_COLOR)
        for ms in self._drawings:
            if self.minimum() <= ms <= self.maximum():
                x = self._x(ms, groove)
                painter.drawPolygon(QPolygonF([QPointF(x, bottom - 7), QPointF(x - 4, bottom), QPointF(x + 4, bottom)]))
        painter.end()

    def mousePressEvent(self, event):
        # Clicking the bar jumps there (instead of moving one page at a time).
        if event.button() == Qt.LeftButton and self.maximum() > self.minimum():
            groove = self._groove()
            ratio = (event.position().x() - groove.left()) / max(1, groove.width())
            value = round(self.minimum() + min(1.0, max(0.0, ratio)) * (self.maximum() - self.minimum()))
            self.setValue(value)
            self.sliderMoved.emit(value)
        super().mousePressEvent(event)
