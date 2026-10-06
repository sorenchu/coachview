"""Video library: add, list/search, edit match details, relink and remove videos."""

from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QDate, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core.library import LibraryError
from ..models.event import format_time

VIDEO_FILTER = "Vídeos (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.mts);;Todos los archivos (*)"
THUMB = QSize(112, 63)


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


@contextmanager
def busy_cursor():
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


class VideoInfoDialog(QDialog):
    """Edit a video's match details."""

    def __init__(self, entry, competitions, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Datos del vídeo")
        self.resize(480, 420)
        self.title = QLineEdit(entry.title)
        self.date = QDateEdit()
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        parsed = QDate.fromString(entry.date, "yyyy-MM-dd")
        self.date.setDate(parsed if parsed.isValid() else QDate.currentDate())
        self.home = QLineEdit(entry.home)
        self.away = QLineEdit(entry.away)
        self.competition = QComboBox()
        self.competition.setEditable(True)
        self.competition.addItems(sorted(c for c in competitions if c))
        self.competition.setCurrentText(entry.competition)
        self.notes = QPlainTextEdit(entry.notes)

        form = QFormLayout(self)
        form.addRow("Título:", self.title)
        form.addRow("Fecha del partido:", self.date)
        form.addRow("Equipo local:", self.home)
        form.addRow("Equipo visitante:", self.away)
        form.addRow("Competición:", self.competition)
        form.addRow("Notas:", self.notes)
        details = [f"<b>Archivo:</b> {entry.path}"]
        if entry.duration_ms:
            details.append(f"<b>Duración:</b> {format_time(entry.duration_ms)}")
        if entry.width:
            details.append(f"<b>Resolución:</b> {entry.width}×{entry.height}")
        info = QLabel("<br>".join(details))
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow(info)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> dict:
        return {
            "title": self.title.text(),
            "date": self.date.date().toString("yyyy-MM-dd"),
            "home": self.home.text(),
            "away": self.away.text(),
            "competition": self.competition.currentText(),
            "notes": self.notes.toPlainText(),
        }


class VideoLibraryDialog(QDialog):
    openRequested = Signal(str)   # video path
    COLUMNS = ["", "Título", "Fecha", "Partido", "Competición", "Duración", "Análisis", "Archivo"]

    def __init__(self, library, current_path_provider=lambda: None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Biblioteca de vídeos")
        self.resize(1100, 560)
        self.library = library
        self.current_path_provider = current_path_provider

        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar por título, equipo, competición o notas…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setIconSize(THUMB)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(THUMB.height() + 6)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, THUMB.width() + 8)
        self.table.itemDoubleClicked.connect(lambda _item: self.open_selected())
        self.table.itemSelectionChanged.connect(self._update_buttons)

        buttons = QVBoxLayout()

        def button(text, slot, tip=""):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            buttons.addWidget(b)
            return b

        button("Añadir vídeos…", self.add_videos)
        self.open_button = button("Abrir", self.open_selected, "Abrir el vídeo para analizarlo (doble clic)")
        self.edit_button = button("Editar datos…", self.edit_selected)
        self.relink_button = button("Localizar archivo…", self.relink_selected,
                                    "Indicar la nueva ubicación de un vídeo movido o renombrado")
        self.remove_button = button("Quitar…", self.remove_selected, "Quitar de la biblioteca (no borra el vídeo)")
        buttons.addStretch(1)
        button("Cerrar", self.close)

        left = QVBoxLayout()
        left.addWidget(self.search)
        left.addWidget(self.table, 1)
        self.summary = QLabel()
        left.addWidget(self.summary)
        layout = QHBoxLayout(self)
        layout.addLayout(left, 1)
        layout.addLayout(buttons)
        self.refresh()

    # --- data ---------------------------------------------------------------

    def refresh(self, select_id=None):
        selected = select_id or self.selected_id()
        entries = self.library.entries()
        current = self.current_path_provider()
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            summary = self.library.analysis_summary(entry)
            analysis = f"{plural(summary[0], 'evento')} · {plural(summary[1], 'dibujo')}" if summary else "—"
            values = ["", entry.title, self._date(entry.date), entry.match, entry.competition,
                      format_time(entry.duration_ms) if entry.duration_ms else "", analysis,
                      entry.path if entry.exists else f"⚠ No encontrado: {entry.path}"]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, entry.id)
                item.setToolTip(entry.notes or entry.path)
                if not entry.exists:
                    item.setForeground(QBrush(QColor("#c62828")))
                self.table.setItem(row, col, item)
            thumb = self.library.thumbnail(entry)
            if thumb:
                pixmap = QPixmap(str(thumb)).scaled(THUMB, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.table.item(row, 0).setIcon(QIcon(pixmap))
            if current and str(current) == entry.path:
                font = self.table.item(row, 1).font()
                font.setBold(True)
                self.table.item(row, 1).setFont(font)
            if entry.id == selected:
                self.table.selectRow(row)
        self._apply_filter()
        self._update_buttons()

    @staticmethod
    def _date(iso):
        d = QDate.fromString(iso, "yyyy-MM-dd")
        return d.toString("dd/MM/yyyy") if d.isValid() else iso

    def _apply_filter(self):
        text = self.search.text().strip().lower()
        visible = 0
        for row in range(self.table.rowCount()):
            entry = self.library.get(self.table.item(row, 1).data(Qt.UserRole))
            haystack = " ".join([entry.title, entry.home, entry.away, entry.competition, entry.notes,
                                 entry.path]).lower() if entry else ""
            hidden = bool(text) and text not in haystack
            self.table.setRowHidden(row, hidden)
            visible += not hidden
        total = self.table.rowCount()
        self.summary.setText(f"<small>{visible} de {total} vídeos</small>" if text else f"<small>{total} vídeos</small>")

    def selected_id(self):
        items = self.table.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

    def selected_entry(self):
        return self.library.get(self.selected_id()) if self.selected_id() else None

    def _update_buttons(self):
        entry = self.selected_entry()
        for b in (self.open_button, self.edit_button, self.relink_button, self.remove_button):
            b.setEnabled(entry is not None)
        if entry is not None:
            self.open_button.setEnabled(entry.exists)

    # --- CRUD ---------------------------------------------------------------

    def add_videos(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Añadir vídeos a la biblioteca", str(Path.home()), VIDEO_FILTER)
        if not paths:
            return
        last = None
        errors = []
        with busy_cursor():
            for path in paths:
                try:
                    last = self.library.add(path)
                except (LibraryError, OSError) as exc:
                    errors.append(str(exc))
        self.refresh(last.id if last else None)
        if errors:
            QMessageBox.warning(self, "Añadir vídeos", "\n".join(errors))

    def open_selected(self):
        entry = self.selected_entry()
        if entry is None:
            return
        if not entry.exists:
            QMessageBox.warning(self, "Abrir vídeo", f"No se encuentra el archivo:\n{entry.path}\n\n"
                                                    "Usa «Localizar archivo…» si lo has movido.")
            return
        self.openRequested.emit(entry.path)
        self.accept()

    def edit_selected(self):
        entry = self.selected_entry()
        if entry is None:
            return
        competitions = {e.competition for e in self.library.entries()}
        dialog = VideoInfoDialog(entry, competitions, self)
        if dialog.exec() == QDialog.Accepted:
            self.library.update(entry.id, **dialog.values())
            self.refresh(entry.id)

    def relink_selected(self):
        entry = self.selected_entry()
        if entry is None:
            return
        start = str(Path(entry.path).parent) if Path(entry.path).parent.exists() else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, f"Localizar «{entry.title}»", start, VIDEO_FILTER)
        if not path:
            return
        try:
            with busy_cursor():
                self.library.relink(entry.id, path)
        except (LibraryError, OSError) as exc:
            QMessageBox.warning(self, "Localizar archivo", str(exc))
        self.refresh(entry.id)

    def remove_selected(self):
        entry = self.selected_entry()
        if entry is None:
            return
        box = QMessageBox(QMessageBox.Question, "Quitar vídeo",
                          f"¿Quitar «{entry.title}» de la biblioteca?\n\nEl archivo de vídeo no se borra.",
                          QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No)
        has_analysis = entry.analysis_path.exists()
        if has_analysis:
            box.setCheckBox(QCheckBox("Eliminar también el análisis guardado (eventos y dibujos)"))
        if box.exec() != QMessageBox.Yes:
            return
        delete_analysis = has_analysis and box.checkBox().isChecked()
        if delete_analysis and self.current_path_provider() and str(self.current_path_provider()) == entry.path:
            QMessageBox.warning(self, "Quitar vídeo", "Ese vídeo está abierto: ciérralo o abre otro antes de "
                                                     "eliminar su análisis.")
            return
        self.library.remove(entry.id, delete_analysis=delete_analysis)
        self.refresh()
