"""Small vector icons for the drawing tools (drawn with QPainter, no image files)."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

SIZE = 64  # drawn large and scaled down by Qt for crisp icons
INK = QColor("#2c2c2e")
ACCENT = QColor("#ff3b30")


def _arrow_head(painter, tip: QPointF, angle_deg: float, length=14):
    a = math.radians(angle_deg)
    left = QPointF(tip.x() - length * math.cos(a - 0.45), tip.y() - length * math.sin(a - 0.45))
    right = QPointF(tip.x() - length * math.cos(a + 0.45), tip.y() - length * math.sin(a + 0.45))
    painter.setBrush(painter.pen().color())
    painter.drawPolygon(QPolygonF([tip, left, right]))
    painter.setBrush(Qt.NoBrush)


def _draw(tool, p: QPainter):
    pen = QPen(INK, 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if tool == "select":
        path = QPainterPath(QPointF(16, 8))
        for x, y in ((16, 50), (27, 40), (35, 56), (42, 53), (34, 37), (49, 37)):
            path.lineTo(x, y)
        path.closeSubpath()
        p.setBrush(QColor("white"))
        p.drawPath(path)
    elif tool == "pen":
        path = QPainterPath(QPointF(8, 46))
        path.cubicTo(18, 20, 30, 60, 40, 30)
        path.quadTo(46, 14, 56, 18)
        p.setPen(QPen(ACCENT, 5, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)
    elif tool == "line":
        p.drawLine(QPointF(10, 54), QPointF(54, 10))
    elif tool == "arrow":
        p.setPen(QPen(ACCENT, 5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(10, 54), QPointF(50, 14))
        _arrow_head(p, QPointF(54, 10), -45)
    elif tool in ("rect", "shapes"):
        p.drawRect(QRectF(10, 16, 44, 32))
    elif tool == "ellipse":
        p.drawEllipse(QRectF(8, 14, 48, 36))
    elif tool == "polygon":
        p.drawPolygon(QPolygonF([QPointF(32, 8), QPointF(56, 26), QPointF(46, 54), QPointF(18, 54), QPointF(8, 26)]))
    elif tool in ("spotlight", "highlight", "spotlight_polygon"):
        p.fillRect(QRectF(4, 8, 56, 48), QColor(0, 0, 0, 150))
        hole = QPainterPath()
        if tool == "spotlight_polygon":
            hole.addPolygon(QPolygonF([QPointF(32, 14), QPointF(50, 28), QPointF(42, 50), QPointF(20, 46), QPointF(16, 24)]))
            hole.closeSubpath()
        else:
            hole.addEllipse(QRectF(18, 18, 28, 28))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffeb99"))
        p.drawPath(hole)
        p.setPen(QPen(QColor("white"), 3))
        p.setBrush(Qt.NoBrush)
        p.drawPath(hole)
    elif tool in ("track", "track_spotlight"):
        if tool == "track_spotlight":
            p.fillRect(QRectF(4, 8, 56, 48), QColor(0, 0, 0, 150))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#5ac8fa") if tool == "track" else QColor("#ffeb99"))
        p.drawEllipse(QPointF(36, 20), 6, 6)            # player head
        p.drawRoundedRect(QRectF(29, 27, 14, 20), 5, 5)   # body
        p.setPen(QPen(ACCENT if tool == "track" else QColor("white"), 4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(20, 8, 32, 46))
        p.setPen(QPen(INK if tool == "track" else QColor("white"), 3, Qt.DashLine))
        p.drawLine(QPointF(4, 50), QPointF(18, 40))       # motion trail
    elif tool == "text":
        font = QFont()
        font.setPixelSize(46)
        font.setBold(True)
        p.setFont(font)
        p.drawText(QRectF(0, 0, SIZE, SIZE), Qt.AlignCenter, "T")
    elif tool == "calibrate":
        p.drawLine(QPointF(8, 32), QPointF(56, 32))
        for x in (8, 20, 32, 44, 56):
            p.drawLine(QPointF(x, 24 if x in (8, 32, 56) else 28), QPointF(x, 32))
    elif tool in ("distance", "measure"):
        p.drawLine(QPointF(10, 32), QPointF(54, 32))
        p.drawLine(QPointF(10, 22), QPointF(10, 42))
        p.drawLine(QPointF(54, 22), QPointF(54, 42))
    elif tool == "angle":
        p.drawLine(QPointF(10, 52), QPointF(56, 52))
        p.drawLine(QPointF(10, 52), QPointF(46, 14))
        p.setPen(QPen(ACCENT, 4))
        p.drawArc(QRectF(-8, 34, 36, 36), 0, 47 * 16)
    elif tool == "area":
        poly = QPolygonF([QPointF(10, 14), QPointF(54, 20), QPointF(48, 52), QPointF(14, 46)])
        p.setBrush(QColor(255, 59, 48, 90))
        p.drawPolygon(poly)


def tool_icon(tool: str) -> QIcon:
    pixmap = QPixmap(SIZE, SIZE)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    _draw(tool, painter)
    painter.end()
    return QIcon(pixmap)
