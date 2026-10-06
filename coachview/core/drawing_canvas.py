"""Video surface with a synchronized annotation overlay.

The video and the drawings live in the same QGraphicsScene, whose coordinate
system is the video's native resolution. Scaling the view therefore scales
video and drawings together, so they can never drift apart.
"""

from dataclasses import replace

from PySide6.QtCore import QRectF, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QUndoStack
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QInputDialog

from .annotations import Annotation, Calibration, DimLayer, MeasurementAnnotation, Style, TextAnnotation
from .commands import (
    AddItemsCommand,
    CalibrationCommand,
    MoveCommand,
    RemoveItemsCommand,
    StyleCommand,
    TextEditCommand,
)
from .selection import SelectionFrame
from .drawing_tools import make_tools

VIDEO_Z = 0
REFERENCE_HEIGHT = 720  # style sizes are expressed for a 720p frame


class VideoOverlayView(QGraphicsView):
    """Shows the video and manages per-frame annotations, tools and undo."""

    frameRequested = Signal(int)
    selectionStyleChanged = Signal(object)
    annotationsChanged = Signal()
    calibrationChanged = Signal()

    def __init__(self, parent=None, undo_stack=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setBackgroundBrush(QColor("black"))
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setMouseTracking(True)

        self.video_item = QGraphicsVideoItem()
        self.video_item.setZValue(VIDEO_Z)
        self.video_item.nativeSizeChanged.connect(self._on_native_size_changed)
        self._scene.addItem(self.video_item)

        self.dim_layer = DimLayer()
        self._scene.addItem(self.dim_layer)
        self.selection_frame = SelectionFrame(self)
        self._scene.addItem(self.selection_frame)

        self.undo_stack = undo_stack if undo_stack is not None else QUndoStack(self)
        self.undo_stack.indexChanged.connect(self._on_history_changed)
        self.style = Style()
        self.unit = 1.0
        self.calibration = Calibration()
        self.video_size = QSizeF()

        # frame index -> annotation items drawn on that frame
        self._annotations: dict[int, list] = {}
        self._current_frame = 0
        self._overlay_visible = True
        self._drawing_enabled = False
        self._move_start = {}

        self._tools = make_tools(self)
        self._tool_name = "pen"
        self._tool = self._tools[self._tool_name]

        self._scene.selectionChanged.connect(self._on_selection_changed)
        self._scene.changed.connect(lambda _: self.selection_frame.sync())

        self._set_video_size(QSizeF(1280, 720))
        self.set_drawing_enabled(False)

    # --- geometry -----------------------------------------------------------

    def _on_native_size_changed(self, size: QSizeF):
        if not size.isEmpty():
            self._set_video_size(size)

    def _set_video_size(self, size: QSizeF):
        self.video_size = QSizeF(size)
        self.video_item.setSize(size)
        rect = QRectF(0, 0, size.width(), size.height())
        self._scene.setSceneRect(rect)
        self.dim_layer.set_rect(rect)
        self.unit = size.height() / REFERENCE_HEIGHT
        self._fit()

    def _fit(self):
        self.fitInView(self._scene.sceneRect(), Qt.KeepAspectRatio)
        self.selection_frame.sync()

    def zoom(self) -> float:
        """Screen pixels per scene unit."""
        return self.transform().m11() or 1.0

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    # --- modes --------------------------------------------------------------

    def set_drawing_enabled(self, enabled: bool):
        self._drawing_enabled = enabled
        if not enabled:
            self._tool.cancel()
            self.finish_text_editing()
            self._scene.clearSelection()
        self.setInteractive(enabled)
        self._update_cursor()

    def drawing_enabled(self) -> bool:
        return self._drawing_enabled

    def set_tool(self, name: str):
        self._tool.cancel()
        self.finish_text_editing()
        self._tool_name = name
        self._tool = self._tools[name]
        if name == "select":
            self.setDragMode(QGraphicsView.RubberBandDrag)
        else:
            self.setDragMode(QGraphicsView.NoDrag)
            self._scene.clearSelection()
        self._update_cursor()

    def tool_name(self) -> str:
        return self._tool_name

    def _update_cursor(self):
        self.viewport().setCursor(self._tool.cursor if self._drawing_enabled else Qt.ArrowCursor)

    def set_style_field(self, name: str, value):
        """Change the style for new drawings and for the selected annotations."""
        self.style = replace(self.style, **{name: value})
        items = self.selected_annotations()
        olds = [i.style() for i in items]
        news = [replace(s, **{name: value}) for s in olds]
        if items and news != olds:
            self.undo_stack.push(StyleCommand(items, olds, news))

    # --- calibration --------------------------------------------------------

    def request_calibration(self, pixels: float):
        """Ask for the real length of a calibration line `pixels` long."""
        meters = self.ask_real_length(pixels)
        if meters:
            self.set_calibration(meters / pixels)

    def ask_real_length(self, pixels: float):
        current = self.calibration.meters_per_pixel
        default = pixels * current if current else 1.0
        meters, ok = QInputDialog.getDouble(
            self, "Calibrar escala",
            f"La línea mide {pixels:.1f} px.\nDistancia real en metros:",
            default, 0.01, 100000.0, 2)
        return meters if ok else None

    def set_calibration(self, meters_per_pixel):
        """Undoable change of the scale (None removes it)."""
        old = self.calibration.meters_per_pixel
        if old != meters_per_pixel:
            self.undo_stack.push(CalibrationCommand(self, old, meters_per_pixel))

    def apply_calibration(self, meters_per_pixel):
        self.calibration.meters_per_pixel = meters_per_pixel
        for items in self._annotations.values():
            for item in items:
                if isinstance(item, MeasurementAnnotation):
                    item.refresh()
        self.selection_frame.sync()
        self.calibrationChanged.emit()

    # --- frames and visibility ----------------------------------------------

    def set_current_frame(self, frame: int):
        """Show only the annotations that belong to `frame`."""
        if frame == self._current_frame:
            return
        self._tool.cancel()
        self.finish_text_editing()
        self._scene.clearSelection()
        self._current_frame = frame
        self._refresh_visibility()

    def current_frame(self) -> int:
        return self._current_frame

    def set_overlay_visible(self, visible: bool):
        self._overlay_visible = visible
        self._refresh_visibility()

    def _refresh_visibility(self):
        for frame, items in self._annotations.items():
            show = self._overlay_visible and frame == self._current_frame
            for item in items:
                item.setVisible(show)
        self.annotationsChanged.emit()

    def current_frame_has_drawings(self) -> bool:
        return bool(self._annotations.get(self._current_frame))

    def annotated_frames(self) -> list[int]:
        return sorted(f for f, items in self._annotations.items() if items)

    def all_annotations(self) -> list:
        return [item for frame in sorted(self._annotations) for item in self._annotations[frame]]

    def annotations(self, frame=None) -> list:
        frame = self._current_frame if frame is None else frame
        return list(self._annotations.get(frame, []))

    def selected_annotations(self) -> list:
        return [i for i in self._scene.selectedItems() if isinstance(i, Annotation)]

    def annotation_at(self, scene_pos):
        for item in self._scene.items(scene_pos):
            if isinstance(item, Annotation) and item.isVisible():
                return item
        return None

    def render_overlay(self, frame: int) -> QImage:
        """Transparent image at video resolution with the drawings of `frame` (as shown on screen)."""
        self.finish_text_editing()
        size = self.video_size.toSize()
        image = QImage(size, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        saved = [(item, item.isVisible()) for item in self._scene.items() if item.parentItem() is None]
        selection = self._scene.selectedItems()
        self._scene.clearSelection()
        try:
            self.video_item.setVisible(False)
            self.selection_frame.setVisible(False)
            for f, items in self._annotations.items():
                for item in items:
                    item.setVisible(f == frame)
            painter = QPainter(image)
            painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
            self._scene.render(painter, QRectF(image.rect()), self._scene.sceneRect())
            painter.end()
        finally:
            for item, visible in saved:
                item.setVisible(visible)
            for item in selection:
                item.setSelected(True)
        return image

    # --- registry (used by undo commands) -----------------------------------

    def attach(self, item, frame: int):
        item.frame = frame
        if item.scene() is None:
            self._scene.addItem(item)
        self._annotations.setdefault(frame, []).append(item)
        item.setVisible(self._overlay_visible and frame == self._current_frame)

    def detach(self, item):
        item.setSelected(False)
        items = self._annotations.get(item.frame, [])
        if item in items:
            items.remove(item)
        if item.scene() is not None:
            self._scene.removeItem(item)

    def is_registered(self, item) -> bool:
        return item in self._annotations.get(item.frame, [])

    # --- editing operations -------------------------------------------------

    def commit_new(self, item, text: str):
        """Register an item a tool just finished drawing (already in the scene)."""
        item.setTransformOriginPoint(item.boundingRect().center())
        self.undo_stack.push(AddItemsCommand(self, [item], self._current_frame, text))

    def delete_selected(self):
        items = self.selected_annotations()
        if items:
            self.undo_stack.push(RemoveItemsCommand(self, items))

    def clear_current_frame(self):
        items = self.annotations()
        if items:
            self.undo_stack.push(RemoveItemsCommand(self, items, "Borrar fotograma"))

    def clear_all(self):
        self._tool.cancel()
        self.finish_text_editing()
        for items in self._annotations.values():
            for item in items:
                if item.scene() is not None:
                    self._scene.removeItem(item)
        self._annotations.clear()
        self.undo_stack.clear()
        self.apply_calibration(None)
        self.annotationsChanged.emit()

    def replace_annotations(self, items_with_frames, meters_per_pixel):
        """Load a whole set of annotations (e.g. from a file); not undoable."""
        self.clear_all()
        self.apply_calibration(meters_per_pixel)
        for item, frame in items_with_frames:
            self.attach(item, frame)
        self.undo_stack.setClean()
        self.annotationsChanged.emit()

    def undo(self):
        self._history_step(undo=True)

    def redo(self):
        self._history_step(undo=False)

    def _history_step(self, undo: bool):
        self._tool.cancel()
        self.finish_text_editing()
        stack = self.undo_stack
        if not (stack.canUndo() if undo else stack.canRedo()):
            return
        cmd = stack.command(stack.index() - 1 if undo else stack.index())
        frame = getattr(cmd, "frame", None)
        stack.undo() if undo else stack.redo()
        if frame is not None and frame != self._current_frame:
            self.frameRequested.emit(frame)

    # --- text labels --------------------------------------------------------

    def finish_text_editing(self):
        focus = self._scene.focusItem()
        if isinstance(focus, TextAnnotation):
            focus.finish_editing()

    def on_text_edit_finished(self, item, old: str, new: str):
        if not self.is_registered(item):
            if new.strip():
                self.commit_new(item, "Texto")
            else:
                # Removing the item from inside its own focus-out handler is unsafe.
                QTimer.singleShot(0, lambda: item.scene() and item.scene().removeItem(item))
        elif old != new:
            if new.strip():
                self.undo_stack.push(TextEditCommand(item, old, new))
            else:
                item.setPlainText(old)  # so undoing the deletion restores the text
                self.undo_stack.push(RemoveItemsCommand(self, [item], "Eliminar texto"))

    def _on_history_changed(self, _index):
        self.annotationsChanged.emit()

    # --- selection ----------------------------------------------------------

    def _on_selection_changed(self):
        items = self.selected_annotations()
        if len(items) == 1:
            self.style = items[0].style()
            self.selectionStyleChanged.emit(self.style)
        self.selection_frame.sync()

    # --- input --------------------------------------------------------------

    def _editing_text_at(self, event):
        item = self.itemAt(event.position().toPoint())
        return isinstance(item, TextAnnotation) and item.is_editing()

    def mousePressEvent(self, event):
        if not self._drawing_enabled:
            return
        pos = self.mapToScene(event.position().toPoint())
        if self._tool_name == "select" or self._editing_text_at(event):
            super().mousePressEvent(event)
            self._move_start = {i: i.pos() for i in self.selected_annotations()}
            return
        had_editor = isinstance(self._scene.focusItem(), TextAnnotation)
        self.finish_text_editing()
        if had_editor and self._tool_name == "text":
            return  # first click outside a label just ends editing
        if event.button() == Qt.LeftButton:
            self._tool.press(pos, event.modifiers())
        elif event.button() == Qt.RightButton:
            handler = getattr(self._tool, "right_click", None)
            if not (handler and handler(pos)):
                self._tool.cancel()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drawing_enabled and self._tool_name != "select" and not self._editing_text_at(event):
            if self._tool.move(self.mapToScene(event.position().toPoint()), event.modifiers()):
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._drawing_enabled:
            return
        if self._tool_name == "select" or self._editing_text_at(event):
            super().mouseReleaseEvent(event)
            moves = [(i, old, i.pos()) for i, old in self._move_start.items()
                     if i.scene() is not None and i.pos() != old]
            self._move_start = {}
            if moves:
                self.undo_stack.push(MoveCommand(moves))
            return
        if event.button() == Qt.LeftButton:
            self._tool.release(self.mapToScene(event.position().toPoint()), event.modifiers())
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if not self._drawing_enabled:
            return
        if self._tool_name == "select" or self._editing_text_at(event):
            super().mouseDoubleClickEvent(event)
            return
        pos = self.mapToScene(event.position().toPoint())
        if not self._tool.double_click(pos, event.modifiers()):
            # Treat it as a normal press so fast clicking still draws.
            self.mousePressEvent(event)
        event.accept()

    def keyPressEvent(self, event):
        if self._drawing_enabled and self._tool.key_press(event):
            return
        if event.key() == Qt.Key_Escape and self._scene.selectedItems():
            self._scene.clearSelection()
            return
        super().keyPressEvent(event)
