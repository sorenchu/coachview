"""Drag-and-drop designer for tagging dashboards."""

from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..models.dashboard import (
    DESCRIPTOR,
    ELEMENT_TYPES,
    EVENT_DURATION,
    EVENT_TOGGLE,
    LABEL,
    NO_EVENTS,
    NUMBER,
    PITCH,
    TYPE_NAMES,
    Dashboard,
    DescriptorOption,
    new_element,
)
from ..core.library import LibraryError
from ..models.pitch import DEFAULTS as PITCH_DEFAULTS
from ..models.pitch import RUGBY, SPORTS
from .dashboard_panel import duration_caption, text_color_for
from .pitch import paint_pitch, pitch_rect

MIME_TYPE = "application/x-coachview-element"
TEMPLATE_FILTER = "Plantillas de tablero (*.json);;Todos los archivos (*)"
CANVAS_SIZE = QRectF(0, 0, 1200, 1000)
SELECTION = QColor("#0a84ff")


def normalize_key(text: str) -> str:
    seq = QKeySequence(text.strip())
    return seq.toString(QKeySequence.PortableText) if not seq.isEmpty() else ""


def snap(value: float, grid: int) -> int:
    return int(round(value / grid) * grid)


# --- canvas -----------------------------------------------------------------

class GridScene(QGraphicsScene):
    def __init__(self, editor):
        super().__init__(CANVAS_SIZE)
        self.editor = editor

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, QColor("#fafafa"))
        grid = self.editor.dashboard.grid
        painter.setPen(QPen(QColor("#e3e3e3"), 0))
        left = int(rect.left()) - int(rect.left()) % grid
        top = int(rect.top()) - int(rect.top()) % grid
        x = left
        while x < rect.right():
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            x += grid
        y = top
        while y < rect.bottom():
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += grid


class ResizeHandle(QGraphicsItem):
    SIZE = 10

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setCursor(Qt.SizeFDiagCursor)
        self.setZValue(1)

    def boundingRect(self):
        return QRectF(0, 0, self.SIZE, self.SIZE)

    def paint(self, painter, option, widget=None):
        if self.owner.isSelected():
            painter.setPen(QPen(SELECTION, 1))
            painter.setBrush(Qt.white)
            painter.drawRect(self.boundingRect())

    def mousePressEvent(self, event):
        event.accept()

    def mouseMoveEvent(self, event):
        grid = self.owner.editor.dashboard.grid
        local = event.scenePos() - self.owner.scenePos()
        self.owner.resize_to(max(2 * grid, snap(local.x(), grid)), max(grid, snap(local.y(), grid)))

    def mouseReleaseEvent(self, event):
        self.owner.editor.mark_dirty()


class ElementItem(QGraphicsObject):
    """Preview of a dashboard element; moves and resizes on the grid."""

    def __init__(self, element, editor):
        super().__init__()
        self.element = element
        self.editor = editor
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable
                      | QGraphicsItem.ItemSendsGeometryChanges)
        self.setPos(element.x, element.y)
        self.handle = ResizeHandle(self)
        self._place_handle()

    def boundingRect(self):
        return QRectF(0, 0, self.element.w, self.element.h)

    def resize_to(self, w, h):
        if (w, h) == (self.element.w, self.element.h):
            return
        self.prepareGeometryChange()
        self.element.w, self.element.h = int(w), int(h)
        self._place_handle()
        self.editor.element_geometry_changed(self)

    def _place_handle(self):
        s = ResizeHandle.SIZE
        self.handle.setPos(self.element.w - s, self.element.h - s)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange:
            grid = self.editor.dashboard.grid
            return QPointF(max(0, snap(value.x(), grid)), max(0, snap(value.y(), grid)))
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.element.x, self.element.y = int(self.pos().x()), int(self.pos().y())
            self.editor.element_geometry_changed(self)
        return super().itemChange(change, value)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.editor.mark_dirty()

    def paint(self, painter, option, widget=None):
        e = self.element
        rect = self.boundingRect().adjusted(1, 1, -1, -1)
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor(e.color)
        if e.is_event:
            painter.setPen(QPen(color.darker(130), 1))
            painter.setBrush(color)
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor(text_color_for(color)))
            font = QFont()
            font.setBold(True)
            painter.setFont(font)
            text = e.label + (f"\n{duration_caption(e)}" if e.type in (EVENT_DURATION, EVENT_TOGGLE) else "")
            painter.drawText(rect, Qt.AlignCenter | Qt.TextWordWrap, text)
            if e.hotkey:
                self._badge(painter, rect, e.hotkey)
        elif e.type == DESCRIPTOR:
            self._paint_descriptor(painter, rect, color)
        elif e.type == PITCH:
            paint_pitch(painter, pitch_rect(rect, e.pitch_spec(), 2), e.pitch_spec(), color)
        else:
            painter.setPen(color)
            font = QFont()
            font.setBold(True)
            font.setPointSize(11)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignLeft | Qt.AlignBottom, e.label)
            painter.setPen(QPen(color, 2))
            painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        if self.isSelected():
            painter.setPen(QPen(SELECTION, 2, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.boundingRect().adjusted(1, 1, -1, -1))

    def _badge(self, painter, rect, text):
        font = QFont()
        font.setPointSize(8)
        font.setBold(True)
        painter.setFont(font)
        w = painter.fontMetrics().horizontalAdvance(text) + 8
        badge = QRectF(rect.right() - w - 3, rect.top() + 3, w, 15)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 120))
        painter.drawRoundedRect(badge, 3, 3)
        painter.setPen(Qt.white)
        painter.drawText(badge, Qt.AlignCenter, text)

    def _paint_descriptor(self, painter, rect, color):
        e = self.element
        painter.setPen(QPen(QColor("#c8c8c8"), 1))
        painter.setBrush(QColor("#ffffff"))
        painter.drawRoundedRect(rect, 4, 4)
        font = QFont()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(color)
        title = QRectF(rect.left() + 6, rect.top() + 2, rect.width() - 12, 18)
        painter.drawText(title, Qt.AlignLeft | Qt.AlignVCenter, e.label)
        if e.applies_to:
            names = [b.label for b in self.editor.dashboard.event_buttons() if b.id in e.applies_to] or ["ningún evento"]
            small = QFont()
            small.setPointSize(7)
            painter.setFont(small)
            painter.setPen(QColor("#666"))
            painter.drawText(title, Qt.AlignRight | Qt.AlignVCenter, "solo: " + ", ".join(names))
            painter.setFont(font)
        body = QRectF(rect.left() + 4, rect.top() + 22, rect.width() - 8, rect.height() - 26)
        if e.display == NUMBER:
            box = QRectF(body.left(), body.top(), min(body.width(), 140), min(24, body.height()))
            painter.setPen(QPen(QColor("#9a9a9a"), 1))
            painter.setBrush(QColor("#f4f4f4"))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor("#444"))
            painter.drawText(box.adjusted(6, 0, -6, 0), Qt.AlignLeft | Qt.AlignVCenter,
                             f"Número  {e.min_value} – {e.max_value}  ⇅")
            return
        if e.display == "dropdown":
            box = QRectF(body.left(), body.top(), body.width(), min(24, body.height()))
            painter.setPen(QPen(QColor("#9a9a9a"), 1))
            painter.setBrush(QColor("#f4f4f4"))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor("#444"))
            painter.drawText(box.adjusted(6, 0, -6, 0), Qt.AlignLeft | Qt.AlignVCenter,
                             "▾  " + " / ".join(o.label for o in e.options[:3]) + ("…" if len(e.options) > 3 else ""))
            return
        if not e.options:
            return
        columns = max(1, e.w // 90)
        rows = (len(e.options) + columns - 1) // columns
        cw = body.width() / columns
        ch = body.height() / rows
        font.setPointSize(8)
        painter.setFont(font)
        for i, option in enumerate(e.options):
            cell = QRectF(body.left() + (i % columns) * cw, body.top() + (i // columns) * ch, cw, ch).adjusted(2, 2, -2, -2)
            painter.setPen(QPen(color.darker(130), 1))
            painter.setBrush(color)
            painter.drawRoundedRect(cell, 4, 4)
            painter.setPen(QColor(text_color_for(color)))
            text = option.label + (f" [{option.hotkey}]" if option.hotkey else "")
            painter.drawText(cell, Qt.AlignCenter | Qt.TextWordWrap, text)


class EditorView(QGraphicsView):
    def __init__(self, editor, scene):
        super().__init__(scene)
        self.editor = editor
        self.setAcceptDrops(True)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setRenderHint(QPainter.Antialiasing)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_TYPE):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MIME_TYPE):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if not event.mimeData().hasFormat(MIME_TYPE):
            return super().dropEvent(event)
        type_ = bytes(event.mimeData().data(MIME_TYPE)).decode()
        pos = self.mapToScene(event.position().toPoint())
        self.editor.add_element(type_, pos)
        event.acceptProposedAction()


class Palette(QListWidget):
    """Element types; drag one onto the canvas (or double-click to add it)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setIconSize(QSize(22, 22))
        for type_ in ELEMENT_TYPES:
            sample = new_element(type_, 0, 0, 20)
            pixmap = QPixmap(22, 22)
            pixmap.fill(QColor(sample.color))
            item = QListWidgetItem(QIcon(pixmap), TYPE_NAMES[type_])
            item.setData(Qt.UserRole, type_)
            self.addItem(item)

    def mimeData(self, items):
        data = QMimeData()
        if items:
            data.setData(MIME_TYPE, QByteArray(items[0].data(Qt.UserRole).encode()))
        return data

    def mimeTypes(self):
        return [MIME_TYPE]


# --- properties -------------------------------------------------------------

class HotkeyEdit(QWidget):
    changed = Signal(str)

    def __init__(self, key="", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QKeySequenceEdit(QKeySequence(key))
        self.edit.setMaximumSequenceLength(1)
        self.edit.editingFinished.connect(self._emit)
        clear = QPushButton("Quitar")
        clear.clicked.connect(self._clear)
        layout.addWidget(self.edit, 1)
        layout.addWidget(clear)

    def _clear(self):
        self.edit.clear()
        self.changed.emit("")

    def _emit(self):
        self.changed.emit(self.edit.keySequence().toString(QKeySequence.PortableText))


class PropertiesPanel(QWidget):
    changed = Signal()

    def __init__(self, parent=None, dashboard_provider=None):
        super().__init__(parent)
        self.element = None
        self.dashboard_provider = dashboard_provider or (lambda: None)
        self.layout_ = QVBoxLayout(self)
        self.title = QLabel()
        self.layout_.addWidget(self.title)
        self.form_host = QWidget()
        self.layout_.addWidget(self.form_host, 1)
        self.set_element(None)

    def set_element(self, element):
        self.element = element
        self.form_host.deleteLater()
        self.form_host = QWidget()
        self.layout_.addWidget(self.form_host, 1)
        self.form_host.show()
        form = QFormLayout(self.form_host)
        if element is None:
            self.title.setText("<b>Propiedades</b><br><i>Selecciona un elemento del tablero.</i>")
            return
        self.title.setText(f"<b>{TYPE_NAMES[element.type]}</b>")

        name = QLineEdit(element.label)
        name.textEdited.connect(lambda t: self._set("label", t))
        form.addRow("Nombre:", name)

        self.color_button = QPushButton()
        self._show_color()
        self.color_button.clicked.connect(self._pick_color)
        form.addRow("Color:", self.color_button)

        if element.is_event:
            hotkey = HotkeyEdit(element.hotkey)
            hotkey.changed.connect(lambda k: self._set("hotkey", k))
            form.addRow("Tecla:", hotkey)
            form.addRow(self._asked_descriptors(element))
        if element.type == EVENT_TOGGLE:
            group = QLineEdit(element.group)
            group.setPlaceholderText("Opcional, p. ej. «Posesión»")
            group.setToolTip("Al iniciar una grabación se terminan las demás del mismo grupo")
            group.textEdited.connect(lambda t: self._set("group", t.strip()))
            form.addRow("Grupo exclusivo:", group)
            form.addRow(QLabel("<small>Primera pulsación: inicio. Segunda pulsación: fin.</small>"))
        if element.type in (EVENT_DURATION, EVENT_TOGGLE):
            labels = (("lead_ms", "Tiempo previo (s):"), ("lag_ms", "Tiempo posterior (s):"))
            if element.type == EVENT_TOGGLE:
                labels = (("lead_ms", "Margen antes del inicio (s):"), ("lag_ms", "Margen tras el fin (s):"))
            for attr, label in labels:
                spin = QDoubleSpinBox()
                spin.setRange(0, 600)
                spin.setSingleStep(0.5)
                spin.setDecimals(1)
                spin.setValue(getattr(element, attr) / 1000)
                spin.valueChanged.connect(lambda v, a=attr: self._set(a, round(v * 1000)))
                form.addRow(label, spin)
        if element.type == DESCRIPTOR:
            display = QComboBox()
            display.addItem("Botones", "buttons")
            display.addItem("Desplegable", "dropdown")
            display.addItem("Número", NUMBER)
            display.setCurrentIndex(max(0, display.findData(element.display)))

            def change_display(i):
                self._set("display", display.itemData(i))
                self.set_element(element)  # number and list descriptors have different settings

            display.currentIndexChanged.connect(change_display)
            form.addRow("Tipo:", display)
            if element.display == NUMBER:
                for attr, label in (("min_value", "Mínimo:"), ("max_value", "Máximo:")):
                    spin = QSpinBox()
                    spin.setRange(-999, 999)
                    spin.setValue(getattr(element, attr))
                    spin.valueChanged.connect(lambda v, a=attr: self._set(a, v))
                    form.addRow(label, spin)
            else:
                form.addRow(self._options_editor(element))
        if element.type in (DESCRIPTOR, PITCH):
            form.addRow(self._asked_in(element))
        if element.type == PITCH:
            sport = QComboBox()
            for key, name in SPORTS.items():
                sport.addItem(name, key)
            sport.setCurrentIndex(max(0, sport.findData(element.sport)))
            form.addRow("Deporte:", sport)
            spins = {}
            for attr, label, low, high in (("length_m", "Largo entre líneas de marca (m):", 10, 200),
                                           ("width_m", "Ancho (m):", 10, 150),
                                           ("in_goal_m", "Zona de marca (m):", 0, 30)):
                spin = QDoubleSpinBox()
                spin.setRange(low, high)
                spin.setValue(getattr(element, attr))
                spin.valueChanged.connect(lambda v, a=attr: self._set(a, v))
                form.addRow(label, spin)
                spins[attr] = spin
            spins["in_goal_m"].setEnabled(element.sport == RUGBY)

            def change_sport(index):
                key = sport.itemData(index)
                element.sport = key
                # Switching sport resets the dimensions to that sport's standard pitch.
                for attr, value in zip(("length_m", "width_m", "in_goal_m"), PITCH_DEFAULTS[key]):
                    spins[attr].blockSignals(True)
                    spins[attr].setValue(value)
                    spins[attr].blockSignals(False)
                    setattr(element, attr, value)
                spins["in_goal_m"].setEnabled(key == RUGBY)
                self.changed.emit()

            sport.currentIndexChanged.connect(change_sport)
        if element.type == LABEL:
            form.addRow(QLabel("<i>Texto de sección, sin función de etiquetado.</i>"))

    # --- which events ask for which descriptors -----------------------------

    def _asked_in(self, element):
        """Descriptor/pitch side: every event, or only the ticked ones."""
        dashboard = self.dashboard_provider()
        box = QGroupBox("Se pide en")
        layout = QVBoxLayout(box)
        events = dashboard.event_buttons() if dashboard else []
        every = QRadioButton("Todos los eventos")
        only = QRadioButton("Solo en estos eventos:")
        every.setChecked(not element.applies_to)
        only.setChecked(bool(element.applies_to))
        layout.addWidget(every)
        layout.addWidget(only)
        checks = []
        for event in events:
            check = QCheckBox(event.label or "(sin nombre)")
            check.setChecked(event.id in element.applies_to)
            check.setEnabled(bool(element.applies_to))
            check.toggled.connect(lambda _on: update())
            check.setProperty("event_id", event.id)
            layout.addWidget(check)
            checks.append(check)
        if not events:
            layout.addWidget(QLabel("<i>El tablero aún no tiene eventos.</i>"))

        def update():
            if every.isChecked():
                element.applies_to = []
            else:
                element.applies_to = [c.property("event_id") for c in checks if c.isChecked()] or [NO_EVENTS]
            for c in checks:
                c.setEnabled(only.isChecked())
            self.changed.emit()

        every.toggled.connect(lambda _on: update())
        return box

    def _asked_descriptors(self, element):
        """Event side: tick the descriptors (and pitch) this event asks for."""
        dashboard = self.dashboard_provider()
        box = QGroupBox("Descriptores que pide")
        layout = QVBoxLayout(box)
        items = (dashboard.descriptors() + ([dashboard.pitch()] if dashboard.pitch() else [])) if dashboard else []
        for item in items:
            name = item.label + (" (campo)" if item.type == PITCH else "")
            check = QCheckBox(name)
            check.setChecked(Dashboard.applies(item, element))
            check.setToolTip("Sin marcar: este evento no lo pide" if item.applies_to
                             else "Ahora se pide en todos los eventos")
            check.toggled.connect(lambda on, d=item: (dashboard.set_applies(d, element.id, on), self.changed.emit()))
            layout.addWidget(check)
        if not items:
            layout.addWidget(QLabel("<i>El tablero aún no tiene descriptores.</i>"))
        return box

    def _set(self, attr, value):
        setattr(self.element, attr, value)
        self.changed.emit()

    def _show_color(self):
        pixmap = QPixmap(40, 16)
        pixmap.fill(QColor(self.element.color))
        self.color_button.setIcon(QIcon(pixmap))
        self.color_button.setText(self.element.color)

    def _pick_color(self):
        color = QColorDialog.getColor(QColor(self.element.color), self, "Color del elemento")
        if color.isValid():
            self.element.color = color.name()
            self._show_color()
            self.changed.emit()

    def _options_editor(self, element):
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Opciones (doble clic para editar; la tecla es opcional):"))
        table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(["Opción", "Tecla"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.verticalHeader().setVisible(False)
        layout.addWidget(table)

        def fill():
            table.blockSignals(True)
            table.setRowCount(len(element.options))
            for row, option in enumerate(element.options):
                table.setItem(row, 0, QTableWidgetItem(option.label))
                table.setItem(row, 1, QTableWidgetItem(option.hotkey))
            table.blockSignals(False)

        def read():
            options = []
            for row in range(table.rowCount()):
                label = (table.item(row, 0).text() if table.item(row, 0) else "").strip()
                key = normalize_key(table.item(row, 1).text() if table.item(row, 1) else "")
                if label:
                    options.append(DescriptorOption(label, key))
            element.options = options
            fill()
            self.changed.emit()

        def add():
            element.options.append(DescriptorOption(f"Opción {len(element.options) + 1}"))
            fill()
            self.changed.emit()

        def remove():
            row = table.currentRow()
            if 0 <= row < len(element.options):
                del element.options[row]
                fill()
                self.changed.emit()

        def move(delta):
            row = table.currentRow()
            target = row + delta
            if 0 <= row < len(element.options) and 0 <= target < len(element.options):
                opts = element.options
                opts[row], opts[target] = opts[target], opts[row]
                fill()
                table.setCurrentCell(target, 0)
                self.changed.emit()

        fill()
        table.itemChanged.connect(lambda _item: read())
        buttons = QHBoxLayout()
        for text, slot in (("Añadir", add), ("Quitar", remove), ("↑", lambda: move(-1)), ("↓", lambda: move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        layout.addLayout(buttons)
        return box


# --- window -----------------------------------------------------------------

class DashboardEditor(QMainWindow):
    """Edits a copy of a library dashboard; `applied` hands the result to the analysis view."""

    applied = Signal(object, object)  # Dashboard, library path or None
    saved = Signal(object)            # library path

    def __init__(self, dashboard: Dashboard, path, library, reserved_keys=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("Editor de tableros")
        self.resize(1250, 800)
        self.library = library
        self.reserved_keys = set(reserved_keys)
        self.dashboard = dashboard.copy()
        self.path = Path(path) if path else None
        self.dirty = False
        self.items = {}

        self.scene = GridScene(self)
        self.view = EditorView(self, self.scene)
        self.scene.selectionChanged.connect(self._on_selection)

        self.palette = Palette()
        self.palette.itemDoubleClicked.connect(lambda item: self.add_element(item.data(Qt.UserRole)))
        palette_box = QWidget()
        pl = QVBoxLayout(palette_box)
        pl.setContentsMargins(4, 4, 4, 4)
        pl.addWidget(QLabel("<b>Elementos</b><br><small>Arrástralos a la rejilla</small>"))
        pl.addWidget(self.palette)
        self.name_edit = QLineEdit(self.dashboard.name)
        self.name_edit.textEdited.connect(self._rename)
        pl.addWidget(QLabel("Nombre del tablero:"))
        pl.addWidget(self.name_edit)

        self.properties = PropertiesPanel(dashboard_provider=lambda: self.dashboard)
        self.properties.changed.connect(self._on_properties_changed)

        splitter = QSplitter()
        splitter.addWidget(palette_box)
        splitter.addWidget(self.view)
        splitter.addWidget(self.properties)
        splitter.setSizes([200, 750, 300])
        self.setCentralWidget(splitter)
        self._build_toolbar()
        self._load_items()
        self._update_title()

    def _build_toolbar(self):
        bar = QToolBar("Tablero")
        self.addToolBar(bar)

        def action(text, slot, shortcut=None, tip=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(tip)
            a.triggered.connect(slot)
            bar.addAction(a)
            return a

        action("Guardar", self.save, "Ctrl+S", "Guardar en la biblioteca de tableros")
        action("Guardar como nuevo…", self.save_as_new, "Ctrl+Shift+S",
               "Guardar una copia con otro nombre en la biblioteca")
        bar.addSeparator()
        action("Duplicar", self.duplicate_selected, "Ctrl+D")
        action("Eliminar", self.delete_selected, QKeySequence(QKeySequence.Delete).toString())
        bar.addSeparator()
        bar.addWidget(QLabel(" Rejilla: "))
        self.grid_spin = QSpinBox()
        self.grid_spin.setRange(5, 50)
        self.grid_spin.setSuffix(" px")
        self.grid_spin.setValue(self.dashboard.grid)
        self.grid_spin.valueChanged.connect(self._set_grid)
        bar.addWidget(self.grid_spin)
        bar.addSeparator()
        apply = action("✔ Usar en el análisis", self.apply, "Ctrl+Return",
                       "Usar este tablero en la vista de análisis")
        font = apply.font()
        font.setBold(True)
        apply.setFont(font)

    # --- elements -----------------------------------------------------------

    def _load_items(self):
        self.scene.clear()
        self.items = {}
        for element in self.dashboard.elements:
            self._add_item(element)
        self.properties.set_element(None)
        QTimer.singleShot(0, self._scroll_to_origin)

    def _scroll_to_origin(self):
        """Start at the top-left corner (Qt centres a scene larger than the view by default)."""
        for bar in (self.view.horizontalScrollBar(), self.view.verticalScrollBar()):
            bar.setValue(bar.minimum())

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._scroll_to_origin)

    def _add_item(self, element):
        item = ElementItem(element, self)
        self.scene.addItem(item)
        self.items[element.id] = item
        return item

    def add_element(self, type_, pos: QPointF = None):
        grid = self.dashboard.grid
        if pos is None:
            bottom = max((e.y + e.h for e in self.dashboard.elements), default=0)
            pos = QPointF(0, bottom + (grid if self.dashboard.elements else 0))
        element = new_element(type_, max(0, snap(pos.x(), grid)), max(0, snap(pos.y(), grid)), grid)
        existing = {e.label for e in self.dashboard.elements}
        base, n = element.label, 2
        while element.label in existing:
            element.label = f"{base} {n}"
            n += 1
        self.dashboard.elements.append(element)
        item = self._add_item(element)
        self.scene.clearSelection()
        item.setSelected(True)
        self.mark_dirty()
        return element

    def selected_elements(self):
        return [i.element for i in self.scene.selectedItems() if isinstance(i, ElementItem)]

    def delete_selected(self):
        for element in self.selected_elements():
            self.scene.removeItem(self.items.pop(element.id))
            self.dashboard.elements.remove(element)
            self.mark_dirty()
        self.dashboard.clean_applies_to()
        for item in self.items.values():
            item.update()

    def duplicate_selected(self):
        grid = self.dashboard.grid
        new_items = []
        for element in self.selected_elements():
            copy = element.copy()
            copy.id = new_element(copy.type, 0, 0, grid).id
            copy.x += grid
            copy.y += grid
            copy.label += " (copia)"
            copy.hotkey = ""
            for o in copy.options:
                o.hotkey = ""
            self.dashboard.elements.append(copy)
            new_items.append(self._add_item(copy))
        if new_items:
            self.scene.clearSelection()
            for item in new_items:
                item.setSelected(True)
            self.mark_dirty()

    def element_geometry_changed(self, item):
        item.update()

    def _on_selection(self):
        try:
            selected = self.selected_elements()
        except RuntimeError:
            return  # the scene is being destroyed with the window
        self.properties.set_element(selected[0] if len(selected) == 1 else None)

    def _on_properties_changed(self):
        element = self.properties.element
        if element is not None and element.id in self.items:
            self.items[element.id].update()
        self.mark_dirty()

    def _set_grid(self, value):
        self.dashboard.grid = value
        self.scene.update()
        self.mark_dirty()

    def _rename(self, text):
        self.dashboard.name = text
        self.mark_dirty()

    # --- files --------------------------------------------------------------

    def mark_dirty(self):
        self.dirty = True
        self._update_title()

    def _update_title(self):
        name = self.path.name if self.path else "sin guardar"
        self.setWindowTitle(f"Editor de tableros — {self.dashboard.name} ({name}){' •' if self.dirty else ''}")

    def _confirm_problems(self, action_text) -> bool:
        problems = self.dashboard.validate(self.reserved_keys)
        if not problems:
            return True
        answer = QMessageBox.warning(
            self, "Revisa el tablero",
            "Se han encontrado estos problemas:\n\n• " + "\n• ".join(problems)
            + f"\n\n¿{action_text} igualmente?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def _confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self, "Cambios sin guardar", "El tablero tiene cambios sin guardar. ¿Quieres guardarlos?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.save()
        return answer == QMessageBox.Discard

    def _name_conflict(self) -> bool:
        other = self.library.find(self.dashboard.name)
        if other is not None and self.path is None:
            # A dashboard that came from an analysis file: offer to replace the library copy.
            answer = QMessageBox.question(
                self, "Nombre en uso",
                f"Ya hay un tablero llamado «{self.dashboard.name}» en la biblioteca. ¿Sobrescribirlo?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer == QMessageBox.Yes:
                self.path = other
                return False
            return True
        if other is not None and other.resolve() != self.path.resolve():
            QMessageBox.warning(self, "Nombre en uso",
                                f"Ya hay otro tablero llamado «{self.dashboard.name}» en la biblioteca. "
                                "Cambia el nombre del tablero.")
            return True
        return False

    def save(self) -> bool:
        """Write to this dashboard's library file (creating one if it has none)."""
        if not self.dashboard.name.strip():
            QMessageBox.warning(self, "Guardar tablero", "El tablero necesita un nombre.")
            return False
        self.dashboard.clean_applies_to()
        if not self._confirm_problems("Guardar") or self._name_conflict():
            return False
        in_library = self.path is not None and self.path.parent.resolve() == self.library.directory.resolve()
        try:
            self.path = self.library.save(self.dashboard, self.path if in_library else None)
        except OSError as exc:
            QMessageBox.critical(self, "Error al guardar", f"No se pudo guardar el tablero:\n{exc}")
            return False
        self.dirty = False
        self._update_title()
        self.statusBar().showMessage(f"Tablero «{self.dashboard.name}» guardado", 5000)
        self.saved.emit(self.path)
        return True

    def save_as_new(self) -> bool:
        name, ok = QInputDialog.getText(self, "Guardar como nuevo tablero", "Nombre del nuevo tablero:",
                                        text=self.library.unique_name(f"{self.dashboard.name} (copia)"))
        if not ok or not name.strip():
            return False
        try:
            path = self.library.create(name, self.dashboard)
        except (LibraryError, OSError) as exc:
            QMessageBox.warning(self, "Guardar como nuevo tablero", str(exc))
            return False
        self.dashboard = self.library.load(path)
        self.path = path
        self.name_edit.setText(self.dashboard.name)
        self._load_items()
        self.dirty = False
        self._update_title()
        self.saved.emit(path)
        return True

    def apply(self):
        self.dashboard.clean_applies_to()
        if not self._confirm_problems("Usar el tablero"):
            return
        self.applied.emit(self.dashboard.copy(), self.path)
        self.statusBar().showMessage("Tablero aplicado a la vista de análisis", 5000)

    def closeEvent(self, event):
        if self._confirm_discard():
            # The scene is destroyed with the window; stop reacting to its last selection change.
            self.scene.selectionChanged.disconnect(self._on_selection)
            event.accept()
        else:
            event.ignore()
