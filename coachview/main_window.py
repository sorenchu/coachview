from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from .toolbars import StyleToolBar, ToolsToolBar
from .video_view import VideoOverlayView

SPEEDS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0]
DEFAULT_FPS = 25.0
VIDEO_FILTER = "Vídeos (*.mp4 *.mkv *.mov *.avi *.webm *.m4v);;Todos los archivos (*)"

HIDE_ON_PLAY = 0
FREEZE_ON_PLAY = 1


def format_ms(ms: int) -> str:
    s, ms = divmod(max(ms, 0), 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}.{ms // 10:02}" if h else f"{m:02}:{s:02}.{ms // 10:02}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CoachView")
        self.resize(1200, 760)

        self.fps = DEFAULT_FPS
        self._seeking = False

        self.view = VideoOverlayView()
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.view.video_item)

        self._build_controls()
        self._build_toolbars()
        self._build_menu()
        self._build_shortcuts()

        self.player.playbackStateChanged.connect(self._on_state_changed)
        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(self._on_duration_changed)
        self.player.metaDataChanged.connect(self._on_metadata_changed)
        self.player.errorOccurred.connect(self._on_error)
        self.view.annotationsChanged.connect(self._update_edit_actions)
        self.view.frameRequested.connect(self.go_to_frame)
        self.view.selectionStyleChanged.connect(self.style_bar.show_style)
        self.view.scene().selectionChanged.connect(self._update_edit_actions)

        self._on_state_changed(self.player.playbackState())
        self._set_media_controls_enabled(False)

    # --- UI construction ----------------------------------------------------

    def _build_controls(self):
        style = self.style()

        self.play_btn = QPushButton()
        self.play_btn.clicked.connect(self.toggle_play)

        self.prev_frame_btn = QPushButton(style.standardIcon(QStyle.SP_MediaSeekBackward), "")
        self.prev_frame_btn.setToolTip("Fotograma anterior (←)")
        self.prev_frame_btn.clicked.connect(lambda: self.step_frames(-1))

        self.next_frame_btn = QPushButton(style.standardIcon(QStyle.SP_MediaSeekForward), "")
        self.next_frame_btn.setToolTip("Fotograma siguiente (→)")
        self.next_frame_btn.clicked.connect(lambda: self.step_frames(1))

        self.seek_slider = QSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.sliderMoved.connect(self.player.setPosition)

        self.time_label = QLabel("00:00.00 / 00:00.00")
        self.frame_label = QLabel("Fotograma 0")

        self.speed_combo = QComboBox()
        for speed in SPEEDS:
            self.speed_combo.addItem(f"{speed:g}x", speed)
        self.speed_combo.setCurrentIndex(SPEEDS.index(1.0))
        self.speed_combo.currentIndexChanged.connect(
            lambda i: self.player.setPlaybackRate(self.speed_combo.itemData(i))
        )

        self.play_mode_combo = QComboBox()
        self.play_mode_combo.addItem("Ocultar dibujos al reproducir", HIDE_ON_PLAY)
        self.play_mode_combo.addItem("Congelar dibujos al reproducir", FREEZE_ON_PLAY)
        self.play_mode_combo.setToolTip("Qué hacer con los dibujos del fotograma pausado al reanudar")

        self.mode_label = QLabel()

        # Keep keyboard focus off the controls so Space/arrows always reach our shortcuts.
        for w in (self.play_btn, self.prev_frame_btn, self.next_frame_btn, self.seek_slider,
                  self.speed_combo, self.play_mode_combo):
            w.setFocusPolicy(Qt.NoFocus)

        transport = QHBoxLayout()
        transport.addWidget(self.prev_frame_btn)
        transport.addWidget(self.play_btn)
        transport.addWidget(self.next_frame_btn)
        transport.addWidget(self.seek_slider, 1)
        transport.addWidget(self.time_label)
        transport.addWidget(QLabel("Velocidad:"))
        transport.addWidget(self.speed_combo)

        drawing = QHBoxLayout()
        drawing.addWidget(self.mode_label)
        drawing.addWidget(self.frame_label)
        drawing.addStretch(1)
        drawing.addWidget(self.play_mode_combo)

        layout = QVBoxLayout()
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.view, 1)
        layout.addLayout(transport)
        layout.addLayout(drawing)

        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)

    def _build_toolbars(self):
        self.tools_bar = ToolsToolBar(self)
        self.tools_bar.toolChanged.connect(self.view.set_tool)
        self.tools_bar.set_tool(self.view.tool_name())
        self.addToolBar(Qt.LeftToolBarArea, self.tools_bar)

        self.style_bar = StyleToolBar(self.view.style, self)
        self.style_bar.styleFieldChanged.connect(self.view.set_style_field)
        self.addToolBar(Qt.TopToolBarArea, self.style_bar)

        self.undo_action = QAction("↶ Deshacer", self)
        self.undo_action.setShortcut(QKeySequence.Undo)
        self.undo_action.triggered.connect(self.view.undo)
        self.redo_action = QAction("↷ Rehacer", self)
        self.redo_action.setShortcuts([QKeySequence.Redo, QKeySequence("Ctrl+Y")])
        self.redo_action.triggered.connect(self.view.redo)
        self.delete_action = QAction("✕ Eliminar", self)
        self.delete_action.setShortcut(QKeySequence.Delete)
        self.delete_action.setToolTip("Eliminar la selección (Supr)")
        self.delete_action.triggered.connect(self.view.delete_selected)
        self.clear_frame_action = QAction("Borrar fotograma", self)
        self.clear_frame_action.setToolTip("Eliminar todos los dibujos de este fotograma")
        self.clear_frame_action.triggered.connect(self.view.clear_current_frame)
        for action in (self.undo_action, self.redo_action, self.delete_action, self.clear_frame_action):
            self.style_bar.addAction(action)
        self.view.undo_stack.canUndoChanged.connect(self.undo_action.setEnabled)
        self.view.undo_stack.canRedoChanged.connect(self.redo_action.setEnabled)
        self.undo_action.setEnabled(False)
        self.redo_action.setEnabled(False)

    def _build_menu(self):
        open_action = QAction("&Abrir vídeo…", self)
        open_action.setShortcut(QKeySequence.Open)
        open_action.triggered.connect(self.open_dialog)
        quit_action = QAction("&Salir", self)
        quit_action.setShortcut(QKeySequence.Quit)
        quit_action.triggered.connect(self.close)

        file_menu = self.menuBar().addMenu("&Archivo")
        file_menu.addAction(open_action)
        file_menu.addSeparator()
        file_menu.addAction(quit_action)

        edit_menu = self.menuBar().addMenu("&Editar")
        for action in (self.undo_action, self.redo_action, self.delete_action, self.clear_frame_action):
            edit_menu.addAction(action)

    def _build_shortcuts(self):
        QShortcut(Qt.Key_Space, self, self.toggle_play)
        QShortcut(Qt.Key_Left, self, lambda: self.step_frames(-1))
        QShortcut(Qt.Key_Right, self, lambda: self.step_frames(1))

    # --- media --------------------------------------------------------------

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir vídeo", str(Path.home()), VIDEO_FILTER)
        if path:
            self.open_file(path)

    def open_file(self, path: str):
        self.view.clear_all()
        self.fps = DEFAULT_FPS
        self.player.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
        self.setWindowTitle(f"CoachView — {Path(path).name}")
        self._set_media_controls_enabled(True)
        # Show the first frame instead of a black screen; this also enters drawing mode.
        self.player.pause()

    def _set_media_controls_enabled(self, enabled: bool):
        for w in (self.play_btn, self.prev_frame_btn, self.next_frame_btn,
                  self.seek_slider, self.speed_combo):
            w.setEnabled(enabled)

    def toggle_play(self):
        if self.player.source().isEmpty():
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    @property
    def frame_ms(self) -> float:
        return 1000.0 / self.fps

    def frame_at(self, position_ms: int) -> int:
        return int(position_ms / self.frame_ms + 0.5)

    def go_to_frame(self, frame: int):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        self.player.setPosition(round(frame * self.frame_ms))

    def step_frames(self, delta: int):
        if self.player.source().isEmpty():
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        target = self.frame_at(self.player.position()) + delta
        last = self.frame_at(self.player.duration()) if self.player.duration() > 0 else target
        target = max(0, min(target, last))
        self.player.setPosition(round(target * self.frame_ms))

    # --- player signals -----------------------------------------------------

    def _on_state_changed(self, state):
        playing = state == QMediaPlayer.PlayingState
        icon = QStyle.SP_MediaPause if playing else QStyle.SP_MediaPlay
        self.play_btn.setIcon(self.style().standardIcon(icon))
        self.play_btn.setToolTip("Pausa (Espacio)" if playing else "Reproducir (Espacio)")

        # Pausing enters drawing mode; playing leaves it.
        self.view.set_drawing_enabled(not playing and not self.player.source().isEmpty())
        if playing:
            freeze = self.play_mode_combo.currentData() == FREEZE_ON_PLAY
            self.view.set_overlay_visible(freeze)
        else:
            self.view.set_current_frame(self.frame_at(self.player.position()))
            self.view.set_overlay_visible(True)

        self.mode_label.setText("✏️ Modo dibujo" if self.view.drawing_enabled() else "▶ Reproduciendo"
                                if playing else "")
        self._update_edit_actions()

    def _on_position_changed(self, position: int):
        if not self._seeking:
            self.seek_slider.setValue(position)
        self.time_label.setText(f"{format_ms(position)} / {format_ms(self.player.duration())}")
        frame = self.frame_at(position)
        self.frame_label.setText(f"Fotograma {frame}")
        # While playing in "freeze" mode the paused frame's drawings stay on screen,
        # so we only track the frame when paused.
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            self.view.set_current_frame(frame)

    def _on_duration_changed(self, duration: int):
        self.seek_slider.setRange(0, duration)
        self.seek_slider.setPageStep(max(1000, duration // 20))
        self.time_label.setText(f"{format_ms(self.player.position())} / {format_ms(duration)}")

    def _on_metadata_changed(self):
        fps = self.player.metaData().value(QMediaMetaData.VideoFrameRate)
        try:
            fps = float(fps)
        except (TypeError, ValueError):
            fps = 0.0
        self.fps = fps if fps > 0 else DEFAULT_FPS

    def _on_error(self, _error, message: str):
        self.statusBar().showMessage(f"Error: {message}", 8000)

    def _on_seek_pressed(self):
        self._seeking = True

    def _on_seek_released(self):
        self._seeking = False
        self.player.setPosition(self.seek_slider.value())

    def _update_edit_actions(self):
        editing = self.view.drawing_enabled()
        self.delete_action.setEnabled(editing and bool(self.view.selected_annotations()))
        self.clear_frame_action.setEnabled(editing and self.view.current_frame_has_drawings())
