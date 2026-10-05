"""Video surface with a synchronized drawing overlay.

The video and the drawings live in the same QGraphicsScene, whose coordinate
system is the video's native resolution. Scaling the view therefore scales
video and drawings together, so they can never drift apart.
"""

from PySide6.QtCore import QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsScene, QGraphicsView

VIDEO_Z = 0
OVERLAY_Z = 10


class VideoOverlayView(QGraphicsView):
    """Shows the video and stores free-hand annotations per frame."""

    drawingChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setBackgroundBrush(QColor("black"))
        self.setFrameShape(QGraphicsView.NoFrame)

        self.video_item = QGraphicsVideoItem()
        self.video_item.setZValue(VIDEO_Z)
        self.video_item.nativeSizeChanged.connect(self._on_native_size_changed)
        self._scene.addItem(self.video_item)
        self._set_video_size(QSizeF(1280, 720))

        self.pen = QPen(QColor("#ff3b30"), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        self._drawing_enabled = False
        self._current_path = None
        self._current_item = None

        # frame index -> list of overlay items drawn on that frame
        self._annotations: dict[int, list[QGraphicsPathItem]] = {}
        self._current_frame = 0
        self._overlay_visible = True

    # --- geometry -----------------------------------------------------------

    def _on_native_size_changed(self, size: QSizeF):
        if not size.isEmpty():
            self._set_video_size(size)

    def _set_video_size(self, size: QSizeF):
        self.video_item.setSize(size)
        self._scene.setSceneRect(QRectF(0, 0, size.width(), size.height()))
        self._fit()

    def _fit(self):
        self.fitInView(self._scene.sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    # --- overlay state ------------------------------------------------------

    def set_drawing_enabled(self, enabled: bool):
        self._drawing_enabled = enabled
        self.viewport().setCursor(Qt.CrossCursor if enabled else Qt.ArrowCursor)
        if not enabled:
            self._finish_stroke()

    def drawing_enabled(self) -> bool:
        return self._drawing_enabled

    def set_current_frame(self, frame: int):
        """Show only the annotations that belong to `frame`."""
        if frame == self._current_frame:
            return
        self._finish_stroke()
        self._current_frame = frame
        self._refresh_visibility()

    def set_overlay_visible(self, visible: bool):
        self._overlay_visible = visible
        self._refresh_visibility()

    def _refresh_visibility(self):
        for frame, items in self._annotations.items():
            show = self._overlay_visible and frame == self._current_frame
            for item in items:
                item.setVisible(show)

    def current_frame_has_drawings(self) -> bool:
        return bool(self._annotations.get(self._current_frame))

    def annotated_frames(self) -> list[int]:
        return sorted(f for f, items in self._annotations.items() if items)

    def undo(self):
        items = self._annotations.get(self._current_frame)
        if items:
            self._scene.removeItem(items.pop())
            self.drawingChanged.emit()

    def clear_current_frame(self):
        for item in self._annotations.pop(self._current_frame, []):
            self._scene.removeItem(item)
        self.drawingChanged.emit()

    def clear_all(self):
        for items in self._annotations.values():
            for item in items:
                self._scene.removeItem(item)
        self._annotations.clear()
        self.drawingChanged.emit()

    # --- free-hand drawing --------------------------------------------------

    def mousePressEvent(self, event):
        if self._drawing_enabled and event.button() == Qt.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            self._current_path = QPainterPath(pos)
            self._current_item = QGraphicsPathItem(self._current_path)
            self._current_item.setPen(self.pen)
            self._current_item.setZValue(OVERLAY_Z)
            self._scene.addItem(self._current_item)
            self._annotations.setdefault(self._current_frame, []).append(self._current_item)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._current_item is not None:
            self._current_path.lineTo(self.mapToScene(event.position().toPoint()))
            self._current_item.setPath(self._current_path)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._current_item is not None and event.button() == Qt.LeftButton:
            self._finish_stroke()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _finish_stroke(self):
        if self._current_item is not None:
            self._current_item = None
            self._current_path = None
            self.drawingChanged.emit()
