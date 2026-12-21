"""Chronological list of tagged events."""

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..models.event import DURATION, format_time
from .widgets import ElidedLabel

COLUMNS = ["Inicio", "Categoría", "Duración", "Descriptores", "📍", "✎"]


def swatch(color: str) -> QIcon:
    pixmap = QPixmap(12, 12)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


def qualifiers_text(event) -> str:
    return ", ".join(f"{k}: {v}" for k, v in event.qualifiers.items())


class EventListWidget(QWidget):
    eventSelected = Signal(object)        # event id or None
    eventActivated = Signal(str)          # double-click: jump to the event
    playRequested = Signal(list)          # event ids to play as clips
    deleteRequested = Signal(list)        # event ids
    setStartRequested = Signal(str)
    setEndRequested = Signal(str)
    detailsRequested = Signal(list)       # edit descriptors (and position) of these events
    exportRequested = Signal(list)        # event ids to export as an MP4
    focusRequested = Signal(str)          # show only this event in the player

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._items = {}

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filtrar por categoría o descriptor…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.count_label = QLabel()

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        header = self.tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setStretchLastSection(False)
        self.tree.headerItem().setToolTip(4, "Tiene posición en el campo")
        self.tree.headerItem().setToolTip(5, "Dibujos adjuntos")
        self.tree.itemSelectionChanged.connect(self._on_selection)
        # Clicking the event that is already selected (just tagged) also opens it for editing.
        self.tree.itemClicked.connect(lambda *_: self._on_selection())
        self.tree.itemDoubleClicked.connect(lambda item, _c: self.eventActivated.emit(item.data(0, Qt.UserRole)))
        self.tree.customContextMenuRequested.connect(self._context_menu)

        play = QPushButton("▶ Reproducir")
        play.setToolTip("Reproducir los eventos seleccionados como clips")
        play.clicked.connect(lambda: self.playRequested.emit(self.selected_ids() or self.visible_ids()))
        details = QPushButton("Descriptores…")
        details.setToolTip("Editar, añadir o quitar descriptores de los eventos seleccionados")
        details.clicked.connect(lambda: self.selected_ids() and self.detailsRequested.emit(self.selected_ids()))
        delete = QPushButton("Eliminar")
        delete.clicked.connect(lambda: self.selected_ids() and self.deleteRequested.emit(self.selected_ids()))
        for b in (play, details, delete):
            b.setFocusPolicy(Qt.NoFocus)

        top = QHBoxLayout()
        top.addWidget(self.filter_edit, 1)
        top.addWidget(self.count_label)
        bottom = QHBoxLayout()
        hint = ElidedLabel("Doble clic: ver el evento (los de duración se muestran solos)")
        hint.setStyleSheet("font-size: 11px; color: #555;")
        bottom.addWidget(hint, 1)
        bottom.addStretch(1)
        bottom.addWidget(play)
        bottom.addWidget(details)
        bottom.addWidget(delete)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(top)
        layout.addWidget(self.tree, 1)
        layout.addLayout(bottom)

        manager.eventsChanged.connect(self.refresh)
        self.refresh()

    # --- data ---------------------------------------------------------------

    def refresh(self):
        selected = set(self.selected_ids())
        current = self.tree.currentItem().data(0, Qt.UserRole) if self.tree.currentItem() else None
        self.tree.blockSignals(True)
        self.tree.clear()
        self._items = {}
        for event in self.manager.events():
            item = QTreeWidgetItem([
                format_time(event.start_ms),
                event.category,
                f"{event.duration_ms / 1000:.1f} s" if event.kind == DURATION else "·",
                qualifiers_text(event),
                "●" if event.location else "",
                str(len(event.drawings)) if event.drawings else "",
            ])
            item.setIcon(1, swatch(event.color))
            item.setToolTip(3, qualifiers_text(event))
            item.setData(0, Qt.UserRole, event.id)
            item.setToolTip(0, f"Pulsado en {format_time(event.timestamp_ms)}; "
                               f"{format_time(event.start_ms)} → {format_time(event.end_ms)}")
            if event.kind == DURATION:
                item.setForeground(2, QBrush(QColor("#0a84ff")))
            self.tree.addTopLevelItem(item)
            self._items[event.id] = item
            if event.id in selected:
                item.setSelected(True)
            if event.id == current:
                self.tree.setCurrentItem(item, 0, QItemSelectionModel.NoUpdate)
        self.tree.blockSignals(False)
        self._apply_filter()
        self._on_selection()

    def _apply_filter(self):
        text = self.filter_edit.text().strip().lower()
        visible = 0
        for item in self._items.values():
            hidden = bool(text) and not any(text in item.text(c).lower() for c in (1, 3))
            item.setHidden(hidden)
            visible += not hidden
        total = len(self._items)
        self.count_label.setText(f"{visible}/{total}" if text else f"{total} eventos")

    def selected_ids(self) -> list[str]:
        return [i.data(0, Qt.UserRole) for i in self.tree.selectedItems()]

    def visible_ids(self) -> list[str]:
        return [eid for eid, item in self._items.items() if not item.isHidden()]

    def select_event(self, event_id):
        item = self._items.get(event_id)
        if item is None:
            return
        self.tree.clearSelection()
        item.setSelected(True)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

    def _on_selection(self):
        ids = self.selected_ids()
        self.eventSelected.emit(ids[-1] if len(ids) == 1 else None)

    def has_focus(self) -> bool:
        return self.tree.hasFocus()

    # --- context menu -------------------------------------------------------

    def _context_menu(self, pos):
        ids = self.selected_ids()
        if not ids:
            return
        menu = QMenu(self)
        actions = [("🎬 Ver solo este evento", lambda: self.focusRequested.emit(ids[0]))] if len(ids) == 1 else []
        label = "Editar descriptores…" if len(ids) == 1 else f"Editar descriptores de {len(ids)} eventos…"
        actions.insert(0, (label, lambda: self.detailsRequested.emit(ids)))
        actions += [
            ("▶ Reproducir clip" if len(ids) == 1 else "▶ Reproducir clips", lambda: self.playRequested.emit(ids)),
            ("Ir al evento", lambda: self.eventActivated.emit(ids[0])),
        ]
        if len(ids) == 1:
            actions += [
                ("Fijar inicio en el tiempo actual", lambda: self.setStartRequested.emit(ids[0])),
                ("Fijar fin en el tiempo actual", lambda: self.setEndRequested.emit(ids[0])),
            ]
        actions.append(("Exportar clips a MP4…", lambda: self.exportRequested.emit(ids)))
        actions.append(("Eliminar", lambda: self.deleteRequested.emit(ids)))
        for text, slot in actions:
            action = QAction(text, menu)
            action.triggered.connect(slot)
            menu.addAction(action)
        menu.exec(self.tree.viewport().mapToGlobal(pos))
