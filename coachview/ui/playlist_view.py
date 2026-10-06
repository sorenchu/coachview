"""Clip playlist built from the matrix (or the event list), with FFmpeg export."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..exporter.ffmpeg_wrapper import ClipExporter, merge_overlaps
from ..models.event import format_time
from .event_list import qualifiers_text, swatch


class PlaylistWidget(QWidget):
    playRequested = Signal(list, int)   # [(start_ms, end_ms)], index to start at
    stopRequested = Signal()

    def __init__(self, manager, video_path_provider, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.video_path_provider = video_path_provider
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

        self.before_spin = self._seconds_spin(manager.point_before_ms)
        self.after_spin = self._seconds_spin(manager.point_after_ms)
        for spin in (self.before_spin, self.after_spin):
            spin.valueChanged.connect(self._margins_changed)
        self.merge_check = QCheckBox("Unir clips solapados al exportar")
        self.merge_check.setChecked(True)

        play_all = QPushButton("▶ Reproducir todo")
        play_all.clicked.connect(lambda: self.play(0))
        play_from = QPushButton("▶ Desde el seleccionado")
        play_from.clicked.connect(lambda: self.play(max(0, self.tree.indexOfTopLevelItem(self.tree.currentItem()))
                                                    if self.tree.currentItem() else 0))
        stop = QPushButton("■ Detener")
        stop.clicked.connect(self.stopRequested)
        self.export_button = QPushButton("Exportar vídeo…")
        self.export_button.clicked.connect(self.export)
        for b in (play_all, play_from, stop, self.export_button):
            b.setFocusPolicy(Qt.NoFocus)

        margins = QHBoxLayout()
        margins.addWidget(QLabel("Eventos puntuales: antes"))
        margins.addWidget(self.before_spin)
        margins.addWidget(QLabel("después"))
        margins.addWidget(self.after_spin)
        margins.addStretch(1)
        margins.addWidget(self.merge_check)
        buttons = QHBoxLayout()
        for b in (play_all, play_from, stop):
            buttons.addWidget(b)
        buttons.addStretch(1)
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

    def refresh(self):
        events = self.events()
        self.tree.clear()
        total = 0
        for n, event in enumerate(events, start=1):
            start, end = self.manager.clip_range(event)
            total += end - start
            item = QTreeWidgetItem([str(n), event.category, format_time(start), format_time(end),
                                    f"{(end - start) / 1000:.1f} s", qualifiers_text(event)])
            item.setIcon(1, swatch(event.color))
            self.tree.addTopLevelItem(item)
        summary = f"{len(events)} clips · {total / 1000:.1f} s" if events else "vacía"
        self.title_label.setText(f"<b>{self.title}</b> — {summary}")
        self.export_button.setEnabled(bool(events))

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
        if not src or not clips:
            return
        if self.merge_check.isChecked():
            clips = merge_overlaps(clips)
        safe_title = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in self.title).strip() or "clips"
        suggested = str(Path(src).with_name(f"{Path(src).stem} - {safe_title}.mp4"))
        output, _ = QFileDialog.getSaveFileName(self, "Exportar clips a vídeo", suggested, "Vídeo MP4 (*.mp4)")
        if not output:
            return
        if not output.lower().endswith(".mp4"):
            output += ".mp4"
        if Path(output).resolve() == Path(src).resolve():
            QMessageBox.warning(self, "Exportar clips", "El archivo de salida no puede ser el vídeo original.")
            return

        dialog = QProgressDialog(f"Exportando {len(clips)} clips con FFmpeg…", "Cancelar", 0, 1000, self)
        dialog.setWindowTitle("Exportar vídeo")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setValue(0)
        self.exporter = ClipExporter(self)
        self.exporter.progress.connect(lambda f: dialog.setValue(int(f * 1000)))
        dialog.canceled.connect(self.exporter.cancel)

        def done(ok, message):
            dialog.reset()
            if ok:
                QMessageBox.information(self, "Exportar vídeo", message)
            else:
                QMessageBox.warning(self, "Exportar vídeo", message)
            self.exporter = None

        self.exporter.finished.connect(done)
        self.exporter.start(src, clips, output)
