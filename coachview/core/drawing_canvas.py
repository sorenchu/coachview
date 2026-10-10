"""Video surface with a synchronized annotation overlay.

The video and the drawings live in the same QGraphicsScene, whose coordinate
system is the video's native resolution. Scaling the view therefore scales
video and drawings together, so they can never drift apart.
"""

from dataclasses import replace

from PySide6.QtCore import QRectF, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPathStroker, QUndoStack
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QInputDialog, QLabel, QMenu

from .annotations import (
    ENDED,
    HOLD_EVENT,
    HOLD_FRAME,
    IDLE,
    PICK_WIDTH,
    ShapeAnnotation,
    SpotlightItem,
    visible_at,
    Annotation,
    Calibration,
    DimLayer,
    MeasurementAnnotation,
    Style,
    TextAnnotation,
    TrackMixin,
)
from .commands import (
    AddItemsCommand,
    CalibrationCommand,
    MoveCommand,
    RemoveItemsCommand,
    StyleCommand,
    TrackEditCommand,
    TextEditCommand,
)
from .selection import SelectionFrame
from .drawing_tools import TOOL_NAMES, make_tools

VIDEO_Z = 0
REFERENCE_HEIGHT = 720  # style sizes are expressed for a 720p frame


class VideoOverlayView(QGraphicsView):
    """Shows the video and manages per-frame annotations, tools and undo."""

    frameRequested = Signal(int)
    selectionStyleChanged = Signal(object)
    annotationsChanged = Signal()
    trackCreated = Signal(object)            # new player track: start tracking it
    trackCorrected = Signal(object, int)     # track repositioned at a frame: track again from there
    trackStateChanged = Signal(object)       # track edited (end, undo/redo…)
    trackRemoved = Signal(object)
    calibrationChanged = Signal()
    drawRequested = Signal()                 # the user started drawing on a playing video: pause it
    toolRequested = Signal(str)              # e.g. Esc goes back to "select"
    styleTargetChanged = Signal(str, object) # what the style bar edits ("Flecha", "2 dibujos…") and its style
    toolStylesChanged = Signal()             # a tool's remembered style changed (to persist it)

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
        self.default_style = Style()
        self._tool_styles: dict[str, Style] = {}   # each tool remembers its own style
        self.frame_ms_provider = lambda: 40.0
        self.event_end_provider = lambda start_ms: None  # end (ms) of the event containing a moment
        self.unit = 1.0
        self.calibration = Calibration()
        self.video_size = QSizeF()

        # frame index -> annotation items drawn on that frame
        self._annotations: dict[int, list] = {}
        self._current_frame = 0
        self._track_frame = 0   # frame being displayed (follows playback)
        self._freeze_frame = None  # while playing in "freeze" mode: show the drawings of this frame
        self._drawing_enabled = False
        self._move_start = {}
        self._track_start = {}

        self._tools = make_tools(self)
        self._tool_name = "pen"
        self._tool = self._tools[self._tool_name]

        self._scene.selectionChanged.connect(self._on_selection_changed)
        self._scene.changed.connect(lambda _: self.selection_frame.sync())

        # Instructions for the current tool, over the bottom of the video.
        self.hint_label = QLabel(self.viewport())
        self.hint_label.setStyleSheet("background: rgba(0,0,0,170); color: white; padding: 4px 8px;"
                                      " border-radius: 4px; font-size: 12px;")
        self.hint_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hint_label.hide()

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

    # --- modes --------------------------------------------------------------

    def set_drawing_enabled(self, enabled: bool):
        self._drawing_enabled = enabled
        if not enabled:
            self._tool.cancel()
            self.finish_text_editing()
            self._scene.clearSelection()
        self.setInteractive(enabled)
        self._update_cursor()
        # Orange frame = drawing mode, so it is obvious that clicks draw.
        self.setStyleSheet("QGraphicsView { border: 3px solid #ff9500; }" if enabled
                           else "QGraphicsView { border: 3px solid transparent; }")
        self._update_hint()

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
            self._scene.clearSelection()  # the style bar now edits the new tool's style
        self._update_cursor()
        self._update_hint()
        self._emit_style_target()

    def tool_name(self) -> str:
        return self._tool_name

    @property
    def style(self) -> Style:
        """Style for new drawings with the current tool."""
        return self._tool_styles.get(self._tool_name, self.default_style)

    @style.setter
    def style(self, value: Style):
        self._tool_styles[self._tool_name] = value

    def tool_styles(self) -> dict:
        return dict(self._tool_styles)

    def set_tool_styles(self, styles: dict):
        self._tool_styles = dict(styles)
        self._emit_style_target()

    def _emit_style_target(self):
        items = self.selected_annotations()
        if items:
            label = items[0].kind_label() if len(items) == 1 else f"{len(items)} dibujos seleccionados"
            self.styleTargetChanged.emit(label, items[0].style())
        else:
            self.styleTargetChanged.emit(f"herramienta {TOOL_NAMES.get(self._tool_name, self._tool_name)}", self.style)

    def _update_hint(self):
        text = self._tool.hint() if self._drawing_enabled else ""
        if self._drawing_enabled and not self._tool.busy() and self._tool_name != "select":
            text += " · Esc: volver a Seleccionar"
        self.hint_label.setText(text)
        self.hint_label.setVisible(bool(text))
        self.hint_label.adjustSize()
        width = min(self.hint_label.sizeHint().width(), self.viewport().width() - 16)
        self.hint_label.setFixedWidth(max(10, width))
        self.hint_label.setWordWrap(width < self.hint_label.sizeHint().width())
        self.hint_label.adjustSize()
        self.hint_label.move(8, self.viewport().height() - self.hint_label.height() - 8)

    def _update_cursor(self):
        self.viewport().setCursor(self._tool.cursor if self._drawing_enabled else Qt.ArrowCursor)

    def set_style_field(self, name: str, value):
        self.set_style_fields({name: value})

    def set_style_fields(self, fields: dict):
        """With drawings selected the change applies to them (one undo step); otherwise to the
        current tool, which remembers it."""
        items = self.selected_annotations()
        if not items:
            self.style = replace(self.style, **fields)
            self._emit_style_target()
            self.toolStylesChanged.emit()
            return
        olds = [i.style() for i in items]
        news = [replace(s, **{k: self._resolve(k, v, i) for k, v in fields.items()}) for s, i in zip(olds, items)]
        if news != olds:
            self.undo_stack.push(StyleCommand(items, olds, news))
        self._refresh_visibility()
        self._emit_style_target()

    def _resolve(self, name, value, item):
        """"Until the end of the event" becomes a concrete duration for each drawing."""
        if name != "hold_ms" or value != HOLD_EVENT:
            return value
        frame_ms = self.frame_ms_provider()
        start = round(item.frame * frame_ms)
        end = self.event_end_provider(start)
        return max(0, end - start) if end is not None else 3000

    def hide_from_here(self, items=None):
        """Selected drawings stop showing after the current frame."""
        items = [i for i in (items or self.selected_annotations()) if not isinstance(i, TrackMixin)]
        if not items:
            return
        frame_ms = self.frame_ms_provider()
        olds = [i.style() for i in items]
        news = [replace(s, hold_ms=max(HOLD_FRAME, round((self._current_frame - i.frame) * frame_ms)))
                for s, i in zip(olds, items)]
        self.undo_stack.push(StyleCommand(items, olds, news))
        self._refresh_visibility()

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
        """Paused on `frame`: show the drawings whose on-screen time includes it."""
        if frame == self._current_frame and frame == self._track_frame:
            return
        self._tool.cancel()
        self.finish_text_editing()
        self._scene.clearSelection()
        self._current_frame = frame
        self._track_frame = frame
        self._refresh_visibility()

    def current_frame(self) -> int:
        return self._current_frame

    def set_freeze(self, frame):
        """While playing, keep showing the drawings of `frame` (None: drawings follow their duration)."""
        self._freeze_frame = frame
        self._refresh_visibility()

    def is_shown(self, item, frame=None) -> bool:
        frame = self._track_frame if frame is None else frame
        return visible_at(item, frame, self.frame_ms_provider())

    def _refresh_visibility(self, emit=True):
        reference = self._freeze_frame if self._freeze_frame is not None else self._track_frame
        frame_ms = self.frame_ms_provider()
        for items in self._annotations.values():
            for item in items:
                if isinstance(item, TrackMixin):
                    item.apply_frame(self._track_frame)  # tracks always follow the video
                else:
                    item.setVisible(visible_at(item, reference, frame_ms))
        if emit:
            self.annotationsChanged.emit()

    def visible_drawings(self) -> list:
        return [i for items in self._annotations.values() for i in items
                if not isinstance(i, TrackMixin) and self.is_shown(i, self._current_frame)]

    # --- player tracks ------------------------------------------------------

    def tracks(self) -> list:
        return [i for items in self._annotations.values() for i in items if isinstance(i, TrackMixin)]

    def update_tracks(self, frame: int):
        """Called for each displayed video frame: move tracks and show/hide timed drawings."""
        if frame == self._track_frame:
            return
        self._track_frame = frame
        self._refresh_visibility(emit=False)

    def track_positions_changed(self, item):
        if self.is_registered(item):
            item.apply_frame(self._track_frame)

    def track_state_changed(self, item):
        item.apply_frame(self._track_frame)
        self.trackStateChanged.emit(item)
        self.annotationsChanged.emit()

    def selected_tracks(self) -> list:
        return [i for i in self.selected_annotations() if isinstance(i, TrackMixin)]

    def finish_track_here(self, item):
        """The highlight disappears after the current frame."""
        frame = self._current_frame
        old = item.state()
        item.set_state(old)
        item.truncate_after(frame)
        item.end_frame = max(item.start_frame, frame)
        item.status = ENDED
        new = item.state()
        item.set_state(old)
        self.undo_stack.push(TrackEditCommand(self, item, old, new, "Terminar seguimiento", frame))

    def retrack_from_here(self, item, center=None, old=None):
        """Keep the track up to this frame (optionally moved to `center`) and track again from here."""
        frame = self._current_frame
        old = old or item.state()
        point = center or item.position_at(frame) or item.pos()
        item.set_keyframe(frame, point)
        item.end_frame = None
        item.status = IDLE
        new = item.state()
        item.set_state(old)
        self.undo_stack.push(TrackEditCommand(self, item, old, new, "Corregir seguimiento", frame))
        self.trackCorrected.emit(item, frame)

    def current_frame_has_drawings(self) -> bool:
        return bool(self.visible_drawings())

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

    def stroke_at(self, scene_pos):
        """Visible drawing whose line (not its inside) is under `scene_pos`: clicking it with
        any tool selects it, while clicking inside a shape still draws."""
        for item in self._scene.items(scene_pos):
            if not (isinstance(item, Annotation) and item.isVisible() and self.is_registered(item)):
                continue
            local = item.mapFromScene(scene_pos)
            if isinstance(item, TextAnnotation):
                return item
            if isinstance(item, ShapeAnnotation):
                stroker = QPainterPathStroker()
                stroker.setWidth(max(item.pen_width() if not isinstance(item, SpotlightItem) else 0,
                                     PICK_WIDTH * item.unit))
                if stroker.createStroke(item.path()).contains(local):
                    return item
                head = item._parts()[1]
                if head is not None and head.containsPoint(local, Qt.OddEvenFill):
                    return item
                label = getattr(item, "_label_bounds", None)
                if label is not None and label().contains(local):
                    return item
        return None

    def render_overlay(self, frame: int, drawings=True, tracks=True, only=None) -> QImage:
        """Transparent image at video resolution with what is shown at `frame`: the drawings
        visible then (or just the drawings in `only`) and/or the tracks at that frame."""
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
                    if isinstance(item, TrackMixin):
                        item.setVisible(tracks and item.apply_frame(frame))
                    elif only is not None:
                        item.setVisible(drawings and item in only)
                    else:
                        item.setVisible(drawings and self.is_shown(item, frame))
            painter = QPainter(image)
            painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
            self._scene.render(painter, QRectF(image.rect()), self._scene.sceneRect())
            painter.end()
        finally:
            for item, visible in saved:
                item.setVisible(visible)
            for item in self.tracks():
                item.apply_frame(self._track_frame)
            for item in selection:
                item.setSelected(True)
        return image

    # --- registry (used by undo commands) -----------------------------------

    def attach(self, item, frame: int):
        item.frame = frame
        if item.scene() is None:
            self._scene.addItem(item)
        self._annotations.setdefault(frame, []).append(item)
        if isinstance(item, TrackMixin):
            item.apply_frame(self._track_frame)
        else:
            item.setVisible(self.is_shown(item))

    def detach(self, item):
        item.setSelected(False)
        if isinstance(item, TrackMixin):
            self.trackRemoved.emit(item)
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
        if not isinstance(item, TrackMixin):  # tracks rotate/scale around the player's center
            item.setTransformOriginPoint(item.boundingRect().center())
            if item.style().hold_ms == HOLD_EVENT:
                item.frame = self._current_frame
                item.set_style(replace(item.style(), hold_ms=self._resolve("hold_ms", HOLD_EVENT, item)))
        self.undo_stack.push(AddItemsCommand(self, [item], self._current_frame, text))
        if isinstance(item, TrackMixin):
            self.trackCreated.emit(item)

    def delete_items(self, items, text="Eliminar dibujos"):
        items = [i for i in items if self.is_registered(i)]
        if items:
            self.undo_stack.push(RemoveItemsCommand(self, items, text))

    def style_items(self, items, fields: dict):
        """Change style fields of specific drawings (one undo step), e.g. from the drawings list."""
        items = [i for i in items if self.is_registered(i) and not isinstance(i, TrackMixin)]
        if not items:
            return
        olds = [i.style() for i in items]
        news = [replace(s, **{k: self._resolve(k, v, i) for k, v in fields.items()}) for s, i in zip(olds, items)]
        if news != olds:
            self.undo_stack.push(StyleCommand(items, olds, news))
        self._refresh_visibility()

    def delete_selected(self):
        items = self.selected_annotations()
        if items:
            self.undo_stack.push(RemoveItemsCommand(self, items))

    def clear_current_frame(self):
        """Delete every drawing visible right now (player tracks excluded)."""
        items = self.visible_drawings()
        if items:
            self.undo_stack.push(RemoveItemsCommand(self, items, "Borrar dibujos visibles"))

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
        try:
            self._refresh_visibility(emit=False)
        except RuntimeError:
            return  # the window is being destroyed and its items are already gone
        self._update_hint()
        self.annotationsChanged.emit()

    # --- selection ----------------------------------------------------------

    def _on_selection_changed(self):
        self._emit_style_target()
        self.selection_frame.sync()

    # --- input --------------------------------------------------------------

    def _editing_text_at(self, event):
        item = self.itemAt(event.position().toPoint())
        return isinstance(item, TextAnnotation) and item.is_editing()

    def mousePressEvent(self, event):
        if not self._drawing_enabled:
            # Drawing on a playing video pauses it first (if there is a video).
            if event.button() == Qt.LeftButton:
                self.drawRequested.emit()
            if not self._drawing_enabled:
                return
        pos = self.mapToScene(event.position().toPoint())
        self._passthrough = False
        if (self._tool_name != "select" and event.button() == Qt.LeftButton and not self._tool.busy()
                and not event.modifiers() & Qt.AltModifier and not self._editing_text_at(event)):
            hit = self.stroke_at(pos)
            if hit is not None and not (self._tool_name == "text" and isinstance(hit, TextAnnotation)):
                # Clicking an existing drawing with any tool selects it (Alt draws on top instead).
                self.finish_text_editing()
                if not hit.isSelected():
                    self._scene.clearSelection()
                    hit.setSelected(True)
                self._passthrough = True
        if self._tool_name == "select" or self._passthrough or self._editing_text_at(event):
            super().mousePressEvent(event)
            self._move_start = {i: i.pos() for i in self.selected_annotations()}
            self._track_start = {i: i.state() for i in self.selected_tracks()}
            return
        if self.selected_annotations():
            self._scene.clearSelection()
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
        self._update_hint()
        event.accept()

    def mouseMoveEvent(self, event):
        if (self._drawing_enabled and self._tool_name != "select" and not getattr(self, "_passthrough", False)
                and not self._editing_text_at(event)):
            if self._tool.move(self.mapToScene(event.position().toPoint()), event.modifiers()):
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._drawing_enabled:
            return
        if self._tool_name == "select" or getattr(self, "_passthrough", False) or self._editing_text_at(event):
            self._passthrough = False
            super().mouseReleaseEvent(event)
            moves = [(i, old, i.pos()) for i, old in self._move_start.items()
                     if i.scene() is not None and i.pos() != old]
            tracks = [(i, new) for i, _old, new in moves if isinstance(i, TrackMixin)]
            moves = [m for m in moves if not isinstance(m[0], TrackMixin)]
            starts, self._track_start = self._track_start, {}
            self._move_start = {}
            if moves:
                self.undo_stack.push(MoveCommand(moves))
            for item, center in tracks:
                # Dragging a track corrects the player's position here and tracks again from it.
                self.retrack_from_here(item, center, starts.get(item))
            return
        if event.button() == Qt.LeftButton:
            self._tool.release(self.mapToScene(event.position().toPoint()), event.modifiers())
        self._update_hint()
        event.accept()

    def contextMenuEvent(self, event):
        item = self.annotation_at(self.mapToScene(event.pos())) if self._drawing_enabled else None
        if item is None or (self._tool.busy() and self._tool_name != "select"):
            return super().contextMenuEvent(event)
        menu = QMenu(self)
        if isinstance(item, TrackMixin):
            menu.addAction("⏹ Terminar el seguimiento aquí", lambda: self.finish_track_here(item))
            menu.addAction("↻ Seguir de nuevo desde aquí", lambda: self.retrack_from_here(item))
        else:
            menu.addAction("⏹ Ocultar desde aquí", lambda: self.hide_from_here([item]))
        menu.addSeparator()
        menu.addAction("Eliminar", lambda: self.undo_stack.push(RemoveItemsCommand(self, [item])))
        menu.exec(event.globalPos())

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
            self._update_hint()
            return
        if event.key() == Qt.Key_Escape:
            if self._scene.selectedItems():
                self._scene.clearSelection()
            elif self._tool_name != "select":
                self.toolRequested.emit("select")
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()
        self._update_hint()
