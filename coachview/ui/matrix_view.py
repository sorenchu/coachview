"""Event matrix: categories × descriptor values; each cell opens a playlist of its clips,
and its events can be deleted (after confirming)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import stats
from ..models.event import format_time

ALL = "__all__"
TOTAL = "Total"
HEAT = QColor("#0a84ff")


def column_title(column) -> str:
    name, value = column
    return f"{name}\n{value if value is not None else stats.NO_VALUE}"


def column_label(column) -> str:
    name, value = column
    return f"{name}: {value if value is not None else stats.NO_VALUE}"


class MatrixWidget(QWidget):
    playlistRequested = Signal(str, list)  # title, event ids

    def __init__(self, manager, dashboard_provider, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.dashboard_provider = dashboard_provider
        self._cells = {}

        self.columns_combo = QComboBox()
        self.columns_combo.currentIndexChanged.connect(lambda _: self.refresh())
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.cellClicked.connect(self._on_cell)
        self.table.setToolTip("Haz clic en una celda para crear una lista de reproducción con sus clips · "
                              "clic derecho o Supr para eliminar sus eventos")
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.currentCellChanged.connect(lambda *_: self._update_delete_button())
        self.delete_button = QPushButton("Eliminar eventos…")
        self.delete_button.setToolTip("Eliminar los eventos de la celda seleccionada (pide confirmación)")
        self.delete_button.clicked.connect(self.delete_selected)

        top = QHBoxLayout()
        top.addWidget(QLabel("Columnas:"))
        top.addWidget(self.columns_combo)
        top.addStretch(1)
        top.addWidget(QLabel("<small>Clic en una celda → lista de clips</small>"))
        top.addWidget(self.delete_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)

        manager.eventsChanged.connect(self.refresh)
        self.refresh()

    def _fill_combo(self, names):
        current = self.columns_combo.currentData()
        self.columns_combo.blockSignals(True)
        self.columns_combo.clear()
        self.columns_combo.addItem("Todos los descriptores", ALL)
        for name in names:
            self.columns_combo.addItem(name, name)
        index = self.columns_combo.findData(current)
        self.columns_combo.setCurrentIndex(max(0, index))
        self.columns_combo.blockSignals(False)

    def refresh(self):
        dashboard = self.dashboard_provider()
        events = self.manager.events()
        self._fill_combo(stats.descriptor_names(events, dashboard))
        choice = self.columns_combo.currentData()
        descriptor = None if choice in (None, ALL) else choice

        rows = stats.categories(events, dashboard)
        columns = stats.matrix_columns(events, dashboard, descriptor)
        table = stats.cross_table(events, rows, columns)
        colors = stats.category_colors(events)

        self._cells = {}
        self.table.clear()
        self.table.setRowCount(len(rows) + 1)
        self.table.setColumnCount(len(columns) + 1)
        self.table.setHorizontalHeaderLabels([TOTAL] + [column_title(c) for c in columns])
        self.table.setVerticalHeaderLabels(rows + [TOTAL])
        peak = max([len(v) for v in table.values()] + [1])
        bold = QFont()
        bold.setBold(True)

        def put(r, c, found, title, emphasize=False):
            item = QTableWidgetItem(str(len(found)) if found else "·")
            item.setTextAlignment(Qt.AlignCenter)
            if emphasize:
                item.setFont(bold)
            elif found:
                tint = QColor(HEAT)
                tint.setAlpha(int(30 + 150 * len(found) / peak))
                item.setBackground(QBrush(tint))
            item.setToolTip(f"{title}: {len(found)} eventos" if found else title)
            self.table.setItem(r, c, item)
            if found:
                self._cells[(r, c)] = (title, [e.id for e in found])

        for r, category in enumerate(rows):
            header = self.table.verticalHeaderItem(r)
            header.setForeground(QBrush(QColor(colors.get(category, "#000"))))
            header.setFont(bold)
            in_row = [e for e in events if e.category == category]
            put(r, 0, in_row, category, emphasize=True)
            for c, column in enumerate(columns, start=1):
                put(r, c, table[(category, column)], f"{category} · {column_label(column)}")
        last = len(rows)
        put(last, 0, events, "Todos los eventos", emphasize=True)
        for c, column in enumerate(columns, start=1):
            found = [e for e in events if stats.matches(e, column)]
            put(last, c, found, column_label(column), emphasize=True)
        self._update_delete_button()

    def _on_cell(self, row, column):
        cell = self._cells.get((row, column))
        if cell:
            self.playlistRequested.emit(*cell)

    # --- deleting -------------------------------------------------------------

    def selected_cell(self):
        """(title, event ids) of the selected cell, or None if it is empty or nothing is selected."""
        return self._cells.get((self.table.currentRow(), self.table.currentColumn()))

    def has_focus(self) -> bool:
        return self.table.hasFocus()

    def _update_delete_button(self):
        cell = self.selected_cell()
        self.delete_button.setEnabled(cell is not None)
        self.delete_button.setText(f"Eliminar {len(cell[1])} eventos…" if cell and len(cell[1]) > 1
                                   else "Eliminar evento…" if cell else "Eliminar eventos…")

    def _context_menu(self, pos):
        index = self.table.indexAt(pos)
        cell = self._cells.get((index.row(), index.column())) if index.isValid() else None
        if cell is None:
            return
        self.table.setCurrentCell(index.row(), index.column())
        title, ids = cell
        menu = QMenu(self)
        menu.addAction(f"Lista de clips ({len(ids)})", lambda: self.playlistRequested.emit(title, ids))
        menu.addSeparator()
        menu.addAction("Eliminar evento…" if len(ids) == 1 else f"Eliminar {len(ids)} eventos…",
                       lambda: self.delete_cell(title, ids))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def delete_selected(self):
        cell = self.selected_cell()
        if cell is not None:
            self.delete_cell(*cell)

    def delete_cell(self, title, ids):
        """Delete the events of a cell after confirming (one undo step)."""
        events = [e for e in (self.manager.event(i) for i in ids) if e is not None]
        if not events:
            return
        count = len(events)
        question = (f"¿Eliminar el evento «{events[0].category}» de {format_time(events[0].start_ms)}?" if count == 1
                    else f"¿Eliminar los {count} eventos de «{title}»?")
        box = QMessageBox(QMessageBox.Warning, "Eliminar eventos", question,
                          QMessageBox.Yes | QMessageBox.Cancel, self)
        box.button(QMessageBox.Yes).setText("Eliminar" if count == 1 else f"Eliminar {count}")
        box.setDefaultButton(QMessageBox.Cancel)
        box.setInformativeText("Puedes recuperarlos con Deshacer (Ctrl+Z).")
        listed = sorted(events, key=lambda e: e.start_ms)
        lines = [f"{format_time(e.start_ms)}  {e.category}" for e in listed[:30]]
        if count > 30:
            lines.append(f"… y {count - 30} más")
        if count > 1:
            box.setDetailedText("\n".join(lines))
        if box.exec() == QMessageBox.Yes:
            self.manager.remove([e.id for e in events])
