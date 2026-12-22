"""Clip playlist built from the matrix (or the event list), with FFmpeg export.
Its events can be edited from here too (descriptors, start and end)."""

import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.clip_export import FREEZE, NONE, drawings_in, plan
from ..exporter.clip_exporter import ClipExporter
from ..exporter.ffmpeg_wrapper import merge_overlaps
from .export_dialog import ExportDialog
from ..models.event import format_time
from .event_list import qualifiers_text, swatch


class PlaylistWidget(QWidget):
    playRequested = Signal(list, int)   # [(start_ms, end_ms)], index to start at
    stopRequested = Signal()
    # Same meaning as in EventListWidget, so the window handles both alike.
    detailsRequested = Signal(list)     # edit descriptors (and position) of these events
    setStartRequested = Signal(str)     # event id: start at the current time
    setEndRequested = Signal(str)
    eventActivated = Signal(str)        # go to the event

    exportFinished = Signal(bool, str)

    def __init__(self, manager, video_path_provider, settings, export_options=dict, drawings=None, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.video_path_provider = video_path_provider
        self.settings = settings
        self.export_options = export_options  # () -> {"ffmpeg_path", "crf", "preset"}
        self.drawings = drawings              # object with times() -> [ms] and render(ms) -> QImage
        self.title = "Lista de reproducción"
        self.event_ids = []
        self.exporter = None

        self.title_label = QLabel()
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["#", "Categoría", "Inicio", "Fin", "Duración", "Descriptores"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(5, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(lambda item, _c: self.play(self.tree.indexOfTopLevelItem(item)))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.currentItemChanged.connect(lambda *_: self._update_edit_button())

        self.before_spin = self._seconds_spin(manager.point_before_ms)
        self.after_spin = self._seconds_spin(manager.point_after_ms)
        for spin in (self.before_spin, self.after_spin):
            spin.valueChanged.connect(self._margins_changed)

        play_all = QPushButton("▶ Reproducir todo")
        play_all.clicked.connect(lambda: self.play(0))
        play_from = QPushButton("▶ Desde el seleccionado")
        play_from.clicked.connect(lambda: self.play(max(0, self.tree.indexOfTopLevelItem(self.tree.currentItem()))
                                                    if self.tree.currentItem() else 0))
        stop = QPushButton("■ Detener")
        stop.clicked.connect(self.stopRequested)
        self.edit_button = QPushButton("Editar evento…")
        self.edit_button.setToolTip("Editar los descriptores del clip seleccionado (clic derecho: más opciones)")
        self.edit_button.clicked.connect(lambda: self.selected_id() and self.detailsRequested.emit([self.selected_id()]))
        self.export_button = QPushButton("Exportar vídeo…")
        self.export_button.clicked.connect(self.export)
        for b in (play_all, play_from, stop, self.edit_button, self.export_button):
            b.setFocusPolicy(Qt.NoFocus)

        margins = QHBoxLayout()
        margins.addWidget(QLabel("Eventos puntuales: antes"))
        margins.addWidget(self.before_spin)
        margins.addWidget(QLabel("después"))
        margins.addWidget(self.after_spin)
        margins.addStretch(1)
        buttons = QHBoxLayout()
        for b in (play_all, play_from, stop):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.export_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.title_label)
        layout.addWidget(self.tree, 1)
        layout.addLayout(margins)
        layout.addLayout(buttons)

        manager.eventsChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _seconds_spin(ms):
        spin = QDoubleSpinBox()
        spin.setRange(0, 60)
        spin.setSingleStep(0.5)
        spin.setDecimals(1)
        spin.setSuffix(" s")
        spin.setValue(ms / 1000)
        return spin

    def sync_margins(self):
        for spin, ms in ((self.before_spin, self.manager.point_before_ms),
                         (self.after_spin, self.manager.point_after_ms)):
            spin.blockSignals(True)
            spin.setValue(ms / 1000)
            spin.blockSignals(False)

    def _margins_changed(self):
        self.manager.set_point_margins(round(self.before_spin.value() * 1000),
                                       round(self.after_spin.value() * 1000))
        self.refresh()

    # --- content ------------------------------------------------------------

    def set_playlist(self, title, event_ids):
        self.title = title
        self.event_ids = list(event_ids)
        self.refresh()

    def events(self):
        found = [self.manager.event(i) for i in self.event_ids]
        return sorted((e for e in found if e is not None), key=lambda e: (e.start_ms, e.timestamp_ms))

    def clips(self):
        return [self.manager.clip_range(e) for e in self.events()]

    def selected_id(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else None

    def _update_edit_button(self):
        self.edit_button.setEnabled(self.selected_id() is not None)

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        event_id = item.data(0, Qt.UserRole)
        index = self.tree.indexOfTopLevelItem(item)
        menu = QMenu(self)
        menu.addAction("Editar descriptores…", lambda: self.detailsRequested.emit([event_id]))
        menu.addAction("Fijar inicio en el tiempo actual", lambda: self.setStartRequested.emit(event_id))
        menu.addAction("Fijar fin en el tiempo actual", lambda: self.setEndRequested.emit(event_id))
        menu.addSeparator()
        menu.addAction("Ir al evento", lambda: self.eventActivated.emit(event_id))
        menu.addAction("▶ Reproducir desde aquí", lambda: self.play(index))
        menu.addSeparator()
        menu.addAction("Eliminar evento… (Supr)", lambda: self.delete_event(event_id))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def has_focus(self) -> bool:
        return self.tree.hasFocus()

    def delete_selected(self):
        if self.selected_id():
            self.delete_event(self.selected_id())

    def delete_event(self, event_id):
        """Delete the clip's event, after confirming (Ctrl+Z brings it back)."""
        event = self.manager.event(event_id)
        if event is None:
            return
        box = QMessageBox(QMessageBox.Question, "Eliminar evento",
                          f"¿Eliminar el evento «{event.category}» de {format_time(event.start_ms)}?",
                          QMessageBox.Yes | QMessageBox.Cancel, self)
        box.setInformativeText("Puedes recuperarlo con Deshacer (Ctrl+Z).")
        box.button(QMessageBox.Yes).setText("Eliminar")
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() == QMessageBox.Yes:
            self.manager.remove([event_id])

    def refresh(self):
        events = self.events()
        selected = self.selected_id()  # kept across refreshes (editing an event refreshes the list)
        self.tree.clear()
        total = 0
        for n, event in enumerate(events, start=1):
            start, end = self.manager.clip_range(event)
            total += end - start
            item = QTreeWidgetItem([str(n), event.category, format_time(start), format_time(end),
                                    f"{(end - start) / 1000:.1f} s", qualifiers_text(event)])
            item.setIcon(1, swatch(event.color))
            item.setData(0, Qt.UserRole, event.id)
            self.tree.addTopLevelItem(item)
            if event.id == selected:
                self.tree.setCurrentItem(item)
        summary = f"{len(events)} clips · {total / 1000:.1f} s" if events else "vacía"
        self.title_label.setText(f"<b>{self.title}</b> — {summary}")
        self.export_button.setEnabled(bool(events))
        self._update_edit_button()

    def highlight(self, index):
        item = self.tree.topLevelItem(index)
        if item is not None:
            self.tree.setCurrentItem(item)

    def play(self, index=0):
        clips = self.clips()
        if clips:
            self.playRequested.emit(clips, index)

    # --- export -------------------------------------------------------------

    def export(self):
        src = self.video_path_provider()
        clips = self.clips()
        if not src or not clips or self.exporter is not None:
            return
        safe_title = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in self.title).strip() or "clips"
        suggested = Path(src).with_name(f"{Path(src).stem} - {safe_title}.mp4")
        drawing_times = self.drawings.times() if self.drawings else []
        track_count = self.drawings.track_count(clips) if self.drawings else 0
        dialog = ExportDialog(self.settings, suggested, len(clips), sum(e - s for s, e in clips),
                              len(drawings_in(clips, drawing_times)), track_count, self)
        if not dialog.exec():
            return
        options = dialog.values()
        output = options["output"]
        if Path(output).resolve() == Path(src).resolve():
            QMessageBox.warning(self, "Exportar clips", "El archivo de salida no puede ser el vídeo original.")
            return
        if options["merge"]:
            clips = merge_overlaps(clips)

        # Burn-in: one transparent PNG per annotated frame inside the clips.
        temp_dir = Path(tempfile.mkdtemp(prefix="coachview-export-"))
        drawings, freezes = [], {}
        mode = options["mode"]
        if options["drawings"]:
            last_end = max(e for _s, e in clips)
            for n, (t, duration, frame, items) in enumerate(self.drawings.groups()):
                if t > last_end:
                    continue
                png = temp_dir / f"group{n}.png"
                self.drawings.render_items(frame, items).save(str(png))
                drawings.append((t, png, duration))
            if mode == FREEZE:
                # The frozen frame shows everything visible then (including still player tracks);
                # while the video runs, tracks come from the image sequences.
                for t in drawings_in(clips, drawing_times):
                    png = temp_dir / f"freeze{t}.png"
                    self.drawings.render(t, tracks=True).save(str(png))
                    freezes[t] = png
        segments = plan(clips, drawings, mode if drawings else NONE, options["hold_ms"], freezes)
        if options["drawings"] and track_count and not self._render_track_sequences(segments, temp_dir):
            shutil.rmtree(temp_dir, ignore_errors=True)
            return

        progress = QProgressDialog(f"Exportando {len(clips)} clips con FFmpeg…", "Cancelar", 0, 1000, self)
        progress.setWindowTitle("Exportar vídeo")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        self.exporter = ClipExporter(self, **self.export_options())
        self.exporter.progress.connect(lambda f: progress.setValue(int(f * 1000)))
        progress.canceled.connect(self.exporter.cancel)

        def done(ok, message):
            progress.reset()
            shutil.rmtree(temp_dir, ignore_errors=True)
            self.exporter = None
            self.exportFinished.emit(ok, message)
            if ok:
                QMessageBox.information(self, "Exportar vídeo", message)
            else:
                QMessageBox.warning(self, "Exportar vídeo", message)

        self.exporter.finished.connect(done)
        self.exporter.start_segments(src, segments, output)

    def _render_track_sequences(self, segments, temp_dir) -> bool:
        """One transparent PNG per video frame where tracks are shown; False if cancelled."""
        jobs = []
        for i, seg in enumerate(segments):
            if not seg.freeze_ms:
                frames = self.drawings.track_frames(seg.start_ms, seg.end_ms)
                if frames:
                    jobs.append((i, seg, frames[0], frames[-1]))
        total = sum(last - first + 1 for _i, _s, first, last in jobs)
        progress = QProgressDialog("Preparando los jugadores seguidos…", "Cancelar", 0, max(1, total), self)
        progress.setWindowTitle("Exportar vídeo")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(300)
        done = 0
        for i, seg, first, last in jobs:
            folder = temp_dir / f"seq{i}"
            folder.mkdir()
            for n, frame in enumerate(range(first, last + 1)):
                self.drawings.render_tracks(frame).save(str(folder / f"{n:06d}.png"), "PNG", 90)
                done += 1
                if done % 5 == 0:
                    progress.setValue(done)
                    QApplication.processEvents()
                    if progress.wasCanceled():
                        return False
            offset = max(0, self.drawings.frame_time(first) - seg.start_ms)
            seg.sequence = (str(folder / "%06d.png"), self.drawings.fps, offset)
        progress.reset()
        return True
