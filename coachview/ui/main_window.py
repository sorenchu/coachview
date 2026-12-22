"""Analysis window: video + drawing overlay, tagging dashboard, event list,
event matrix, clip playlist and statistics."""

import json
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QKeySequence, QUndoStack
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QStyle,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import project_io
from ..core.drawing_canvas import VideoOverlayView
from ..core.annotations import Style, TrackMixin
from ..core.event_manager import EventManager
from ..core.library import DashboardLibrary, LibraryError, VideoLibrary
from ..core.settings import AppSettings
from ..core.tracking import TrackManager
from ..core.video_player import VideoPlayer
from ..models.dashboard import EVENT_TOGGLE, DashboardError, default_dashboard
from ..core.snapshot import compose, video_frame
from ..models.event import DURATION, POINT, format_time
from .dashboard_editor import DashboardEditor
from .dashboard_manager import DashboardManager
from .dashboard_panel import DashboardPanel, FittingScrollArea
from .descriptor_dialog import DescriptorDialog, needs_dialog
from .descriptor_manager import DescriptorManager
from .drawing_list import DrawingListWidget
from .event_list import EventListWidget
from .image_export_dialog import EVENT_FRAMES, ImageExportDialog
from .matrix_view import MatrixWidget
from .playlist_view import PlaylistWidget
from .settings_dialog import SPEEDS, SettingsDialog
from .stats_view import StatsWindow
from .timeline import TimelineSlider
from .toolbars import StylePanel, ToolGrid, reserved_keys, style_from_settings, style_to_settings
from .work_panel import DRAW, STATS, WorkPanel
from .video_library import VideoLibraryDialog
from .dock_title import DockTitleBar
from .video_window import VideoWindow
from .voice_input import VoiceInput
from ..core.voice import CHOOSE, PAUSE, PLAY, PLAYER_COMMANDS, STOP, UNDO, Interpreter, Target
from .widgets import ElidedLabel

VIDEO_FILTER = "Vídeos (*.mp4 *.mkv *.mov *.avi *.webm *.m4v);;Todos los archivos (*)"
ANALYSIS_FILTER = "Análisis CoachView (*.json);;Todos los archivos (*)"

HIDE_ON_PLAY = 0
FREEZE_ON_PLAY = 1


def format_ms(ms: int) -> str:
    s, ms = divmod(max(ms, 0), 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}.{ms // 10:02}" if h else f"{m:02}:{s:02}.{ms // 10:02}"


class DrawingSource:
    """Gives the clip exporter the annotated timestamps and their rendered overlays."""

    def __init__(self, window):
        self.window = window

    def _frames(self) -> dict[int, int]:
        player = self.window.player
        return {player.frame_time(f): f for f in self.window.view.annotated_frames()}

    def times(self) -> list[int]:
        """Timestamps of the frames that have static drawings (tracks excluded)."""
        view = self.window.view
        player = self.window.player
        return sorted({player.frame_time(f) for f in view.annotated_frames()
                       if any(not isinstance(i, TrackMixin) for i in view.annotations(f))})

    def render(self, time_ms, tracks=True):
        """Everything visible at that moment (drawings by their duration, and tracks)."""
        frame = self.window.player.frame_at(time_ms)
        return self.window.view.render_overlay(frame, drawings=True, tracks=tracks)

    def groups(self) -> list:
        """[(timestamp_ms, duration_ms, frame, items)]: drawings made on the same frame with the
        same on-screen duration (0 = that frame only, -1 = until hidden)."""
        view, player = self.window.view, self.window.player
        grouped = {}
        for frame in view.annotated_frames():
            for item in view.annotations(frame):
                if not isinstance(item, TrackMixin):
                    grouped.setdefault((frame, item.style().hold_ms), []).append(item)
        return [(player.frame_time(f), hold, f, items) for (f, hold), items in sorted(grouped.items())]

    def render_items(self, frame, items):
        return self.window.view.render_overlay(frame, drawings=True, tracks=False, only=items)

    # moving highlights (player tracks)
    @property
    def fps(self) -> float:
        return self.window.player.fps

    def frame_time(self, frame) -> int:
        return self.window.player.frame_time(frame)

    def track_frames(self, start_ms, end_ms) -> list[int]:
        """Frames in [start_ms, end_ms] where at least one player track is shown."""
        player = self.window.player
        first, last = player.frame_at(start_ms), player.frame_at(end_ms)
        frames = set()
        for track in self.window.view.tracks():
            frames.update(range(max(first, track.start_frame), min(last, track.last_frame()) + 1))
        return sorted(frames)

    def track_count(self, clips) -> int:
        """Tracks shown somewhere inside the clips."""
        frame_at = self.window.player.frame_at
        return sum(1 for t in self.window.view.tracks()
                   if any(t.start_frame <= frame_at(e) and t.last_frame() >= frame_at(s) for s, e in clips))

    def render_tracks(self, frame):
        return self.window.view.render_overlay(frame, drawings=False, tracks=True)


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.setWindowTitle("CoachView")
        self._initial_geometry_pending = True
        self.app_settings = AppSettings(settings, self)
        self._migrate_settings()
        self._open_libraries()

        self.undo_stack = QUndoStack(self)
        self.view = VideoOverlayView(undo_stack=self.undo_stack)
        self.player = VideoPlayer(self.view.video_item, self)
        self.events = EventManager(self.undo_stack, self)
        self.tracker = TrackManager(self.view, self.player, self.app_settings, self)

        self.analysis_path = None
        self._sidecar_pending = False
        self._seeking = False
        self._extra_dirty = False   # changes outside the undo stack (dashboard, margins)
        self._hotkeys = []
        self.mode = STATS
        self.mode_action = None
        self.voice = None   # VoiceInput, created when a descriptor dialog first needs it
        self.voice_session = False      # F2: listening for events and "pausa" / "continuar"
        self.voice_action = None
        self._voice_in_dialog = False   # the descriptor dialog has the microphone
        self._speech_start_ms = None    # video time when the current utterance began
        self.voice_interpreter = None
        self.selected_event_id = None
        self._editing_event = False     # the dashboard shows the selected event's descriptors
        self._selecting_tagged = False
        self.editor = None
        self.stats_window = None
        self.dashboard_manager = None
        self.video_entry = None
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self._autosave)
        self.dashboard, self.dashboard_path = self._initial_dashboard()

        self._build_controls()
        self._build_toolbars()
        self._build_docks()
        self._build_menu()
        self._build_shortcuts()
        self._connect()

        self.set_dashboard(self.dashboard, self.dashboard_path, mark_dirty=False)
        self._apply_settings()
        self.set_volume(self.app_settings.get("volume"))
        self.set_muted(self.app_settings.get("muted"))
        self._on_state_changed(self.player.player.playbackState())
        self._set_media_enabled(False)
        self._update_calibration_label()

    # --- construction -------------------------------------------------------

    def _build_controls(self):
        style = self.style()
        self.play_btn = QPushButton()
        self.play_btn.clicked.connect(self.player.toggle)
        self.prev_frame_btn = QPushButton(style.standardIcon(QStyle.SP_MediaSeekBackward), "")
        self.prev_frame_btn.setToolTip("Fotograma anterior (←)")
        self.prev_frame_btn.clicked.connect(lambda: self.player.step_frames(-1))
        self.next_frame_btn = QPushButton(style.standardIcon(QStyle.SP_MediaSeekForward), "")
        self.next_frame_btn.setToolTip("Fotograma siguiente (→)")
        self.next_frame_btn.clicked.connect(lambda: self.player.step_frames(1))

        self.seek_slider = TimelineSlider()
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.sliderMoved.connect(self.player.set_position)

        self.time_label = QLabel("00:00.00 / 00:00.00")
        self.frame_label = QLabel("Fotograma 0")
        self.speed_combo = QComboBox()
        for speed in SPEEDS:
            self.speed_combo.addItem(f"{speed:g}x", speed)
        self.speed_combo.setCurrentIndex(SPEEDS.index(1.0))
        self.speed_combo.setToolTip("Velocidad de reproducción")
        self.speed_combo.currentIndexChanged.connect(lambda i: self.player.set_rate(self.speed_combo.itemData(i)))

        self.play_mode_combo = QComboBox()
        self.play_mode_combo.addItem("Dibujos: duran lo indicado", HIDE_ON_PLAY)
        self.play_mode_combo.addItem("Dibujos: mantener los del fotograma pausado", FREEZE_ON_PLAY)
        self.play_mode_combo.setToolTip("Al reproducir: cada dibujo dura lo indicado, o se mantienen los dibujos "
                                        "del fotograma en el que pausaste")
        self.play_mode_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.play_mode_combo.setMinimumContentsLength(16)
        # Informative labels shorten with "…" so they never force the window wider than the screen.
        self.mode_label = ElidedLabel()
        self.calibration_label = ElidedLabel()
        self.tracking_label = ElidedLabel()
        self.tracking_label.setStyleSheet("color: #0a84ff; font-weight: bold;")
        self.recording_label = ElidedLabel()
        self.recording_label.setStyleSheet("color: #c62828; font-weight: bold;")

        # Keep keyboard focus off the controls so Space/arrows/hotkeys always reach the shortcuts.
        for w in (self.play_btn, self.prev_frame_btn, self.next_frame_btn, self.seek_slider,
                  self.speed_combo, self.play_mode_combo):
            w.setFocusPolicy(Qt.NoFocus)

        transport = QHBoxLayout()
        for w in (self.prev_frame_btn, self.play_btn, self.next_frame_btn):
            transport.addWidget(w)
        transport.addWidget(self.seek_slider, 1)
        transport.addWidget(self.time_label)
        transport.addWidget(self.speed_combo)
        transport.addSpacing(8)
        self.mute_btn = QToolButton()
        self.mute_btn.setCheckable(True)
        self.mute_btn.setAutoRaise(True)
        self.mute_btn.toggled.connect(self.set_muted)
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(90)
        self.volume_slider.valueChanged.connect(lambda v: self.set_volume(v / 100))
        for w in (self.mute_btn, self.volume_slider):
            w.setFocusPolicy(Qt.NoFocus)
        transport.addWidget(self.mute_btn)
        transport.addWidget(self.volume_slider)
        self.detach_btn = QToolButton()
        self.detach_btn.setAutoRaise(True)
        self.detach_btn.setText("⧉")
        self.detach_btn.setToolTip("Vídeo en ventana aparte (Ctrl+Shift+V) · F11: pantalla completa")
        self.detach_btn.setFocusPolicy(Qt.NoFocus)
        self.detach_btn.clicked.connect(self.toggle_video_window)
        transport.addWidget(self.detach_btn)
        self.voice_btn = QToolButton()
        self.voice_btn.setAutoRaise(True)
        self.voice_btn.setCheckable(True)
        self.voice_btn.setText("🎤")
        self.voice_btn.setFocusPolicy(Qt.NoFocus)
        self.voice_btn.clicked.connect(lambda checked: self.set_voice_session(checked))
        transport.addWidget(self.voice_btn)

        info = QHBoxLayout()
        info.addWidget(self.mode_label, 3)
        self.voice_label = ElidedLabel()
        self.voice_label.setStyleSheet("color: #c62828; font-weight: bold;")
        self.voice_label.hide()
        info.addWidget(self.voice_label, 3)
        info.addWidget(self.frame_label)
        info.addSpacing(12)
        info.addWidget(self.calibration_label, 2)
        info.addWidget(self.recording_label, 2)
        info.addWidget(self.tracking_label, 2)
        info.addWidget(self.play_mode_combo)

        # The video panel can live here or in its own window (second monitor).
        self.video_panel = QWidget()
        layout = QVBoxLayout(self.video_panel)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.view, 1)
        layout.addWidget(self._build_focus_bar())
        layout.addLayout(transport)
        layout.addLayout(info)

        self.video_placeholder = QWidget()
        placeholder = QVBoxLayout(self.video_placeholder)
        note = QLabel("El vídeo está en una ventana aparte.")
        note.setAlignment(Qt.AlignCenter)
        note.setStyleSheet("font-size: 15px; color: #666;")
        back = QPushButton("⇲ Traer el vídeo a esta ventana")
        back.clicked.connect(self.attach_video)
        placeholder.addStretch(1)
        placeholder.addWidget(note)
        placeholder.addWidget(back, 0, Qt.AlignCenter)
        placeholder.addStretch(1)
        self.video_placeholder.hide()

        central = QWidget()
        self.central_layout = QVBoxLayout(central)
        self.central_layout.setContentsMargins(0, 0, 0, 0)
        self.central_layout.addWidget(self.video_panel)
        self.central_layout.addWidget(self.video_placeholder)
        self.setCentralWidget(central)
        self.video_window = None

    def _build_toolbars(self):
        # Drawing tools and style live in the side panel's "Dibujo" mode (see _build_docks).
        self.tool_grid = ToolGrid()
        self.tool_grid.toolChanged.connect(self._choose_tool)
        self.tool_grid.set_tool(self.view.tool_name())
        self.addActions(self.tool_grid.actions())  # Mayús+letra also works in stats mode
        self.style_panel = StylePanel(self.view.style, self._load_json_setting("drawing_presets"))
        self.style_panel.styleFieldsChanged.connect(self.view.set_style_fields)
        self.style_panel.presetsChanged.connect(lambda presets: self._save_json_setting("drawing_presets", presets))
        self.edit_bar = QToolBar("Edición", self)
        self.edit_bar.setObjectName("edit")
        self.addToolBar(Qt.TopToolBarArea, self.edit_bar)

        self.undo_action = QAction("↶ Deshacer", self)
        self.undo_action.setShortcut(QKeySequence.Undo)
        self.undo_action.triggered.connect(self.view.undo)
        self.redo_action = QAction("↷ Rehacer", self)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        self.redo_action.triggered.connect(self.view.redo)
        self.delete_action = QAction("✕ Eliminar", self)
        self.delete_action.setShortcut(QKeySequence.Delete)
        self.delete_action.setToolTip("Eliminar los dibujos o eventos seleccionados (Supr)")
        self.delete_action.triggered.connect(self.delete_selection)
        self.clear_frame_action = QAction("Borrar dibujos visibles", self)
        self.clear_frame_action.setToolTip("Eliminar todos los dibujos que se ven en este momento")
        self.clear_frame_action.triggered.connect(self.view.clear_current_frame)
        self.end_track_action = QAction("⏹ Terminar aquí", self)
        self.end_track_action.setToolTip("Lo seleccionado deja de verse después de este fotograma "
                                         "(dibujos y jugadores seguidos)")
        self.end_track_action.triggered.connect(self.end_selection_here)
        self.retrack_action = QAction("↻ Seguir desde aquí", self)
        self.retrack_action.setToolTip("Volver a seguir al jugador seleccionado desde este fotograma "
                                       "(también: arrastra el círculo a su sitio)")
        self.retrack_action.triggered.connect(lambda: [self.view.retrack_from_here(t) for t in self.view.selected_tracks()])
        for action in (self.undo_action, self.redo_action, self.delete_action):
            self.edit_bar.addAction(action)
        self.undo_stack.canUndoChanged.connect(self.undo_action.setEnabled)
        self.undo_stack.canRedoChanged.connect(self.redo_action.setEnabled)
        self.undo_action.setEnabled(False)
        self.redo_action.setEnabled(False)

    def _dock(self, title, widget, area, name):
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        dock.setTitleBarWidget(DockTitleBar(dock))
        self.addDockWidget(area, dock)
        return dock

    def _build_docks(self):
        self.panel = DashboardPanel()
        self.dashboard_scroll = FittingScrollArea(self.panel)
        self.dashboard_scroll.set_fit_enabled(self.app_settings.get("dashboard_fit"))
        self.event_list = EventListWidget(self.events)
        self.drawing_list = DrawingListWidget(self.view, self.events, self.player.frame_time)
        self.work_panel = WorkPanel(self.dashboard_scroll, self.event_list, self.tool_grid, self.style_panel,
                                    [self.clear_frame_action, self.end_track_action, self.retrack_action],
                                    self.drawing_list)
        self.work_panel.modeChanged.connect(self.set_mode)
        self.work_dock = self._dock("Estadísticas y dibujo", self.work_panel, Qt.RightDockWidgetArea, "work")
        # A side panel: docked above or below the video it would eat the video's height and make the
        # window taller than small screens (then it cannot be maximized).
        self.work_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.work_panel.set_event_count(0)
        self.work_panel.editingFinished.connect(self.finish_editing)

        self.matrix = MatrixWidget(self.events, lambda: self.dashboard)
        self.matrix_dock = self._dock("Matriz de eventos", self.matrix, Qt.BottomDockWidgetArea, "matrix")
        self.playlist = PlaylistWidget(self.events, lambda: self.player.path, self.app_settings,
                                       self._export_options, DrawingSource(self))
        self.playlist_dock = self._dock("Lista de reproducción", self.playlist, Qt.BottomDockWidgetArea, "playlist")
        self.tabifyDockWidget(self.matrix_dock, self.playlist_dock)
        self.matrix_dock.raise_()
        self.resizeDocks([self.work_dock], [380], Qt.Horizontal)
        self.resizeDocks([self.matrix_dock], [220], Qt.Vertical)

    def _build_menu(self):
        def action(text, slot, shortcut=None):
            a = QAction(text, self)
            if shortcut is not None:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(slot)
            return a

        self.library_action = action("&Biblioteca de vídeos…", self.open_video_library, "Ctrl+L")
        self.open_action = action("&Abrir vídeo…", self.open_dialog, QKeySequence.Open)
        self.save_action = action("&Guardar análisis", self.save_analysis, QKeySequence.Save)
        self.save_as_action = action("Guardar análisis &como…", lambda: self.save_analysis(ask=True), "Ctrl+Shift+S")
        self.import_action = action("&Importar análisis…", self.import_dialog, "Ctrl+I")
        quit_action = action("&Salir", self.close, QKeySequence.Quit)
        settings_action = action("&Preferencias…", self.open_settings, "Ctrl+,")
        self.save_image_action = action("Guardar &imagen con los dibujos (PNG)…", self.save_image, "Ctrl+Shift+P")
        self.exit_focus_action = action("Volver al vídeo completo", self.exit_focus)
        self.exit_focus_action.setEnabled(False)
        self.clear_calibration_action = action("Quitar calibración", lambda: self.view.set_calibration(None))

        menu = self.menuBar().addMenu("&Archivo")
        menu.addAction(self.library_action)
        menu.addAction(self.open_action)
        menu.addSeparator()
        for a in (self.save_action, self.save_as_action, self.import_action):
            menu.addAction(a)
        menu.addAction(self.save_image_action)
        menu.addSeparator()
        menu.addAction(settings_action)
        menu.addSeparator()
        menu.addAction(quit_action)

        menu = self.menuBar().addMenu("&Editar")
        for a in (self.undo_action, self.redo_action, self.delete_action, self.clear_frame_action):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(self.clear_calibration_action)

        menu = self.menuBar().addMenu("&Tablero")
        menu.addAction(action("&Gestionar tableros…", self.open_dashboard_manager, "Ctrl+Shift+E"))
        menu.addAction(action("&Editar tablero actual…", lambda: self.open_editor(), "Ctrl+E"))
        self.switch_menu = menu.addMenu("&Cambiar de tablero")
        self.switch_menu.aboutToShow.connect(self._fill_switch_menu)
        menu.addSeparator()
        self.store_dashboard_action = action("Guardar tablero actual en la biblioteca", self.store_current_dashboard)
        menu.addAction(self.store_dashboard_action)

        menu = self.menuBar().addMenu("A&nálisis")
        menu.addAction(action("&Estadísticas e informes…", self.open_stats, "Ctrl+G"))
        menu.addAction(action("&Descriptores usados…", self.open_descriptor_manager))
        menu.addSeparator()
        menu.addAction(action("Exportar informe &PDF…", lambda: self.stats().export_pdf()))
        menu.addAction(action("Exportar eventos &CSV…", lambda: self.stats().export_csv()))
        menu.addAction(action("Exportar informe E&xcel…", lambda: self.stats().export_excel()))

        menu = self.menuBar().addMenu("&Ver")
        self.stats_mode_action = action("Modo &estadísticas", lambda: self.set_mode(STATS))
        self.draw_mode_action = action("Modo &dibujo", lambda: self.set_mode(DRAW))
        mode_group = QActionGroup(self)
        for a in (self.stats_mode_action, self.draw_mode_action):
            a.setCheckable(True)
            mode_group.addAction(a)
            menu.addAction(a)
        self.stats_mode_action.setChecked(True)
        menu.addSeparator()
        self.fit_dashboard_action = action("Ajustar el tablero al panel", self._toggle_dashboard_fit)
        self.fit_dashboard_action.setCheckable(True)
        self.fit_dashboard_action.setChecked(self.app_settings.get("dashboard_fit"))
        self.fit_dashboard_action.setToolTip("Escala el tablero al tamaño de su panel (si no, se ve a su tamaño original)")
        menu.addAction(self.fit_dashboard_action)
        self.video_window_action = action("Vídeo en ventana aparte", self.toggle_video_window, "Ctrl+Shift+V")
        self.video_window_action.setCheckable(True)
        menu.addAction(self.video_window_action)
        menu.addAction(action("Pantalla completa", self.toggle_fullscreen))
        menu.addAction(action("Acoplar todos los paneles", self.dock_all_panels))
        menu.addSeparator()
        menu.addAction(self.exit_focus_action)
        menu.addSeparator()
        for dock in (self.work_dock, self.matrix_dock, self.playlist_dock):
            menu.addAction(dock.toggleViewAction())

    def _key_action(self, key, callback, text=""):
        """Keyboard-only action; being a QAction it can also be added to the video window."""
        action = QAction(text or str(key), self)
        action.setShortcut(QKeySequence(key))
        # triggered() passes a "checked" flag; callbacks (e.g. lambdas with default args) must not get it.
        action.triggered.connect(lambda _checked=False: callback())
        self.addAction(action)
        if self.video_window is not None:
            self.video_window.addAction(action)
        return action

    def _build_shortcuts(self):
        self._key_action(Qt.Key_Space, self.player.toggle)
        self._key_action(Qt.Key_Left, lambda: self.player.step_frames(-1))
        self._key_action(Qt.Key_Right, lambda: self.player.step_frames(1))
        self._key_action("Ctrl+Up", lambda: self.set_volume(self.player.volume() + 0.1))
        self._key_action("Ctrl+Down", lambda: self.set_volume(self.player.volume() - 0.1))
        self._key_action("Ctrl+M", lambda: self.set_muted(not self.player.is_muted()))
        self._key_action("Shift+Left", lambda: self.seek_relative(-1))
        self._key_action("Shift+Right", lambda: self.seek_relative(1))
        self._key_action("F11", self.toggle_fullscreen, "Pantalla completa")
        self.escape_action = self._key_action(Qt.Key_Escape, self.finish_editing, "Terminar de editar el evento")
        self.escape_action.setEnabled(False)
        self._rebuild_mode_shortcut()
        self._rebuild_voice_shortcut()

    def _connect(self):
        p = self.player
        p.playbackStateChanged.connect(self._on_state_changed)
        p.positionChanged.connect(self._on_position_changed)
        p.durationChanged.connect(self._on_duration_changed)
        p.mediaStatusChanged.connect(self._on_media_status)
        p.errorOccurred.connect(lambda msg: self.statusBar().showMessage(f"Error: {msg}", 8000))
        p.clipStarted.connect(self.playlist.highlight)
        p.playlistFinished.connect(lambda: self.statusBar().showMessage("Fin de la lista de reproducción", 4000))

        self.view.annotationsChanged.connect(self._on_annotations_changed)
        # Player tracks follow every displayed frame (the sink may emit from the render thread;
        # a bound method on this QObject makes the call queued onto the GUI thread).
        self.view.video_item.videoSink().videoFrameChanged.connect(self._on_video_frame)
        self.tracker.message.connect(lambda text: self.statusBar().showMessage(text, 10000))
        self.tracker.activityChanged.connect(self._update_tracking_label)
        self.view.frameRequested.connect(self.player.go_to_frame)
        self.view.styleTargetChanged.connect(self.style_panel.show_target)
        self.view.toolStylesChanged.connect(self._save_tool_styles)
        self.view.drawRequested.connect(self._pause_to_draw)
        self.view.toolRequested.connect(self._select_tool)
        self.view.frame_ms_provider = lambda: self.player.frame_ms
        self.view.event_end_provider = self._event_end_at
        self.view.annotationsChanged.connect(self._update_timeline_markers)
        self.events.eventsChanged.connect(self._update_timeline_markers)
        self.view.calibrationChanged.connect(self._update_calibration_label)
        self.view.scene().selectionChanged.connect(self._update_edit_actions)
        self.undo_stack.cleanChanged.connect(self._update_title)

        self.panel.eventRequested.connect(self.tag)
        self.panel.cancelRecordingRequested.connect(self.events.cancel_recording)
        self.events.recordingChanged.connect(self._show_recordings)
        self.event_list.detailsRequested.connect(self.edit_events_details)
        self.drawing_list.editRequested.connect(self.go_to_drawing)
        self.event_list.exportRequested.connect(self.export_events)
        self.panel.qualifierChosen.connect(self._on_qualifier)
        self.panel.locationChosen.connect(self._on_location)

        self.events.eventTagged.connect(self._select_tagged)
        self.events.eventsChanged.connect(self._show_selected_event)
        self.event_list.eventSelected.connect(self._on_event_selected)
        self.event_list.eventActivated.connect(self.activate_event)
        self.event_list.focusRequested.connect(self.focus_event)
        self.player.focusChanged.connect(self._on_focus_changed)
        self.event_list.playRequested.connect(lambda ids: self.show_playlist("Selección de eventos", ids, play=True))
        self.event_list.deleteRequested.connect(self.events.remove)
        self.event_list.setStartRequested.connect(lambda i: self._set_event_bound(i, start=True))
        self.event_list.setEndRequested.connect(lambda i: self._set_event_bound(i, start=False))

        self.matrix.playlistRequested.connect(self.show_playlist)
        self.events.eventsChanged.connect(lambda: self.work_panel.set_event_count(len(self.events.events())))
        self.playlist.detailsRequested.connect(self.edit_events_details)
        self.playlist.setStartRequested.connect(lambda i: self._set_event_bound(i, start=True))
        self.playlist.setEndRequested.connect(lambda i: self._set_event_bound(i, start=False))
        self.playlist.eventActivated.connect(self.activate_event)
        self.playlist.tree.currentItemChanged.connect(lambda *_: self._update_edit_actions())
        self.matrix.table.currentCellChanged.connect(lambda *_: self._update_edit_actions())
        self.playlist.playRequested.connect(self.player.play_clips)
        self.playlist.stopRequested.connect(self._stop_playlist)
        self.playlist.before_spin.valueChanged.connect(lambda _: self._mark_extra_dirty())
        self.playlist.after_spin.valueChanged.connect(lambda _: self._mark_extra_dirty())

    # --- dashboard ----------------------------------------------------------

    def _migrate_settings(self):
        """One-off changes of defaults for settings that older versions saved."""
        q = self.app_settings.qsettings
        if not q.value("migrations/pause_on_tag_default", False, bool):
            # Pausing when an event button is pressed became the default behaviour.
            self.app_settings.set("pause_on_tag", True)
            q.setValue("migrations/pause_on_tag_default", True)
            q.sync()

    def _initial_dashboard(self):
        """Default dashboard from the settings, else the library's rugby one, else the built-in."""
        candidates = [self.dashboards.path_for(self.app_settings.get("default_dashboard")),
                      self.dashboards.find(default_dashboard().name)]
        candidates += [e.path for e in self.dashboards.entries() if not e.error]
        for path in candidates:
            if path:
                try:
                    return self.dashboards.load(path), path
                except (OSError, DashboardError, ValueError, TypeError):
                    continue
        return default_dashboard(), None

    def set_dashboard(self, dashboard, path=None, mark_dirty=True):
        self.dashboard = dashboard
        self.dashboard_path = Path(path) if path else None
        self.panel.set_dashboard(dashboard)
        for element_id in list(self.events.recordings()):
            if dashboard.element(element_id) is None:
                self.events.cancel_recording(element_id)
        self._show_recordings()
        suffix = "" if self.dashboard_path else " (no está en la biblioteca)"
        self.work_panel.set_dashboard_name(f"Tablero: {dashboard.name}{suffix}")
        self._rebuild_hotkeys()
        self._show_selected_event()
        self.matrix.refresh()
        if self.dashboard_manager is not None:
            self.dashboard_manager.refresh()
        if mark_dirty and self.player.has_media():
            self._mark_extra_dirty()

    def _rebuild_hotkeys(self):
        for action in self._hotkeys:
            action.setEnabled(False)
            self.removeAction(action)
            if self.video_window is not None:
                self.video_window.removeAction(action)
            action.deleteLater()
        self._hotkeys = []
        reserved = reserved_keys(self.mode_key())
        skipped = []
        for key, callback, description in self.panel.hotkey_bindings():
            if key in reserved or key.startswith(("Ctrl+", "Alt+")):
                skipped.append(f"{key} ({description})")
                continue
            action = self._key_action(key, callback, description)
            action.setEnabled(self.mode == STATS)  # the dashboard's keys only work in stats mode
            self._hotkeys.append(action)
        if skipped:
            self.statusBar().showMessage("Teclas del tablero ignoradas por estar reservadas: " + ", ".join(skipped), 10000)

    def open_editor(self, path=None):
        """Edit a library dashboard (`path`) or, by default, the one in use."""
        if path is not None:
            try:
                dashboard = self.dashboards.load(path)
            except (OSError, DashboardError, ValueError, TypeError) as exc:
                QMessageBox.warning(self, "Editar tablero", str(exc))
                return
            tracks_current = self.dashboard_path is not None and Path(path) == self.dashboard_path
        else:
            dashboard, path = self.dashboard, self.dashboard_path
            tracks_current = True
        if self.editor is not None:
            same = self.editor.path is not None and path is not None and Path(self.editor.path) == Path(path)
            if not same and not self.editor.close():
                return
        if self.editor is None:
            self.editor = DashboardEditor(dashboard, path, self.dashboards, reserved_keys(self.mode_key()), self)
            self.editor.setWindowFlag(Qt.Window)
            self.editor.setAttribute(Qt.WA_DeleteOnClose)
            self.editor.applied.connect(self.set_dashboard)
            self.editor.saved.connect(self._on_dashboard_saved)
            self.editor.destroyed.connect(lambda: setattr(self, "editor", None))
        self._editor_tracks_current = tracks_current
        self.editor.show()
        self.editor.raise_()
        self.editor.activateWindow()

    def _on_dashboard_saved(self, path):
        if (self.dashboard_path and Path(path) == self.dashboard_path) or getattr(self, "_editor_tracks_current", False):
            # Keep the analysis view in sync with the dashboard being edited.
            self.set_dashboard(self.dashboards.load(path), path)
            self.statusBar().showMessage("Tablero actualizado en la vista de análisis", 4000)
        if self.dashboard_manager is not None:
            self.dashboard_manager.refresh()

    def open_dashboard_manager(self):
        if self.dashboard_manager is None:
            self.dashboard_manager = DashboardManager(self.dashboards, self.app_settings,
                                                      lambda: self.dashboard_path, self)
            self.dashboard_manager.useRequested.connect(self.set_dashboard)
            self.dashboard_manager.editRequested.connect(self.open_editor)
        self.dashboard_manager.refresh()
        self.dashboard_manager.show()
        self.dashboard_manager.raise_()
        self.dashboard_manager.activateWindow()

    def _fill_switch_menu(self):
        self.switch_menu.clear()
        group = QActionGroup(self.switch_menu)
        for entry in self.dashboards.entries():
            if entry.error:
                continue
            action = QAction(entry.name, self.switch_menu)
            action.setCheckable(True)
            action.setChecked(self.dashboard_path is not None and entry.path == self.dashboard_path)
            action.triggered.connect(lambda _=False, p=entry.path: self.set_dashboard(self.dashboards.load(p), p))
            group.addAction(action)
            self.switch_menu.addAction(action)

    def store_current_dashboard(self):
        """Add the dashboard in use (e.g. one that came inside an analysis file) to the library."""
        dashboard = self.dashboard.copy()
        dashboard.name = self.dashboards.unique_name(dashboard.name)
        try:
            path = self.dashboards.save(dashboard)
        except OSError as exc:
            QMessageBox.critical(self, "Guardar tablero", str(exc))
            return
        self.set_dashboard(dashboard, path, mark_dirty=False)
        self.statusBar().showMessage(f"Tablero guardado en la biblioteca como «{dashboard.name}»", 5000)

    # --- libraries and settings ---------------------------------------------

    def _open_libraries(self):
        data_dir = self.app_settings.data_dir
        self._data_dir = data_dir
        self.dashboards = DashboardLibrary(data_dir / "dashboards")
        try:
            self.dashboards.ensure()
        except OSError as exc:
            QMessageBox.warning(self, "Carpeta de datos", f"No se pudo usar {data_dir}:\n{exc}")
        try:
            self.videos = VideoLibrary(data_dir, self.app_settings.get("ffmpeg_path"))
        except LibraryError as exc:
            broken = data_dir / "videos.json"
            broken.replace(broken.with_suffix(".json.dañado"))
            QMessageBox.warning(self, "Biblioteca de vídeos",
                                f"{exc}\n\nSe ha apartado el archivo dañado y se empieza una biblioteca nueva.")
            self.videos = VideoLibrary(data_dir, self.app_settings.get("ffmpeg_path"))

    def _apply_settings(self):
        get = self.app_settings.get
        if self.app_settings.data_dir != self._data_dir:
            self._open_libraries()
        self.videos.ffmpeg_path = get("ffmpeg_path")
        self.view.default_style = Style(color=QColor(get("draw_color")), width=get("draw_width"),
                                        font_size=get("draw_font_size"), hold_ms=get("draw_hold_ms"))
        stored = self._load_json_setting("tool_styles") or {}
        self.view.set_tool_styles({tool: style_from_settings(data, self.view.default_style)
                                   for tool, data in stored.items()})
        self.play_mode_combo.setCurrentIndex(FREEZE_ON_PLAY if get("freeze_drawings") else HIDE_ON_PLAY)
        if not self.player.has_media():
            self._apply_default_speed()
        minutes = get("autosave_minutes")
        if minutes > 0:
            self.autosave_timer.start(minutes * 60_000)
        else:
            self.autosave_timer.stop()

    def _apply_default_speed(self):
        speed = self.app_settings.get("default_speed")
        index = self.speed_combo.findData(speed)
        self.speed_combo.setCurrentIndex(index if index >= 0 else SPEEDS.index(1.0))
        self.player.set_rate(self.speed_combo.currentData())

    def _export_options(self) -> dict:
        get = self.app_settings.get
        return {"ffmpeg_path": get("ffmpeg_path"), "crf": get("video_crf"), "preset": get("video_preset")}

    def open_settings(self):
        dialog = SettingsDialog(self.app_settings, self.dashboards, self, mode_key_problem=self._mode_key_problem)
        if dialog.exec():
            self._apply_settings()
            self._rebuild_mode_shortcut()
            self._rebuild_voice_shortcut()
            self._rebuild_hotkeys()
            self.statusBar().showMessage("Preferencias guardadas", 4000)

    def open_video_library(self):
        dialog = VideoLibraryDialog(self.videos, lambda: self.player.path, self)
        dialog.openRequested.connect(self.open_file)
        dialog.exec()

    # --- window size and sound -----------------------------------------------

    def showEvent(self, event):
        if self._initial_geometry_pending:
            self._initial_geometry_pending = False
            self._restore_geometry()
        super().showEvent(event)

    def _restore_geometry(self):
        """Last size/position/layout if saved; otherwise fit the screen (maximized on small screens)."""
        if self.app_settings.get("video_detached"):
            QTimer.singleShot(0, self.detach_video)
        geometry = self.app_settings.get("window_geometry")
        state = self.app_settings.get("window_state")
        if geometry and self.restoreGeometry(QByteArray.fromBase64(geometry.encode())):
            if state:
                self.restoreState(QByteArray.fromBase64(state.encode()))
                self._keep_work_dock_at_side()
            return
        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else None
        if available is None:
            self.resize(1500, 920)
            return
        width, height = min(1500, available.width()), min(920, available.height())
        self.resize(width, height)
        self.move(available.left() + (available.width() - width) // 2, available.top() + (available.height() - height) // 2)
        if available.width() < 1500 or available.height() < 920:
            self.setWindowState(self.windowState() | Qt.WindowMaximized)

    def _keep_work_dock_at_side(self):
        """Layouts saved before the side panel was restricted may have it above or below the video."""
        if not self.work_dock.isFloating() and \
                self.dockWidgetArea(self.work_dock) not in (Qt.LeftDockWidgetArea, Qt.RightDockWidgetArea):
            self.addDockWidget(Qt.RightDockWidgetArea, self.work_dock)
            self.resizeDocks([self.work_dock], [380], Qt.Horizontal)

    # --- video in its own window ------------------------------------------------

    def toggle_video_window(self):
        self.attach_video() if self.video_window is not None else self.detach_video()

    def detach_video(self):
        """Move the video (with its controls) to a separate window, e.g. on another monitor."""
        if self.video_window is not None:
            return
        window = VideoWindow(f"CoachView — vídeo{' · ' + self.player.path.name if self.player.path else ''}")
        self.central_layout.removeWidget(self.video_panel)
        window.set_panel(self.video_panel)
        # Every keyboard shortcut of this window must also work while the video window has the focus.
        window.addActions(self._window_actions())
        window.closed.connect(lambda: self.attach_video(from_close=True))
        geometry = self.app_settings.get("video_window_geometry")
        if not (geometry and window.restoreGeometry(QByteArray.fromBase64(geometry.encode()))):
            window.resize(1280, 760)
        self.video_window = window
        self.video_placeholder.show()
        window.show()
        window.raise_()
        window.activateWindow()
        self._update_video_window_controls()

    def attach_video(self, from_close=False):
        window = self.video_window
        if window is None:
            return
        self._save_video_window_geometry()
        self.video_window = None
        panel = window.take_panel()
        for action in window.actions():
            window.removeAction(action)
        if not from_close:
            window.close_quietly()
        window.deleteLater()
        self.video_placeholder.hide()
        self.central_layout.insertWidget(0, panel)
        panel.show()
        self._update_video_window_controls()
        self.activateWindow()

    def _save_video_window_geometry(self):
        if self.video_window is not None:
            self.app_settings.update({"video_window_geometry": bytes(self.video_window.saveGeometry().toBase64()).decode()})

    def _window_actions(self):
        """Actions with shortcuts that belong to this window (not to the editor or other windows)."""
        result = []
        for action in self.findChildren(QAction):
            parent = action.parent()
            if action.shortcuts() and isinstance(parent, QWidget) and parent.window() is self:
                result.append(action)
        return result

    def _update_video_window_controls(self):
        detached = self.video_window is not None
        self.video_window_action.setChecked(detached)
        self.detach_btn.setText("⇲" if detached else "⧉")
        self.detach_btn.setToolTip("Traer el vídeo a la ventana principal" if detached
                                   else "Vídeo en ventana aparte (Ctrl+Shift+V) · F11: pantalla completa")

    def _toggle_dashboard_fit(self):
        enabled = self.fit_dashboard_action.isChecked()
        self.app_settings.update({"dashboard_fit": enabled})
        self.dashboard_scroll.set_fit_enabled(enabled)

    def toggle_fullscreen(self):
        """F11: full screen for the window that shows the video."""
        window = self.video_window or self
        window.showNormal() if window.isFullScreen() else window.showFullScreen()

    def dock_all_panels(self):
        for dock in self.findChildren(QDockWidget):
            dock.setFloating(False)
            dock.show()

    def set_volume(self, volume: float):
        volume = round(min(1.0, max(0.0, volume)), 2)
        self.player.set_volume(volume)
        if volume > 0 and self.player.is_muted():
            self.set_muted(False)
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(round(volume * 100))
        self.volume_slider.blockSignals(False)
        self._update_sound_controls()
        self.app_settings.set("volume", volume)

    def set_muted(self, muted: bool):
        self.player.set_muted(muted)
        self.mute_btn.blockSignals(True)
        self.mute_btn.setChecked(muted)
        self.mute_btn.blockSignals(False)
        self._update_sound_controls()
        self.app_settings.set("muted", muted)

    def _update_sound_controls(self):
        muted = self.player.is_muted() or self.player.volume() == 0
        self.mute_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaVolumeMuted if muted else QStyle.SP_MediaVolume))
        percent = round(self.player.volume() * 100)
        state = "silenciado" if self.player.is_muted() else f"volumen {percent} %"
        self.mute_btn.setToolTip(f"Sonido: {state} · clic o Ctrl+M para silenciar")
        self.volume_slider.setToolTip(f"Volumen {percent} % · Ctrl+↑ / Ctrl+↓")

    def restore_session(self):
        """Reopen the last video if the user asked for it."""
        last = self.app_settings.get("last_video")
        if self.app_settings.get("reopen_last_video") and last and Path(last).exists():
            self.open_file(last)

    def seek_relative(self, direction):
        if self.player.has_media():
            step = round(self.app_settings.get("seek_step_s") * 1000)
            self.player.seek(max(0, self.player.position() + direction * step))

    def _autosave(self):
        if self.player.path is not None and self.is_dirty():
            if self.save_analysis():
                self.statusBar().showMessage("Análisis guardado automáticamente", 4000)

    # --- tagging ------------------------------------------------------------

    def tag(self, element, position=None):
        if not self.player.has_media():
            self.statusBar().showMessage("Abre un vídeo antes de etiquetar eventos", 4000)
            return
        position = self.player.position() if position is None else position
        if element.type == EVENT_TOGGLE and not self.events.is_recording(element.id):
            closed = self.events.start_recording(element, position)
            self.statusBar().showMessage(f"Grabando «{element.label}» desde {format_time(position)}… "
                                         "pulsa de nuevo para terminar", 4000)
            for event in closed:  # recordings ended because they share the exclusive group
                self._ask_descriptors(event)
            return
        if self.app_settings.get("pause_on_tag") and self.player.is_playing():
            self.player.pause()
        # Tag + descriptors form a single undo step.
        self.undo_stack.beginMacro(f"Etiquetar «{element.label}»")
        try:
            if element.type == EVENT_TOGGLE:
                event = self.events.stop_recording(element.id, position)
            else:
                event = self.events.tag(element, position)
                self.panel.flash(element.id)
            self.statusBar().showMessage(f"Etiquetado «{event.category}» en {format_time(event.start_ms)}", 4000)
            self._ask_descriptors(event)
        finally:
            self.undo_stack.endMacro()

    def _ask_descriptors(self, event):
        if self.app_settings.get("ask_descriptors") and needs_dialog(self.dashboard, event):
            self.edit_event_details(event.id)

    def edit_event_details(self, event_id):
        self.edit_events_details([event_id])

    def edit_events_details(self, event_ids):
        """Edit, add or remove descriptors of one or several events (one undo step)."""
        events = [e for e in (self.events.event(i) for i in event_ids) if e is not None]
        if not events:
            return
        ids = {e.id for e in events}
        others = [e.location for e in self.events.events() if e.location and e.id not in ids]
        listening = self.voice_session
        if listening:  # the dialog takes the microphone, with its own phrases, and gives it back
            self._voice_in_dialog = True
            self.voice.stop()
        # Over the separate video window, if so configured: closing the dialog then returns to the
        # video (the window manager raises the dialog's parent), not to the main window.
        video_front = (self.video_window is not None and self.video_window.isVisible()
                       and self.app_settings.get("keep_video_front"))
        parent = self.video_window if video_front else self
        dialog = DescriptorDialog(self.dashboard, events, self.app_settings.get("descriptor_autoclose"), others,
                                  self.events.qualifier_usage(), parent, voice=self._voice(),
                                  voice_key=self.voice_key(), listen=listening)
        try:
            accepted = dialog.exec()
        finally:
            self._voice_in_dialog = False
            if video_front and self.video_window is not None:
                self.video_window.raise_()
                self.video_window.activateWindow()
            if self.voice_session:
                self._listen_for_events()
        if dialog.single and dialog.auto_close.isChecked() != self.app_settings.get("descriptor_autoclose"):
            self.app_settings.update({"descriptor_autoclose": dialog.auto_close.isChecked()})
        if accepted:
            locations = {events[0].id: dialog.location} if dialog.single else None
            text = (f"Descriptores de «{events[0].category}»" if dialog.single
                    else f"Descriptores de {len(events)} eventos")
            changed = self.events.update_qualifiers(dialog.result_qualifiers(), text, locations)
            if not dialog.single:
                self.statusBar().showMessage(f"Descriptores actualizados en {changed} eventos", 5000)

    def open_descriptor_manager(self):
        dialog = DescriptorManager(self.events, lambda: self.dashboard, self)
        dialog.dashboardRenamed.connect(self._rename_in_dashboard)
        dialog.exec()

    def _rename_in_dashboard(self, name, value, new_name, new_value):
        """Keep the dashboard in step with a rename done in the events."""
        dashboard = self.dashboard.copy()
        changed = False
        for element in dashboard.descriptors():
            if element.label != name:
                continue
            if value is None:
                element.label = new_name
                changed = True
            else:
                for option in element.options:
                    if option.label == value:
                        option.label = new_value
                        changed = True
                if changed and len({o.label for o in element.options}) < len(element.options):
                    # merged into an existing option: drop the duplicate
                    seen, unique = set(), []
                    for option in element.options:
                        if option.label not in seen:
                            seen.add(option.label)
                            unique.append(option)
                    element.options = unique
        if not changed:
            return
        self.set_dashboard(dashboard, self.dashboard_path)
        if self.dashboard_path is not None:
            try:
                self.dashboards.save(dashboard, self.dashboard_path)
            except OSError as exc:
                QMessageBox.warning(self, "Tablero", f"No se pudo guardar el tablero: {exc}")

    def _on_video_frame(self, frame):
        start_us = frame.startTime()
        position = start_us // 1000 if start_us >= 0 else self.player.position()
        if not self.player.is_playing():
            return  # paused: everything follows the position's frame (set_current_frame)
        index = self.player.frame_at(position)
        self.view.update_tracks(index)
        self.tracker.on_frame(index)

    def _update_tracking_label(self):
        active = self.tracker.active()
        if not active:
            self.tracking_label.setText("")
            return
        # How far the slowest running track has been computed, so the user knows how far playback can go.
        ready = min(self.player.frame_time(t.last_known_frame()) for t in active)
        noun = "jugador" if len(active) == 1 else "jugadores"
        self.tracking_label.setText(f"⦿ Siguiendo {len(active)} {noun}… calculado hasta {format_time(ready)}")

    def _show_recordings(self):
        recordings = self.events.recordings()
        position = self.player.position()
        self.panel.show_recordings(recordings, position)
        if recordings:
            names = []
            for element_id, start in recordings.items():
                element = self.dashboard.element(element_id)
                label = element.label if element else "?"
                names.append(f"{label} {format_time(max(0, position - start))}")
            self.recording_label.setText("⏺ " + " · ".join(names))
        else:
            self.recording_label.setText("")

    def _select_tagged(self, event_id):
        """A new event is selected (Delete, undo, descriptor hotkeys) but not edited: the
        dashboard keeps showing only the event buttons."""
        self._selecting_tagged = True
        try:
            self.event_list.select_event(event_id)
        finally:
            self._selecting_tagged = False

    def finish_editing(self):
        """Back to analysing: deselect the event, the dashboard shows only the event buttons."""
        self.event_list.tree.clearSelection()
        self._on_event_selected(None)

    def _on_event_selected(self, event_id):
        self.selected_event_id = event_id
        self._editing_event = event_id is not None and not self._selecting_tagged
        self._show_selected_event()
        self._update_edit_actions()

    def _show_selected_event(self):
        event = self.events.event(self.selected_event_id) if self.selected_event_id else None
        others = [e.location for e in self.events.events() if e.location and e is not event]
        self.panel.show_event(event, others, editing=self._editing_event)
        editing = event is not None and self._editing_event
        self.work_panel.set_editing(f"✏️ Editando <b>{event.category}</b> · {format_time(event.start_ms)}"
                                    if editing else None)
        # Esc ends the editing; only then, so it still reaches the drawing tools otherwise.
        self.escape_action.setEnabled(editing)

    def _on_qualifier(self, name, value):
        if self.selected_event_id:
            self.events.set_qualifier(self.selected_event_id, name, value)

    def _on_location(self, x, y):
        if self.selected_event_id:
            self.events.set_location(self.selected_event_id, (round(x, 4), round(y, 4)))

    def activate_event(self, event_id):
        """Double-click in the event list: events with a duration are shown on their own."""
        event = self.events.event(event_id)
        if event is not None and event.kind == DURATION:
            self.focus_event(event_id)
        else:
            self.jump_to_event(event_id)

    def focus_event(self, event_id):
        """Show only this event: the timeline, seeking and playback stay inside it."""
        event = self.events.event(event_id)
        if event is None or not self.player.has_media():
            return
        if event.kind == DURATION:
            start, end = event.start_ms, event.end_ms
        else:
            start, end = self.events.clip_range(event)
        self.focused_event_id = event_id
        self.player.focus(start, end)

    def exit_focus(self):
        self.player.clear_focus()

    def _build_focus_bar(self):
        bar = QFrame()
        bar.setStyleSheet("QFrame#focus { background: #1c3d6e; border-radius: 6px; }"
                          "QFrame#focus QLabel, QFrame#focus QCheckBox { color: white; }")
        bar.setObjectName("focus")
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 4, 8, 4)
        self.focus_label = ElidedLabel()
        self.focus_loop = QCheckBox("Repetir")
        self.focus_loop.toggled.connect(lambda on: setattr(self.player, "loop_focus", on))
        save_image = QPushButton("📷 Imagen…")
        save_image.setToolTip("Guardar imagen (PNG) con los dibujos")
        save_image.clicked.connect(self.save_image)
        save_clip = QPushButton("💾 Clip…")
        save_clip.setToolTip("Exportar este evento a MP4 incluyendo los dibujos")
        save_clip.clicked.connect(lambda: self.focused_event_id and self.export_events([self.focused_event_id]))
        back = QPushButton("✕ Vídeo completo")
        back.setToolTip("Volver al vídeo completo")
        back.clicked.connect(self.exit_focus)
        row.addWidget(self.focus_label, 1)
        for w in (self.focus_loop, save_image, save_clip, back):
            w.setFocusPolicy(Qt.NoFocus)
            row.addWidget(w)
        bar.hide()
        self.focus_bar = bar
        self.focused_event_id = None
        return bar

    def _on_focus_changed(self, focus):
        if focus:
            event = self.events.event(self.focused_event_id)
            name = event.category if event else "Evento"
            self.focus_label.setText(f"🎬 Viendo solo «{name}»: {format_time(focus[0])} → {format_time(focus[1])}"
                                     f"  ({(focus[1] - focus[0]) / 1000:.1f} s)")
            self.seek_slider.setRange(focus[0], focus[1])
            self.focus_bar.show()
        else:
            self.focused_event_id = None
            self.seek_slider.setRange(0, self.player.duration())
            self.focus_bar.hide()
        self.exit_focus_action.setEnabled(bool(focus))
        self._on_position_changed(self.player.position())

    # --- PNG images -----------------------------------------------------------

    def _image_event(self):
        """Event whose drawings can be saved together: the one being shown, else the selected one."""
        return self.events.event(self.focused_event_id or self.selected_event_id or "")

    def save_image(self):
        if not self.player.has_media():
            return
        if self.player.is_playing():
            self.player.pause()
        frame = self.player.frame_at(self.player.position())
        event = self._image_event()
        event_frames = []
        if event is not None:
            start, end = self.events.clip_range(event)
            event_frames = [f for f in self.view.annotated_frames()
                            if start <= self.player.frame_time(f) <= end]
        stem = self.player.path.stem
        dialog = ImageExportDialog(self.player.path.parent, f"{stem} - {format_time(self.player.frame_time(frame)).replace(':', '-')}",
                                   event.category if event else None, len(event_frames), self)
        if not dialog.exec():
            return
        options = dialog.values()
        frames = event_frames if options["scope"] == EVENT_FRAMES else [frame]
        saved, failed = [], []
        for f in frames:
            if options["scope"] == EVENT_FRAMES:
                name = f"{stem} - {event.category} - {format_time(self.player.frame_time(f)).replace(':', '-')}.png"
                target = Path(options["target"]) / name
            else:
                target = Path(options["target"])
            image = self.view.render_overlay(f)
            if options["with_video"]:
                base = None
                if f == frame:
                    # The frame on screen is exactly what the user drew on.
                    shown = self.view.video_item.videoSink().videoFrame()
                    base = shown.toImage() if shown.isValid() else None
                    base = None if base is None or base.isNull() else base
                if base is None:
                    base = video_frame(self.player.path, self.player.frame_time(f), self.app_settings.get("ffmpeg_path"))
                if base is None:
                    failed.append(f"{target.name}: no se pudo leer el fotograma (¿falta ffmpeg?)")
                    continue
                image = compose(base, image)
            target.parent.mkdir(parents=True, exist_ok=True)
            if image.save(str(target), "PNG"):
                saved.append(str(target))
            else:
                failed.append(f"{target}: no se pudo escribir el archivo")
        if failed:
            QMessageBox.warning(self, "Guardar imagen", "\n".join(failed))
        if saved:
            where = saved[0] if len(saved) == 1 else f"{len(saved)} imágenes en {Path(saved[0]).parent}"
            self.statusBar().showMessage(f"Guardado: {where}", 8000)

    def go_to_drawing(self, item):
        """Show a drawing for editing: pause on its frame and select it."""
        if not self.view.is_registered(item) or not self.player.has_media():
            return
        ms = self.player.frame_time(item.frame)
        focus = self.player.focus_range()
        if focus and not focus[0] <= ms <= focus[1]:
            self.exit_focus()  # the drawing is outside the event being shown
        self.player.seek(ms)
        self.set_mode(DRAW)
        self._on_state_changed(QMediaPlayer.PausedState)
        self.view.set_current_frame(item.frame)
        self._select_tool("select")
        self.view.scene().clearSelection()
        item.setSelected(True)
        (self.video_window or self).activateWindow()
        self.statusBar().showMessage(f"{item.kind_label()} en {format_time(ms)}: muévelo, cambia su estilo "
                                     "o pulsa Supr para borrarlo", 6000)

    def jump_to_event(self, event_id):
        event = self.events.event(event_id)
        if event is not None:
            self.player.seek(event.timestamp_ms if event.kind == POINT else event.start_ms)

    def _set_event_bound(self, event_id, start):
        event = self.events.event(event_id)
        if event is None:
            return
        now = self.player.position()
        if start:
            self.events.set_times(event_id, now, max(now, event.end_ms))
        else:
            self.events.set_times(event_id, min(now, event.start_ms), now)

    def show_playlist(self, title, event_ids, play=False):
        self.playlist.set_playlist(title, event_ids)
        self.playlist_dock.show()
        self.playlist_dock.raise_()
        if play:
            self.playlist.play(0)

    def export_events(self, event_ids):
        self.show_playlist("Selección de eventos", event_ids)
        self.playlist.export()

    def _stop_playlist(self):
        self.player.stop_clips()
        self.player.pause()

    def delete_selection(self):
        if self.event_list.has_focus() and self.event_list.selected_ids():
            self.events.remove(self.event_list.selected_ids())
        elif self.drawing_list.has_focus() and self.drawing_list.selected_drawings():
            self.drawing_list.delete_selected()
        elif self.matrix.has_focus() and self.matrix.selected_cell():
            self.matrix.delete_selected()  # asks for confirmation
        elif self.playlist.has_focus() and self.playlist.selected_id():
            self.playlist.delete_selected()  # asks for confirmation
        else:
            self.view.delete_selected()

    def _on_annotations_changed(self):
        times = [(item.uid, self.player.frame_time(item.frame)) for item in self.view.all_annotations()]
        self.events.set_annotation_times(times)
        self._update_edit_actions()

    # --- statistics ---------------------------------------------------------

    def stats(self) -> StatsWindow:
        if self.stats_window is None:
            self.stats_window = StatsWindow(self.events, lambda: self.dashboard, lambda: self.player.path, self)
            self.stats_window.setWindowFlag(Qt.Window)
        return self.stats_window

    def open_stats(self):
        window = self.stats()
        window.show()
        window.raise_()
        window.activateWindow()

    # --- video --------------------------------------------------------------

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir vídeo", str(Path.home()), VIDEO_FILTER)
        if path:
            self.open_file(path)

    def open_file(self, path: str):
        if not self.confirm_discard():
            return
        self.tracker.stop_all()
        self.view.clear_all()
        self.events.clear()
        self.events.point_before_ms = self.app_settings.get("point_before_ms")
        self.events.point_after_ms = self.app_settings.get("point_after_ms")
        self.playlist.sync_margins()
        self.selected_event_id = None
        self._extra_dirty = False
        self.set_mode(STATS)  # a video always opens in stats mode
        self.player.open(path)
        self._apply_default_speed()
        try:
            self.video_entry = self.videos.add(path)
            self.videos.touch(self.video_entry.id)
        except (LibraryError, OSError) as exc:
            self.video_entry = None
            self.statusBar().showMessage(f"No se pudo añadir a la biblioteca: {exc}", 6000)
        self.app_settings.update({"last_video": str(self.player.path)})
        self.analysis_path = project_io.sidecar_path(self.player.path)
        self._sidecar_pending = self.analysis_path.exists()
        self._update_title()
        self._set_media_enabled(True)

    def _set_media_enabled(self, enabled: bool):
        for w in (self.play_btn, self.prev_frame_btn, self.next_frame_btn, self.seek_slider, self.speed_combo):
            w.setEnabled(enabled)
        for a in (self.save_action, self.save_as_action, self.import_action):
            a.setEnabled(enabled)

    def _on_state_changed(self, state):
        playing = state == QMediaPlayer.PlayingState
        icon = QStyle.SP_MediaPause if playing else QStyle.SP_MediaPlay
        self.play_btn.setIcon(self.style().standardIcon(icon))
        self.play_btn.setToolTip("Pausa (Espacio)" if playing else "Reproducir (Espacio)")
        # In drawing mode, the paused video is drawn on; playing it disables drawing until the next pause.
        self.view.set_drawing_enabled(self.mode == DRAW and not playing and self.player.has_media())
        if playing:
            freeze = self.play_mode_combo.currentData() == FREEZE_ON_PLAY
            self.view.set_freeze(self.view.current_frame() if freeze else None)
        else:
            self.view.set_freeze(None)
            self.view.set_current_frame(self.player.frame_at(self.player.position()))
        self._update_mode_label()
        self._update_edit_actions()

    def _on_position_changed(self, position: int):
        if not self._seeking:
            self.seek_slider.setValue(position)
        focus = self.player.focus_range()
        if focus:
            self.time_label.setText(f"{format_ms(position - focus[0])} / {format_ms(focus[1] - focus[0])}"
                                    f"  ({format_ms(position)})")
        else:
            self.time_label.setText(f"{format_ms(position)} / {format_ms(self.player.duration())}")
        frame = self.player.frame_at(position)
        self.frame_label.setText(f"Fotograma {frame}")
        if self.events.recordings():
            self._show_recordings()
        # While playing in "freeze" mode the paused frame's drawings stay on screen,
        # so we only track the frame when paused.
        if not self.player.is_playing():
            self.view.set_current_frame(frame)

    def _on_duration_changed(self, duration: int):
        if not self.player.focus_range():
            self.seek_slider.setRange(0, duration)
        self.seek_slider.setPageStep(max(1000, duration // 20))
        self.time_label.setText(f"{format_ms(self.player.position())} / {format_ms(duration)}")
        self.events.video_duration_ms = duration

    def _on_media_status(self, status):
        # Load the analysis file once the frame rate is known, so timestamps map to the right frames.
        if self._sidecar_pending and status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            self._sidecar_pending = False
            self.player._read_fps()
            self.import_analysis(self.analysis_path)

    def _on_seek_pressed(self):
        self._seeking = True
        self.player.stop_clips()

    def _on_seek_released(self):
        self._seeking = False
        self.player.set_position(self.seek_slider.value())

    # --- analysis files -----------------------------------------------------

    def save_analysis(self, ask=False) -> bool:
        if self.player.path is None:
            return False
        path = self.analysis_path
        if ask or path is None:
            chosen, _ = QFileDialog.getSaveFileName(self, "Guardar análisis", str(path or self.player.path),
                                                    ANALYSIS_FILTER)
            if not chosen:
                return False
            path = Path(chosen)
            if self._in_dashboard_library(path):
                QMessageBox.warning(self, "Guardar análisis",
                                    "Esa carpeta es la biblioteca de tableros. Guarda el análisis en otra "
                                    "carpeta (por defecto, junto al vídeo).")
                return False
        if self._in_dashboard_library(path):
            # Never overwrite a dashboard template with an analysis: fall back to the file next to the video.
            path = project_io.sidecar_path(self.player.path)
        document = project_io.export_document(self.view, self.player.path, self.player.fps,
                                              self.player.duration(), self.events, self.dashboard)
        try:
            project_io.save(path, document)
        except OSError as exc:
            QMessageBox.critical(self, "Error al guardar", f"No se pudo guardar {path}:\n{exc}")
            return False
        self.analysis_path = Path(path)
        self._extra_dirty = False
        self.undo_stack.setClean()
        self._update_title()
        self.statusBar().showMessage(
            f"Análisis guardado: {len(document['events'])} eventos y {len(document['annotations'])} dibujos "
            f"en {path}", 6000)
        return True

    def _in_dashboard_library(self, path) -> bool:
        return Path(path).resolve().parent == self.dashboards.directory.resolve()

    def import_dialog(self):
        if self.player.path is None or not self.confirm_discard():
            return
        start = self.analysis_path or self.player.path
        path, _ = QFileDialog.getOpenFileName(self, "Importar análisis", str(start), ANALYSIS_FILTER)
        if path:
            self.import_analysis(path)

    def import_analysis(self, path) -> bool:
        try:
            document = project_io.load(path)
            skipped = project_io.import_document(self.view, document, self.player.fps)
        except (OSError, project_io.FormatError) as exc:
            QMessageBox.warning(self, "No se pudo importar el análisis", f"{path}:\n{exc}")
            return False
        events, skipped_events = project_io.events_from_document(document)
        settings = document.get("settings") or {}
        self.events.point_before_ms = int(settings.get("point_before_ms", self.events.point_before_ms))
        self.events.point_after_ms = int(settings.get("point_after_ms", self.events.point_after_ms))
        self.playlist.sync_margins()
        self.selected_event_id = None
        self.events.replace_all(events)
        dashboard = project_io.dashboard_from_document(document)
        if dashboard is not None:
            library_path = self.dashboards.find(dashboard.name)
            if library_path is not None:
                library_copy = self.dashboards.load(library_path)
                if {e.id for e in dashboard.elements} <= {e.id for e in library_copy.elements}:
                    dashboard = library_copy  # same dashboard, possibly extended since: use the library version
                else:
                    library_path = None  # diverged: keep the analysis' own copy
            self.set_dashboard(dashboard, library_path, mark_dirty=False)
        self.analysis_path = Path(path)
        self.undo_stack.clear()
        self._extra_dirty = False
        self._update_title()
        message = (f"Cargados {len(events)} eventos y {len(self.view.all_annotations())} dibujos "
                   f"de {Path(path).name}")
        if skipped or skipped_events:
            message += f" ({skipped + skipped_events} elementos no válidos omitidos)"
        self.statusBar().showMessage(message, 8000)
        self._update_edit_actions()
        return True

    def is_dirty(self) -> bool:
        return self._extra_dirty or not self.undo_stack.isClean()

    def _mark_extra_dirty(self):
        self._extra_dirty = True
        self._update_title()

    def confirm_discard(self) -> bool:
        """Offer to save unsaved changes; False means the user cancelled."""
        if self.player.path is None or not self.is_dirty():
            return True
        answer = QMessageBox.question(
            self, "Cambios sin guardar",
            "El análisis (eventos y dibujos) tiene cambios sin guardar. ¿Quieres guardarlo?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.save_analysis()
        return answer == QMessageBox.Discard

    def closeEvent(self, event):
        self.set_voice_session(False)  # the microphone never stays open
        if self.editor is not None and not self.editor.close():
            event.ignore()
            return
        if self.confirm_discard():
            self.app_settings.update({
                "window_geometry": bytes(self.saveGeometry().toBase64()).decode(),
                "window_state": bytes(self.saveState().toBase64()).decode(),
                "video_detached": self.video_window is not None,
            })
            if self.video_window is not None:
                self._save_video_window_geometry()
                self.video_window.close_quietly()
            self.tracker.stop_all()
            self.tracker.wait_all()
            event.accept()
        else:
            event.ignore()

    # --- status -------------------------------------------------------------

    def _update_title(self, _clean=None):
        if self.player.path is None:
            self.setWindowTitle("CoachView")
            return
        dirty = " •" if self._extra_dirty or not (self.undo_stack.isClean() if _clean is None else _clean) else ""
        name = self.video_entry.title if self.video_entry else self.player.path.name
        self.setWindowTitle(f"CoachView — {name}{dirty}")

    def _update_calibration_label(self):
        mpp = self.view.calibration.meters_per_pixel
        self.calibration_label.setText(f"📏 Escala: 1 m = {1 / mpp:.1f} px" if mpp
                                       else "📏 Sin calibrar (medidas en px)")
        self.clear_calibration_action.setEnabled(bool(mpp))

    # --- drawing helpers ------------------------------------------------------

    def _pause_to_draw(self):
        """A click on the video that cannot draw: in drawing mode it pauses a playing video so the
        click can draw; in stats mode it plays or pauses."""
        if not self.player.has_media():
            return
        if self.mode == STATS:
            self.player.toggle()
        elif self.player.is_playing():
            self.player.pause()
            self._on_state_changed(QMediaPlayer.PausedState)

    def _select_tool(self, tool):
        self.tool_grid.set_tool(tool)
        self.view.set_tool(tool)

    def _choose_tool(self, tool):
        """A tool picked in the grid or with Mayús+letra: drawing needs drawing mode."""
        self.view.set_tool(tool)
        self.set_mode(DRAW)

    # --- modes: statistics / drawing -----------------------------------------

    def set_mode(self, mode):
        """Estadísticas (dashboard, events, its hotkeys) or Dibujo (tools, style, drawing on the video)."""
        if mode == DRAW and self.player.has_media() and self.player.is_playing():
            self.player.pause()  # entering drawing mode stops on the current frame, as in the web client
        self.mode = mode
        self.work_panel.set_mode(mode)
        (self.draw_mode_action if mode == DRAW else self.stats_mode_action).setChecked(True)
        for action in self._hotkeys:
            action.setEnabled(mode == STATS)
        self._on_state_changed(self.player.player.playbackState())

    def toggle_mode(self):
        self.set_mode(STATS if self.mode == DRAW else DRAW)

    def mode_key(self) -> str:
        return self.app_settings.get("mode_key") or "Tab"

    def _rebuild_mode_shortcut(self):
        if self.mode_action is not None:
            self.removeAction(self.mode_action)
            if self.video_window is not None:
                self.video_window.removeAction(self.mode_action)
            self.mode_action.deleteLater()
        self.mode_action = self._key_action(self.mode_key(), self.toggle_mode, "Cambiar entre estadísticas y dibujo")
        text = QKeySequence(self.mode_key()).toString(QKeySequence.NativeText)
        self.work_panel.switch.set_shortcut_hint(text)
        self.stats_mode_action.setText(f"Modo &estadísticas ({text}: alternar)")
        self.draw_mode_action.setText(f"Modo &dibujo ({text}: alternar)")
        self._update_mode_label()

    def _mode_key_problem(self, key: str):
        """Why `key` cannot switch modes (None if it can)."""
        others = reserved_keys("") - {"Tab"}
        if key in others:
            return f"{key} ya lo usa CoachView (reproducción, herramientas de dibujo o edición)."
        for hotkey, _callback, description in self.panel.hotkey_bindings():
            if QKeySequence(hotkey).toString() == key:
                return f"{key} ya es la tecla de «{description}» en el tablero actual."
        return None

    # --- voice: tagging and playback by voice -----------------------------------

    def _voice(self):
        if self.voice is None:
            self.voice = VoiceInput(self.app_settings, self)
            self.voice.final.connect(self._on_voice_final)
            self.voice.partial.connect(self._on_voice_partial)
            self.voice.error.connect(self._on_voice_error)
        return self.voice

    def voice_key(self) -> str:
        return self.app_settings.get("voice_key") or "F2"

    def _rebuild_voice_shortcut(self):
        if self.voice_action is not None:
            self.removeAction(self.voice_action)
            if self.video_window is not None:
                self.video_window.removeAction(self.voice_action)
            self.voice_action.deleteLater()
        self.voice_action = self._key_action(self.voice_key(), self.toggle_voice_session, "Dictado por voz")
        key = QKeySequence(self.voice_key()).toString(QKeySequence.NativeText)
        self.voice_btn.setToolTip(f"Dictado por voz ({key}): di un evento del tablero para etiquetarlo, "
                                  "«pausa» o «continuar» para el vídeo, «fin» para terminar una grabación, "
                                  "«deshacer» para quitar el último")

    def toggle_voice_session(self):
        self.set_voice_session(not self.voice_session)

    def set_voice_session(self, on):
        if on and not self.voice_session:
            voice = self._voice()
            if not voice.available():
                QMessageBox.information(self, "Dictado por voz", "Para usar la voz, instala el paquete «vosk» "
                                        "(pip install vosk) y reinicia CoachView.")
            elif not self.player.has_media():
                self.statusBar().showMessage("Abre un vídeo antes de usar la voz", 4000)
            elif voice.ensure_model(self):
                self.voice_session = True
                self._listen_for_events()
        elif not on and self.voice_session:
            self.voice_session = False
            if self.voice is not None and not self._voice_in_dialog:
                self.voice.stop()
            self.statusBar().showMessage("Dictado por voz desactivado", 3000)
        self.voice_btn.setChecked(self.voice_session)
        self._show_voice_status()

    def _listen_for_events(self):
        labels = [e.label for e in self.dashboard.event_buttons()]
        try:
            known, aliases = self.voice.vocabulary(labels)
            self.voice_interpreter = Interpreter([Target("Evento", labels)], known.__contains__,
                                                 PLAYER_COMMANDS, aliases)
            phrases = self.voice_interpreter.phrases(with_names=False)
            phrases += [f"fin {self.voice_interpreter._say(e.label)}" for e in self.dashboard.event_buttons()
                        if e.type == EVENT_TOGGLE]
            ok = self.voice.start(phrases)
        except Exception as exc:  # audio or model problems: just leave voice off
            self.voice_session = False
            QMessageBox.warning(self, "Dictado por voz", f"No se pudo iniciar el dictado:\n{exc}")
            ok = False
        if not ok:
            self.voice_session = False
        self._speech_start_ms = None
        self.voice_btn.setChecked(self.voice_session)
        self._show_voice_status()

    def _show_voice_status(self, text=None):
        self.voice_label.setVisible(self.voice_session)
        if self.voice_session:
            key = QKeySequence(self.voice_key()).toString(QKeySequence.NativeText)
            hint = "di un evento, «fin» para terminar la grabación" if self.events.recordings() \
                else "di un evento, «pausa» o «continuar»"
            self.voice_label.setText(text or f"● Escuchando: {hint}  ·  {key}: parar")

    def _voice_listening(self) -> bool:
        return self.voice_session and not self._voice_in_dialog and self.voice_interpreter is not None

    def _on_voice_partial(self, text):
        if not self._voice_listening():
            return
        if text and self._speech_start_ms is None:
            # The event happened when the user started speaking, not when the sentence ends.
            self._speech_start_ms = self.player.position()
        if text:
            self._show_voice_status(f"● «{text}»")

    def _on_voice_error(self, message):
        if self._voice_listening():
            self.voice_session = False
            self.voice_btn.setChecked(False)
            self._show_voice_status()
            self.statusBar().showMessage(message, 6000)

    def _on_voice_final(self, text):
        if not self._voice_listening():
            return
        start, self._speech_start_ms = self._speech_start_ms, None
        actions = self.voice_interpreter.interpret(text)
        if not actions:
            self._show_voice_status(f"● No he entendido «{text}»")
            return
        self._show_voice_status()
        if any(a.kind == STOP for a in actions):
            self._stop_recording_by_voice([a.value for a in actions if a.kind == CHOOSE], start)
            return
        for action in actions:
            if action.kind == PAUSE:
                self.player.pause()
            elif action.kind == PLAY:
                self.player.play()
            elif action.kind == UNDO:
                self.undo_stack.undo()
            elif action.kind == CHOOSE:
                element = next((e for e in self.dashboard.event_buttons() if e.label == action.value), None)
                if element is not None:
                    self._tag_by_voice(element, start)
                    self._show_voice_status()  # the hint mentions «fin» while recording
                return  # the dialog may have taken a while: later words are stale

    def _stop_recording_by_voice(self, labels, position):
        """"fin" ends the recording named ("fin posesión propia") or, with no name, the last one started."""
        recordings = self.events.recordings()
        if not recordings:
            self._show_voice_status("● No hay ninguna grabación en curso")
            return
        named = [e for e in self.dashboard.event_buttons() if e.label in labels and e.id in recordings]
        if labels and not named:
            self._show_voice_status(f"● «{labels[0]}» no se está grabando")
            return
        latest = max(recordings, key=recordings.get)
        for element in named or [self.dashboard.element(latest)]:
            if element is not None:
                self._tag_by_voice(element, position)  # a recording button pressed again ends it
        self._show_voice_status()

    def _tag_by_voice(self, element, position):
        """Tag a spoken event; once its descriptors are saved, the video goes on if it was playing."""
        was_playing = self.player.is_playing()
        self.tag(element, position)
        if was_playing and self.voice_session and not self.player.is_playing():
            self.player.play()

    def _update_mode_label(self):
        if not hasattr(self, "work_panel"):
            return
        key = QKeySequence(self.mode_key()).toString(QKeySequence.NativeText)
        if self.mode == DRAW:
            text = ("✏️ Modo dibujo: haz clic en el vídeo para dibujar" if self.view.drawing_enabled()
                    else "✏️ Modo dibujo · ▶ reproduciendo: clic en el vídeo para pausar y dibujar"
                    if self.player.is_playing() else "✏️ Modo dibujo")
            self.mode_label.setText(f"{text}  ·  {key}: estadísticas")
        else:
            self.mode_label.setText(f"📊 Modo estadísticas: pulsa el tablero o sus teclas  ·  {key}: dibujo")

    def end_selection_here(self):
        for track in self.view.selected_tracks():
            self.view.finish_track_here(track)
        self.view.hide_from_here()

    def _event_end_at(self, ms):
        """End of the event shown/selected, or of a duration event containing `ms`."""
        for event_id in (self.focused_event_id, self.selected_event_id):
            event = self.events.event(event_id) if event_id else None
            if event is not None:
                start, end = self.events.clip_range(event)
                if start <= ms <= end:
                    return end
        containing = [e for e in self.events.events() if e.kind == DURATION and e.start_ms <= ms <= e.end_ms]
        return min((e.end_ms for e in containing), default=None)

    def _update_timeline_markers(self):
        drawings = sorted({self.player.frame_time(f) for f in self.view.annotated_frames()})
        events = [(e.start_ms, max(e.end_ms, e.start_ms + 300), e.color) for e in self.events.events()]
        self.seek_slider.set_markers(drawings, events)

    def _load_json_setting(self, key):
        raw = self.app_settings.get(key)
        try:
            return json.loads(raw) if raw else None
        except (TypeError, ValueError):
            return None

    def _save_json_setting(self, key, value):
        self.app_settings.update({key: json.dumps(value, ensure_ascii=False)})

    def _save_tool_styles(self):
        self._save_json_setting("tool_styles", {tool: style_to_settings(style)
                                                for tool, style in self.view.tool_styles().items()})

    def _update_edit_actions(self):
        editing = self.view.drawing_enabled()
        self.delete_action.setEnabled(bool(self.view.selected_annotations()) or bool(self.event_list.selected_ids())
                                      or self.matrix.selected_cell() is not None
                                      or (self.playlist.has_focus() and self.playlist.selected_id() is not None))
        self.clear_frame_action.setEnabled(editing and self.view.current_frame_has_drawings())
        has_track = editing and bool(self.view.selected_tracks())
        self.end_track_action.setEnabled(editing and bool(self.view.selected_annotations()))
        self.retrack_action.setEnabled(has_track)
