"""Analysis window: video + drawing overlay, tagging dashboard, event list,
event matrix, clip playlist and statistics."""

from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut, QUndoStack
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ..core import project_io
from ..core.drawing_canvas import VideoOverlayView
from ..core.event_manager import EventManager
from ..core.video_player import VideoPlayer
from ..models.dashboard import Dashboard, DashboardError, default_dashboard
from ..models.event import POINT, format_time
from .dashboard_editor import TEMPLATE_FILTER, DashboardEditor
from .dashboard_panel import DashboardPanel
from .event_list import EventListWidget
from .matrix_view import MatrixWidget
from .playlist_view import PlaylistWidget
from .stats_view import StatsWindow
from .toolbars import StyleToolBar, ToolsToolBar, reserved_keys

SPEEDS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0]
VIDEO_FILTER = "Vídeos (*.mp4 *.mkv *.mov *.avi *.webm *.m4v);;Todos los archivos (*)"
ANALYSIS_FILTER = "Análisis CoachView (*.json);;Todos los archivos (*)"

HIDE_ON_PLAY = 0
FREEZE_ON_PLAY = 1


def format_ms(ms: int) -> str:
    s, ms = divmod(max(ms, 0), 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}.{ms // 10:02}" if h else f"{m:02}:{s:02}.{ms // 10:02}"


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.setWindowTitle("CoachView")
        self.resize(1500, 920)
        self.settings = settings if settings is not None else QSettings("CoachView", "CoachView")

        self.undo_stack = QUndoStack(self)
        self.view = VideoOverlayView(undo_stack=self.undo_stack)
        self.player = VideoPlayer(self.view.video_item, self)
        self.events = EventManager(self.undo_stack, self)

        self.analysis_path = None
        self._sidecar_pending = False
        self._seeking = False
        self._extra_dirty = False   # changes outside the undo stack (dashboard, margins)
        self._hotkeys = []
        self.selected_event_id = None
        self.editor = None
        self.stats_window = None
        self.dashboard, self.dashboard_path = self._initial_dashboard()

        self._build_controls()
        self._build_toolbars()
        self._build_docks()
        self._build_menu()
        self._build_shortcuts()
        self._connect()

        self.set_dashboard(self.dashboard, self.dashboard_path, mark_dirty=False)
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

        self.seek_slider = QSlider(Qt.Horizontal)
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
        self.speed_combo.currentIndexChanged.connect(lambda i: self.player.set_rate(self.speed_combo.itemData(i)))

        self.play_mode_combo = QComboBox()
        self.play_mode_combo.addItem("Ocultar dibujos al reproducir", HIDE_ON_PLAY)
        self.play_mode_combo.addItem("Congelar dibujos al reproducir", FREEZE_ON_PLAY)
        self.play_mode_combo.setToolTip("Qué hacer con los dibujos del fotograma pausado al reanudar")
        self.mode_label = QLabel()
        self.calibration_label = QLabel()

        # Keep keyboard focus off the controls so Space/arrows/hotkeys always reach the shortcuts.
        for w in (self.play_btn, self.prev_frame_btn, self.next_frame_btn, self.seek_slider,
                  self.speed_combo, self.play_mode_combo):
            w.setFocusPolicy(Qt.NoFocus)

        transport = QHBoxLayout()
        for w in (self.prev_frame_btn, self.play_btn, self.next_frame_btn):
            transport.addWidget(w)
        transport.addWidget(self.seek_slider, 1)
        transport.addWidget(self.time_label)
        transport.addWidget(QLabel("Velocidad:"))
        transport.addWidget(self.speed_combo)

        info = QHBoxLayout()
        info.addWidget(self.mode_label)
        info.addWidget(self.frame_label)
        info.addSpacing(16)
        info.addWidget(self.calibration_label)
        info.addStretch(1)
        info.addWidget(self.play_mode_combo)

        layout = QVBoxLayout()
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.view, 1)
        layout.addLayout(transport)
        layout.addLayout(info)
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
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        self.redo_action.triggered.connect(self.view.redo)
        self.delete_action = QAction("✕ Eliminar", self)
        self.delete_action.setShortcut(QKeySequence.Delete)
        self.delete_action.setToolTip("Eliminar los dibujos o eventos seleccionados (Supr)")
        self.delete_action.triggered.connect(self.delete_selection)
        self.clear_frame_action = QAction("Borrar fotograma", self)
        self.clear_frame_action.setToolTip("Eliminar todos los dibujos de este fotograma")
        self.clear_frame_action.triggered.connect(self.view.clear_current_frame)
        for action in (self.undo_action, self.redo_action, self.delete_action, self.clear_frame_action):
            self.style_bar.addAction(action)
        self.undo_stack.canUndoChanged.connect(self.undo_action.setEnabled)
        self.undo_stack.canRedoChanged.connect(self.redo_action.setEnabled)
        self.undo_action.setEnabled(False)
        self.redo_action.setEnabled(False)

    def _dock(self, title, widget, area, name):
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _build_docks(self):
        self.panel = DashboardPanel()
        scroll = QScrollArea()
        scroll.setWidget(self.panel)
        scroll.setWidgetResizable(False)
        self.dashboard_dock = self._dock("Tablero", scroll, Qt.RightDockWidgetArea, "dashboard")

        self.event_list = EventListWidget(self.events)
        self.events_dock = self._dock("Eventos", self.event_list, Qt.RightDockWidgetArea, "events")

        self.matrix = MatrixWidget(self.events, lambda: self.dashboard)
        self.matrix_dock = self._dock("Matriz de eventos", self.matrix, Qt.BottomDockWidgetArea, "matrix")
        self.playlist = PlaylistWidget(self.events, lambda: self.player.path)
        self.playlist_dock = self._dock("Lista de reproducción", self.playlist, Qt.BottomDockWidgetArea, "playlist")
        self.tabifyDockWidget(self.matrix_dock, self.playlist_dock)
        self.matrix_dock.raise_()
        self.resizeDocks([self.dashboard_dock], [360], Qt.Horizontal)
        self.resizeDocks([self.matrix_dock], [220], Qt.Vertical)

    def _build_menu(self):
        def action(text, slot, shortcut=None):
            a = QAction(text, self)
            if shortcut is not None:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(slot)
            return a

        self.open_action = action("&Abrir vídeo…", self.open_dialog, QKeySequence.Open)
        self.save_action = action("&Guardar análisis", self.save_analysis, QKeySequence.Save)
        self.save_as_action = action("Guardar análisis &como…", lambda: self.save_analysis(ask=True), "Ctrl+Shift+S")
        self.import_action = action("&Importar análisis…", self.import_dialog, "Ctrl+I")
        quit_action = action("&Salir", self.close, QKeySequence.Quit)
        self.clear_calibration_action = action("Quitar calibración", lambda: self.view.set_calibration(None))

        menu = self.menuBar().addMenu("&Archivo")
        menu.addAction(self.open_action)
        menu.addSeparator()
        for a in (self.save_action, self.save_as_action, self.import_action):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(quit_action)

        menu = self.menuBar().addMenu("&Editar")
        for a in (self.undo_action, self.redo_action, self.delete_action, self.clear_frame_action):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(self.clear_calibration_action)

        menu = self.menuBar().addMenu("&Tablero")
        menu.addAction(action("&Editar tablero…", self.open_editor, "Ctrl+E"))
        menu.addAction(action("&Cargar plantilla…", self.load_template_dialog))
        menu.addAction(action("&Guardar plantilla como…", self.save_template_dialog))
        menu.addSeparator()
        menu.addAction(action("Usar tablero de ejemplo (fútbol)", lambda: self.set_dashboard(default_dashboard(), None)))

        menu = self.menuBar().addMenu("A&nálisis")
        menu.addAction(action("&Estadísticas e informes…", self.open_stats, "Ctrl+G"))
        menu.addSeparator()
        menu.addAction(action("Exportar informe &PDF…", lambda: self.stats().export_pdf()))
        menu.addAction(action("Exportar eventos &CSV…", lambda: self.stats().export_csv()))
        menu.addAction(action("Exportar informe E&xcel…", lambda: self.stats().export_excel()))

        menu = self.menuBar().addMenu("&Ver")
        for dock in (self.dashboard_dock, self.events_dock, self.matrix_dock, self.playlist_dock):
            menu.addAction(dock.toggleViewAction())

    def _build_shortcuts(self):
        QShortcut(Qt.Key_Space, self, self.player.toggle)
        QShortcut(Qt.Key_Left, self, lambda: self.player.step_frames(-1))
        QShortcut(Qt.Key_Right, self, lambda: self.player.step_frames(1))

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
        self.view.frameRequested.connect(self.player.go_to_frame)
        self.view.selectionStyleChanged.connect(self.style_bar.show_style)
        self.view.calibrationChanged.connect(self._update_calibration_label)
        self.view.scene().selectionChanged.connect(self._update_edit_actions)
        self.undo_stack.cleanChanged.connect(self._update_title)

        self.panel.eventRequested.connect(self.tag)
        self.panel.qualifierChosen.connect(self._on_qualifier)
        self.panel.locationChosen.connect(self._on_location)

        self.events.eventTagged.connect(self.event_list.select_event)
        self.events.eventsChanged.connect(self._show_selected_event)
        self.event_list.eventSelected.connect(self._on_event_selected)
        self.event_list.eventActivated.connect(self.jump_to_event)
        self.event_list.playRequested.connect(lambda ids: self.show_playlist("Selección de eventos", ids, play=True))
        self.event_list.deleteRequested.connect(self.events.remove)
        self.event_list.setStartRequested.connect(lambda i: self._set_event_bound(i, start=True))
        self.event_list.setEndRequested.connect(lambda i: self._set_event_bound(i, start=False))

        self.matrix.playlistRequested.connect(self.show_playlist)
        self.playlist.playRequested.connect(self.player.play_clips)
        self.playlist.stopRequested.connect(self._stop_playlist)
        self.playlist.before_spin.valueChanged.connect(lambda _: self._mark_extra_dirty())
        self.playlist.after_spin.valueChanged.connect(lambda _: self._mark_extra_dirty())

    # --- dashboard ----------------------------------------------------------

    def _initial_dashboard(self):
        path = self.settings.value("dashboard/path", "", str)
        if path and Path(path).exists():
            try:
                return Dashboard.load(path), Path(path)
            except (OSError, DashboardError, ValueError, TypeError):
                pass
        return default_dashboard(), None

    def set_dashboard(self, dashboard, path=None, mark_dirty=True):
        self.dashboard = dashboard
        self.dashboard_path = Path(path) if path else None
        if self.dashboard_path:
            self.settings.setValue("dashboard/path", str(self.dashboard_path))
        self.panel.set_dashboard(dashboard)
        self.dashboard_dock.setWindowTitle(f"Tablero — {dashboard.name}")
        self._rebuild_hotkeys()
        self._show_selected_event()
        self.matrix.refresh()
        if mark_dirty and self.player.has_media():
            self._mark_extra_dirty()

    def _rebuild_hotkeys(self):
        for shortcut in self._hotkeys:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._hotkeys = []
        reserved = reserved_keys()
        skipped = []
        for key, callback, description in self.panel.hotkey_bindings():
            if key in reserved or key.startswith(("Ctrl+", "Alt+")):
                skipped.append(f"{key} ({description})")
                continue
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(callback)
            self._hotkeys.append(shortcut)
        if skipped:
            self.statusBar().showMessage("Teclas del tablero ignoradas por estar reservadas: " + ", ".join(skipped), 10000)

    def open_editor(self):
        if self.editor is None:
            self.editor = DashboardEditor(self.dashboard, self.dashboard_path, reserved_keys(), self)
            self.editor.setWindowFlag(Qt.Window)
            self.editor.applied.connect(self.set_dashboard)
            self.editor.destroyed.connect(lambda: setattr(self, "editor", None))
            self.editor.setAttribute(Qt.WA_DeleteOnClose)
        self.editor.show()
        self.editor.raise_()
        self.editor.activateWindow()

    def load_template_dialog(self):
        start = str(self.dashboard_path.parent) if self.dashboard_path else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "Cargar plantilla de tablero", start, TEMPLATE_FILTER)
        if not path:
            return
        try:
            self.set_dashboard(Dashboard.load(path), path)
        except (OSError, DashboardError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "No se pudo cargar la plantilla", f"{path}:\n{exc}")

    def save_template_dialog(self):
        start = str(self.dashboard_path or Path.home() / f"{self.dashboard.name}.json")
        path, _ = QFileDialog.getSaveFileName(self, "Guardar plantilla de tablero", start, TEMPLATE_FILTER)
        if path:
            try:
                self.dashboard.save(path)
            except OSError as exc:
                QMessageBox.critical(self, "Error al guardar", str(exc))
                return
            self.dashboard_path = Path(path)
            self.settings.setValue("dashboard/path", path)

    # --- tagging ------------------------------------------------------------

    def tag(self, element):
        if not self.player.has_media():
            self.statusBar().showMessage("Abre un vídeo antes de etiquetar eventos", 4000)
            return
        event = self.events.tag(element, self.player.position())
        self.panel.flash(element.id)
        self.statusBar().showMessage(f"Etiquetado «{event.category}» en {format_time(event.timestamp_ms)}", 4000)

    def _on_event_selected(self, event_id):
        self.selected_event_id = event_id
        self._show_selected_event()
        self._update_edit_actions()

    def _show_selected_event(self):
        event = self.events.event(self.selected_event_id) if self.selected_event_id else None
        others = [e.location for e in self.events.events() if e.location and e is not event]
        self.panel.show_event(event, others)

    def _on_qualifier(self, name, value):
        if self.selected_event_id:
            self.events.set_qualifier(self.selected_event_id, name, value)

    def _on_location(self, x, y):
        if self.selected_event_id:
            self.events.set_location(self.selected_event_id, (round(x, 4), round(y, 4)))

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

    def _stop_playlist(self):
        self.player.stop_clips()
        self.player.pause()

    def delete_selection(self):
        if self.event_list.has_focus() and self.event_list.selected_ids():
            self.events.remove(self.event_list.selected_ids())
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
        self.view.clear_all()
        self.events.clear()
        self.selected_event_id = None
        self._extra_dirty = False
        self.player.open(path)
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
        # Pausing enters drawing mode; playing leaves it.
        self.view.set_drawing_enabled(not playing and self.player.has_media())
        if playing:
            self.view.set_overlay_visible(self.play_mode_combo.currentData() == FREEZE_ON_PLAY)
        else:
            self.view.set_current_frame(self.player.frame_at(self.player.position()))
            self.view.set_overlay_visible(True)
        self.mode_label.setText("✏️ Modo dibujo" if self.view.drawing_enabled()
                                else "▶ Reproduciendo" if playing else "")
        self._update_edit_actions()

    def _on_position_changed(self, position: int):
        if not self._seeking:
            self.seek_slider.setValue(position)
        self.time_label.setText(f"{format_ms(position)} / {format_ms(self.player.duration())}")
        frame = self.player.frame_at(position)
        self.frame_label.setText(f"Fotograma {frame}")
        # While playing in "freeze" mode the paused frame's drawings stay on screen,
        # so we only track the frame when paused.
        if not self.player.is_playing():
            self.view.set_current_frame(frame)

    def _on_duration_changed(self, duration: int):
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
            self.set_dashboard(dashboard, None, mark_dirty=False)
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
        if self.editor is not None and not self.editor.close():
            event.ignore()
            return
        if self.confirm_discard():
            event.accept()
        else:
            event.ignore()

    # --- status -------------------------------------------------------------

    def _update_title(self, _clean=None):
        if self.player.path is None:
            self.setWindowTitle("CoachView")
            return
        dirty = " •" if self._extra_dirty or not (self.undo_stack.isClean() if _clean is None else _clean) else ""
        self.setWindowTitle(f"CoachView — {self.player.path.name}{dirty}")

    def _update_calibration_label(self):
        mpp = self.view.calibration.meters_per_pixel
        self.calibration_label.setText(f"📏 Escala: 1 m = {1 / mpp:.1f} px" if mpp
                                       else "📏 Sin calibrar (medidas en px)")
        self.clear_calibration_action.setEnabled(bool(mpp))

    def _update_edit_actions(self):
        editing = self.view.drawing_enabled()
        self.delete_action.setEnabled(bool(self.view.selected_annotations()) or bool(self.event_list.selected_ids()))
        self.clear_frame_action.setEnabled(editing and self.view.current_frame_has_drawings())
