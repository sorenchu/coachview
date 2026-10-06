"""Dashboard library manager: create, open, edit, duplicate, rename, delete,
import/export and choose the default dashboard."""

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core.library import LibraryError
from ..models.dashboard import DashboardError, default_dashboard
from .dashboard_editor import TEMPLATE_FILTER

EMPTY = "__empty__"
EXAMPLE = "__example__"


class NewDashboardDialog(QDialog):
    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nuevo tablero")
        self.library = library
        self.name_edit = QLineEdit(library.unique_name("Nuevo tablero"))
        self.base_combo = QComboBox()
        self.base_combo.addItem("Tablero vacío", EMPTY)
        self.base_combo.addItem("Ejemplo de rugby XV", EXAMPLE)
        for entry in library.entries():
            if not entry.error:
                self.base_combo.addItem(f"Copia de «{entry.name}»", str(entry.path))
        form = QFormLayout(self)
        form.addRow("Nombre:", self.name_edit)
        form.addRow("Basado en:", self.base_combo)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def base(self):
        choice = self.base_combo.currentData()
        if choice == EMPTY:
            return None
        if choice == EXAMPLE:
            return default_dashboard()
        return self.library.load(choice)


class DashboardManager(QDialog):
    useRequested = Signal(object, object)   # Dashboard, library path
    editRequested = Signal(object)          # library path
    libraryChanged = Signal()

    COLUMNS = ["", "Nombre", "Botones de evento", "Elementos", "Modificado"]

    def __init__(self, library, settings, current_path_provider, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tableros")
        self.resize(820, 460)
        self.library = library
        self.settings = settings
        self.current_path_provider = current_path_provider

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemDoubleClicked.connect(lambda _item: self.edit())
        self.table.itemSelectionChanged.connect(self._update_buttons)

        buttons = QVBoxLayout()

        def button(text, slot, tip=""):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            buttons.addWidget(b)
            return b

        button("Nuevo…", self.create)
        self.edit_button = button("Editar…", self.edit, "Abrir en el editor de tableros (doble clic)")
        self.use_button = button("Usar en el análisis", self.use)
        self.duplicate_button = button("Duplicar", self.duplicate)
        self.rename_button = button("Renombrar…", self.rename)
        self.delete_button = button("Eliminar…", self.delete)
        buttons.addSpacing(12)
        self.default_button = button("★ Predeterminado", self.make_default,
                                     "Tablero que se carga al iniciar la aplicación")
        button("Importar…", self.import_file, "Añadir a la biblioteca una plantilla .json")
        self.export_button = button("Exportar…", self.export, "Guardar una copia .json fuera de la biblioteca")
        buttons.addStretch(1)
        button("Abrir carpeta", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.library.directory))))
        button("Cerrar", self.close)

        layout = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(self.table, 1)
        self.legend = QLabel()
        left.addWidget(self.legend)
        layout.addLayout(left, 1)
        layout.addLayout(buttons)
        self.setLayout(layout)
        self.refresh()

    # --- data ---------------------------------------------------------------

    def refresh(self, select=None):
        selected = select or self.selected_path()
        default = self.library.path_for(self.settings.get("default_dashboard"))
        current = self.current_path_provider()
        entries = self.library.entries()
        self.table.setRowCount(len(entries))
        bold = QFont()
        bold.setBold(True)
        for row, entry in enumerate(entries):
            marks = ("★" if default and entry.path == default else "") + \
                    ("●" if current and Path(current) == entry.path else "")
            values = [marks, entry.name if not entry.error else f"{entry.path.name} (dañado: {entry.error})",
                      str(entry.events), str(entry.elements), entry.modified.strftime("%d/%m/%Y %H:%M")]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, str(entry.path))
                if col in (2, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                if entry.error:
                    item.setForeground(Qt.red)
                elif "●" in marks:
                    item.setFont(bold)
                self.table.setItem(row, col, item)
            if selected and Path(selected) == entry.path:
                self.table.selectRow(row)
        if self.table.currentRow() < 0 and entries:
            self.table.selectRow(0)
        self.legend.setText(f"<small>★ predeterminado al iniciar · ● en uso · {len(entries)} tableros en "
                            f"{self.library.directory}</small>")
        self._update_buttons()

    def selected_path(self):
        items = self.table.selectedItems()
        return Path(items[0].data(Qt.UserRole)) if items else None

    def _update_buttons(self):
        has = self.selected_path() is not None
        for b in (self.edit_button, self.use_button, self.duplicate_button, self.rename_button,
                  self.delete_button, self.default_button, self.export_button):
            b.setEnabled(has)

    def _changed(self, select=None):
        self.refresh(select)
        self.libraryChanged.emit()

    def _error(self, title, exc):
        QMessageBox.warning(self, title, str(exc))

    # --- CRUD ---------------------------------------------------------------

    def create(self):
        dialog = NewDashboardDialog(self.library, self)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            path = self.library.create(dialog.name_edit.text(), dialog.base())
        except (LibraryError, DashboardError, OSError) as exc:
            return self._error("Nuevo tablero", exc)
        self._changed(path)
        self.editRequested.emit(path)

    def edit(self):
        path = self.selected_path()
        if path:
            self.editRequested.emit(path)

    def use(self):
        path = self.selected_path()
        if not path:
            return
        try:
            self.useRequested.emit(self.library.load(path), path)
        except (DashboardError, OSError, ValueError) as exc:
            return self._error("Usar tablero", exc)
        self.refresh(path)

    def duplicate(self):
        path = self.selected_path()
        if path:
            try:
                self._changed(self.library.duplicate(path))
            except (LibraryError, DashboardError, OSError) as exc:
                self._error("Duplicar tablero", exc)

    def rename(self):
        path = self.selected_path()
        if not path:
            return
        current = self.library.load(path).name
        name, ok = QInputDialog.getText(self, "Renombrar tablero", "Nuevo nombre:", text=current)
        if not ok or name.strip() == current:
            return
        try:
            new_path = self.library.rename(path, name)
        except (LibraryError, DashboardError, OSError) as exc:
            return self._error("Renombrar tablero", exc)
        if self.settings.get("default_dashboard") == path.name:
            self.settings.update({"default_dashboard": new_path.name})
        self._changed(new_path)

    def delete(self):
        path = self.selected_path()
        if not path:
            return
        name = self.table.item(self.table.currentRow(), 1).text()
        answer = QMessageBox.question(
            self, "Eliminar tablero",
            f"¿Eliminar el tablero «{name}» de la biblioteca?\n\n"
            "Los análisis ya guardados conservan su propia copia del tablero.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            self.library.delete(path)
        except OSError as exc:
            return self._error("Eliminar tablero", exc)
        if self.settings.get("default_dashboard") == path.name:
            self.settings.update({"default_dashboard": ""})
        self._changed()

    def make_default(self):
        path = self.selected_path()
        if path:
            self.settings.update({"default_dashboard": path.name})
            self.refresh(path)

    def import_file(self):
        source, _ = QFileDialog.getOpenFileName(self, "Importar tablero", str(Path.home()), TEMPLATE_FILTER)
        if not source:
            return
        try:
            self._changed(self.library.import_file(source))
        except (LibraryError, DashboardError, OSError, ValueError, TypeError) as exc:
            self._error("Importar tablero", exc)

    def export(self):
        path = self.selected_path()
        if not path:
            return
        destination, _ = QFileDialog.getSaveFileName(self, "Exportar tablero", str(Path.home() / path.name),
                                                     TEMPLATE_FILTER)
        if destination:
            try:
                self.library.export(path, destination)
            except OSError as exc:
                self._error("Exportar tablero", exc)
