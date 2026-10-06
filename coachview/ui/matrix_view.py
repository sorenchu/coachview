"""Event matrix: categories × descriptor values, each cell opens a playlist."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import stats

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
        self.table.setToolTip("Haz clic en una celda para crear una lista de reproducción con sus clips")

        top = QHBoxLayout()
        top.addWidget(QLabel("Columnas:"))
        top.addWidget(self.columns_combo)
        top.addStretch(1)
        top.addWidget(QLabel("<small>Clic en una celda → lista de clips</small>"))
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

    def _on_cell(self, row, column):
        cell = self._cells.get((row, column))
        if cell:
            self.playlistRequested.emit(*cell)
