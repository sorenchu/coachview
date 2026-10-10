"""List of every drawing, showing whether it belongs to an event's clip or to the video
in general; drawings can be opened for editing, have their on-screen time changed, or be
deleted at any moment."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.annotations import HOLD_ALWAYS, HOLD_FRAME, MeasurementAnnotation, TextAnnotation, TrackMixin
from ..models.event import format_time
from .toolbars import HOLD_CHOICES

ALL, IN_CLIPS, GENERAL = "all", "clips", "general"
GENERAL_TEXT = "Vídeo general"


def swatch(color) -> QIcon:
    pixmap = QPixmap(12, 12)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


def on_screen_text(item, frame_time) -> str:
    if isinstance(item, TrackMixin):
        if item.end_frame is not None:
            return f"sigue al jugador hasta {format_time(frame_time(item.end_frame))}"
        return f"sigue al jugador (calculado hasta {format_time(frame_time(item.last_known_frame()))})"
    hold = item.style().hold_ms
    if hold == HOLD_FRAME:
        return "solo su fotograma"
    if hold == HOLD_ALWAYS:
        return "hasta ocultarlo"
    return f"{hold / 1000:g} s"


def detail_text(item) -> str:
    if isinstance(item, TextAnnotation):
        return f"«{item.toPlainText()}»"
    if isinstance(item, MeasurementAnnotation):
        return item.label_text()
    return ""


class DrawingListWidget(QWidget):
    editRequested = Signal(object)      # drawing item: go to it and select it

    COLUMNS = ["Momento", "Dibujo", "Asociado a", "En pantalla", ""]
    ASSOCIATION = 2

    def __init__(self, view, events, frame_time, parent=None):
        super().__init__(parent)
        self.view = view
        self.events = events
        self.frame_time = frame_time   # frame -> ms
        self._items = {}               # QTreeWidgetItem id -> drawing
        self._syncing = False

        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Todos los dibujos", ALL)
        self.filter_combo.addItem("Solo los de clips de eventos", IN_CLIPS)
        self.filter_combo.addItem("Solo los del vídeo general", GENERAL)
        self.filter_combo.currentIndexChanged.connect(lambda _: self.refresh())
        self.count_label = QLabel()

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(self.COLUMNS))
        self.tree.setHeaderLabels(self.COLUMNS)
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        header = self.tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(self.ASSOCIATION, QHeaderView.Stretch)
        header.setStretchLastSection(False)
        self.tree.itemDoubleClicked.connect(lambda item, _c: self._edit(item))
        self.tree.customContextMenuRequested.connect(self._context_menu)

        edit = QPushButton("Editar")
        edit.setToolTip("Ir al dibujo y seleccionarlo para moverlo o cambiarlo (doble clic)")
        edit.clicked.connect(lambda: self._edit(self.tree.currentItem()))
        delete = QPushButton("Eliminar")
        delete.clicked.connect(self.delete_selected)
        for b in (edit, delete):
            b.setFocusPolicy(Qt.NoFocus)

        top = QHBoxLayout()
        top.addWidget(self.filter_combo, 1)
        top.addWidget(self.count_label)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(edit)
        bottom.addWidget(delete)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(top)
        layout.addWidget(self.tree, 1)
        layout.addLayout(bottom)

        view.annotationsChanged.connect(self.refresh)
        events.eventsChanged.connect(self.refresh)
        view.scene().selectionChanged.connect(self._on_view_selection)
        self.refresh()

    # --- data ---------------------------------------------------------------

    def _owners(self) -> dict:
        """{drawing id: [events whose clip contains it]}."""
        owners = {}
        for event in self.events.events():
            for uid in event.drawings:
                owners.setdefault(uid, []).append(event)
        return owners

    def refresh(self):
        selected = set(map(id, self.selected_drawings()))
        owners = self._owners()
        mode = self.filter_combo.currentData()
        drawings = sorted(self.view.all_annotations(), key=lambda d: (d.frame, d.kind_label()))
        self._syncing = True
        self.tree.clear()
        self._items = {}
        shown = 0
        for drawing in drawings:
            linked = owners.get(drawing.uid, [])
            if (mode == IN_CLIPS and not linked) or (mode == GENERAL and linked):
                continue
            association = (", ".join(f"{e.category} {format_time(e.start_ms)}" for e in linked)
                           if linked else GENERAL_TEXT)
            row = QTreeWidgetItem([
                format_time(self.frame_time(drawing.frame)),
                drawing.kind_label(),
                association,
                on_screen_text(drawing, self.frame_time),
                detail_text(drawing),
            ])
            row.setIcon(1, swatch(drawing.style().color))
            if linked:
                row.setIcon(self.ASSOCIATION, swatch(linked[0].color))
            else:
                row.setForeground(self.ASSOCIATION, QBrush(QColor("#888")))
            row.setToolTip(self.ASSOCIATION, "Está dentro del clip de: " + association if linked
                           else "No cae dentro del clip de ningún evento")
            self.tree.addTopLevelItem(row)
            self._items[id(row)] = drawing
            if id(drawing) in selected:
                row.setSelected(True)
            shown += 1
        self._syncing = False
        total = len(drawings)
        self.count_label.setText(f"{shown}/{total}" if mode != ALL else f"{total} dibujos")

    def drawing_for(self, row):
        return self._items.get(id(row)) if row is not None else None

    def selected_drawings(self) -> list:
        return [d for d in (self.drawing_for(r) for r in self.tree.selectedItems()) if d is not None]

    # --- actions ------------------------------------------------------------

    def _edit(self, row):
        drawing = self.drawing_for(row)
        if drawing is not None:
            self.editRequested.emit(drawing)

    def delete_selected(self):
        drawings = self.selected_drawings()
        if drawings:
            self.view.delete_items(drawings, "Eliminar dibujo" if len(drawings) == 1
                                   else f"Eliminar {len(drawings)} dibujos")

    def set_hold(self, hold_ms):
        self.view.style_items(self.selected_drawings(), {"hold_ms": hold_ms})

    def _context_menu(self, pos):
        drawings = self.selected_drawings()
        if not drawings:
            return
        menu = QMenu(self)
        if len(drawings) == 1:
            menu.addAction("Editar (ir al dibujo)", lambda: self.editRequested.emit(drawings[0]))
        if any(not isinstance(d, TrackMixin) for d in drawings):
            hold = menu.addMenu("En pantalla")
            for value, text in HOLD_CHOICES:
                action = QAction(text, hold)
                action.triggered.connect(lambda _=False, v=value: self.set_hold(v))
                hold.addAction(action)
        menu.addSeparator()
        menu.addAction("Eliminar" if len(drawings) == 1 else f"Eliminar {len(drawings)} dibujos", self.delete_selected)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # --- selection sync with the video ---------------------------------------

    def _on_view_selection(self):
        if self._syncing:
            return
        try:
            chosen = set(map(id, self.view.selected_annotations()))
        except RuntimeError:
            return  # the scene is being destroyed
        self._syncing = True
        for i in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(i)
            drawing = self.drawing_for(row)
            row.setSelected(drawing is not None and id(drawing) in chosen)
            if row.isSelected():
                self.tree.scrollToItem(row)
        self._syncing = False

    def has_focus(self) -> bool:
        return self.tree.hasFocus()
