"""Drawing tools and style controls of the side panel's "Dibujo" mode."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.annotations import HOLD_ALWAYS, HOLD_EVENT, HOLD_FRAME, Style
from .tool_icons import tool_icon

# tool id -> (short name, instructions, Shift+key)
TOOL_INFO = {
    "select": ("Seleccionar", "Seleccionar, mover y editar dibujos", "V"),
    "pen": ("Lápiz", "Lápiz a mano alzada", "P"),
    "line": ("Línea", "Línea recta; luego puedes curvarla con su punto naranja", "L"),
    "arrow": ("Flecha", "Flecha recta; luego puedes curvarla con su punto naranja", "A"),
    "rect": ("Rectángulo", "Rectángulo (Mayús: cuadrado)", "R"),
    "ellipse": ("Elipse", "Elipse (Mayús: círculo)", "E"),
    "polygon": ("Polígono", "Polígono: un clic por vértice; doble clic o Intro para cerrar", "G"),
    "spotlight": ("Foco", "Foco: oscurece todo menos el círculo", "F"),
    "spotlight_polygon": ("Foco libre", "Foco con forma libre: oscurece todo menos el polígono", "H"),
    "track": ("Seguir jugador", "Círculo que sigue a un jugador al reproducir", "J"),
    "track_spotlight": ("Foco que sigue", "Foco que sigue a un jugador al reproducir", "K"),
    "text": ("Texto", "Etiqueta de texto", "T"),
    "calibrate": ("Calibrar", "Calibrar la escala con una distancia conocida", "C"),
    "distance": ("Distancia", "Medir una distancia", "D"),
    "angle": ("Ángulo", "Medir un ángulo con tres clics", "N"),
    "area": ("Área", "Medir un área / cobertura", "M"),
}

# Order of the tool grid (4 columns: select and freehand, shapes, highlights, text and measures).
TOOL_ORDER = [
    "select", "pen", "line", "arrow",
    "rect", "ellipse", "polygon", "spotlight",
    "spotlight_polygon", "track", "track_spotlight", "text",
    "distance", "angle", "area", "calibrate",
]

HOLD_CHOICES = [
    (HOLD_FRAME, "Solo este fotograma"),
    (1000, "1 s"), (2000, "2 s"), (3000, "3 s"), (5000, "5 s"), (10000, "10 s"),
    (HOLD_EVENT, "Hasta el final del evento"),
    (HOLD_ALWAYS, "Hasta ocultarlo"),
]

DEFAULT_PRESETS = [
    {"name": "Ataque", "color": "#ff3b30", "width": 4.0, "dashed": False},
    {"name": "Defensa", "color": "#0a84ff", "width": 4.0, "dashed": False},
    {"name": "Apoyo", "color": "#ffffff", "width": 3.0, "dashed": True},
    {"name": "Balón", "color": "#ffcc00", "width": 3.0, "dashed": False},
]


DEFAULT_MODE_KEY = "Tab"


def reserved_keys(mode_key: str = DEFAULT_MODE_KEY) -> set[str]:
    """Keys the application already uses; dashboard hotkeys must avoid them.
    `mode_key` is the configured shortcut that switches between statistics and drawing."""
    keys = {f"Shift+{info[2]}" for info in TOOL_INFO.values()}
    keys |= {"Space", "Left", "Right", "Shift+Left", "Shift+Right", "Del", "Backspace", "Esc", "Return",
             "Enter", "Tab"}
    if mode_key:
        keys.add(mode_key)
    return keys


SWATCHES = ["#ff3b30", "#ffcc00", "#34c759", "#0a84ff", "#ffffff", "#000000"]


def color_icon(color: QColor, size=18) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(color)
    return QIcon(pixmap)


class ToolGrid(QWidget):
    """Every drawing tool as a button in a grid (the "Dibujo" mode of the side panel).

    The Mayús+letra shortcuts live in `actions()`; the window adds them to itself so they also
    work while this grid is hidden (choosing a tool then switches to drawing mode)."""

    toolChanged = Signal(str)

    COLUMNS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.group = QActionGroup(self)
        self.group.setExclusive(True)
        self.actions_by_tool = {}
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for index, tool in enumerate(TOOL_ORDER):
            action = self._action(tool)
            button = QToolButton(self)
            button.setDefaultAction(action)
            button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(24, 24))
            button.setAutoRaise(True)
            button.setFocusPolicy(Qt.NoFocus)
            # Ignored width: four columns always fit the panel; labels are short and set in a small font.
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            button.setMinimumHeight(56)
            font = button.font()
            font.setPointSizeF(max(7.0, font.pointSizeF() * 0.85))
            button.setFont(font)
            button.setObjectName("toolButton")
            grid.addWidget(button, index // self.COLUMNS, index % self.COLUMNS)
        self.group.triggered.connect(lambda action: self.toolChanged.emit(action.data()))

    def _action(self, tool):
        name, tip, key = TOOL_INFO[tool]
        action = QAction(tool_icon(tool), name, self)
        action.setCheckable(True)
        action.setShortcut(QKeySequence(f"Shift+{key}"))
        action.setToolTip(f"<b>{name}</b> (Mayús+{key})<br>{tip}")
        action.setData(tool)
        self.group.addAction(action)
        self.actions_by_tool[tool] = action
        return action

    def actions(self):
        return list(self.actions_by_tool.values())

    def set_tool(self, tool: str):
        self.actions_by_tool[tool].setChecked(True)


def section_label(text):
    label = QLabel(text.upper())
    label.setObjectName("sectionLabel")
    label.setStyleSheet("QLabel#sectionLabel { color: palette(placeholder-text); font-size: 11px; "
                        "font-weight: bold; letter-spacing: 1px; padding-top: 6px; }")
    return label


class StylePanel(QWidget):
    """Style of the selected drawings, or of the current tool when nothing is selected."""

    styleFieldsChanged = Signal(dict)
    presetsChanged = Signal(list)

    def __init__(self, style: Style, presets=None, parent=None):
        super().__init__(parent)
        self.presets = list(presets or DEFAULT_PRESETS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.target_label = QLabel()
        self.target_label.setToolTip("Si hay dibujos seleccionados, el estilo se aplica a ellos; "
                                     "si no, a la herramienta (que lo recuerda)")
        layout.addWidget(self.target_label)

        colors = QHBoxLayout()
        colors.setSpacing(4)
        self.current_color = QToolButton()
        self.current_color.setToolTip("Elegir otro color…")
        self.current_color.setIconSize(QSize(30, 22))
        self.current_color.clicked.connect(self._pick_color)
        colors.addWidget(self.current_color)
        for hex_color in SWATCHES:
            button = QToolButton()
            button.setIcon(color_icon(QColor(hex_color), 22))
            button.setIconSize(QSize(22, 22))
            button.setAutoRaise(True)
            button.setToolTip(hex_color)
            button.clicked.connect(lambda _=False, c=hex_color: self._emit({"color": QColor(c)}))
            colors.addWidget(button)
        colors.addStretch(1)
        layout.addLayout(colors)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 40)
        self.width_spin.valueChanged.connect(lambda v: self._emit({"width": float(v)}))
        form.addRow("Grosor", self.width_spin)
        stroke = QHBoxLayout()
        self.dashed_button = QToolButton()
        self.dashed_button.setText("┄ Discontinua")
        self.dashed_button.setCheckable(True)
        self.dashed_button.toggled.connect(lambda v: self._emit({"dashed": v}))
        self.filled_button = QToolButton()
        self.filled_button.setText("■ Relleno")
        self.filled_button.setCheckable(True)
        self.filled_button.setToolTip("Relleno semitransparente para formas cerradas")
        self.filled_button.toggled.connect(lambda v: self._emit({"filled": v}))
        for button in (self.dashed_button, self.filled_button):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            stroke.addWidget(button)
        form.addRow("Trazo", stroke)
        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 160)
        self.font_spin.setSuffix(" px")
        self.font_spin.valueChanged.connect(lambda v: self._emit({"font_size": v}))
        form.addRow("Texto", self.font_spin)
        self.hold_combo = QComboBox()
        for value, text in HOLD_CHOICES:
            self.hold_combo.addItem(text, value)
        self.hold_combo.setToolTip("Cuánto tiempo se ve el dibujo al avanzar o reproducir el vídeo")
        self.hold_combo.currentIndexChanged.connect(lambda i: self._emit({"hold_ms": self.hold_combo.itemData(i)}))
        form.addRow("En pantalla", self.hold_combo)
        layout.addLayout(form)

        presets_head = QHBoxLayout()
        presets_head.addWidget(QLabel("Estilos rápidos"))
        presets_head.addStretch(1)
        self.presets_button = QToolButton()
        self.presets_button.setText("⋯")
        self.presets_button.setToolTip("Guardar o eliminar estilos rápidos")
        self.presets_button.setPopupMode(QToolButton.InstantPopup)
        self.presets_button.setMenu(QMenu(self.presets_button))
        self.presets_button.menu().aboutToShow.connect(self._fill_presets_menu)
        presets_head.addWidget(self.presets_button)
        layout.addLayout(presets_head)
        self._presets_box = QWidget()
        self._presets_layout = QGridLayout(self._presets_box)
        self._presets_layout.setContentsMargins(0, 0, 0, 0)
        self._presets_layout.setSpacing(2)
        layout.addWidget(self._presets_box)
        self._preset_buttons = []
        self._rebuild_preset_actions()

        for button in self.findChildren(QToolButton):
            button.setFocusPolicy(Qt.NoFocus)
        for widget in (self.width_spin, self.font_spin, self.hold_combo):
            widget.setFocusPolicy(Qt.ClickFocus)
        self._updating = False
        self._style = style
        self.show_target("herramienta", style)

    # --- presets ------------------------------------------------------------

    def _rebuild_preset_actions(self):
        for button in self._preset_buttons:
            self._presets_layout.removeWidget(button)
            button.deleteLater()
        self._preset_buttons = []
        for index, preset in enumerate(self.presets):
            button = QToolButton()
            button.setIcon(color_icon(QColor(preset["color"])))
            button.setText(preset["name"])
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            button.setAutoRaise(True)
            button.setFocusPolicy(Qt.NoFocus)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.setToolTip(f"Estilo «{preset['name']}»: color {preset['color']}, grosor {preset['width']:g}"
                              + (", discontinua" if preset.get("dashed") else ""))
            button.clicked.connect(lambda _=False, p=preset: self.apply_preset(p))
            self._presets_layout.addWidget(button, index // 2, index % 2)
            self._preset_buttons.append(button)

    def apply_preset(self, preset):
        self._emit({"color": QColor(preset["color"]), "width": float(preset["width"]),
                    "dashed": bool(preset.get("dashed", False))})

    def _fill_presets_menu(self):
        menu = self.presets_button.menu()
        menu.clear()
        menu.addAction("Guardar el estilo actual como…", self.save_preset)
        remove = menu.addMenu("Eliminar")
        for preset in self.presets:
            remove.addAction(color_icon(QColor(preset["color"])), preset["name"],
                             lambda p=preset: self.remove_preset(p))
        menu.addAction("Restablecer los estilos de ejemplo", lambda: self._set_presets(list(DEFAULT_PRESETS)))

    def save_preset(self, name=None):
        if name is None:
            name, ok = QInputDialog.getText(self, "Guardar estilo", "Nombre del estilo:")
            if not ok:
                return
        name = name.strip()
        if not name:
            return
        style = self._style
        preset = {"name": name, "color": QColor(style.color).name(), "width": style.width, "dashed": style.dashed}
        self._set_presets([p for p in self.presets if p["name"] != name] + [preset])

    def remove_preset(self, preset):
        self._set_presets([p for p in self.presets if p is not preset])

    def _set_presets(self, presets):
        self.presets = presets
        self._rebuild_preset_actions()
        self.presetsChanged.emit(list(self.presets))

    # --- display ------------------------------------------------------------

    def show_target(self, label: str, style: Style):
        """Reflect `style` (of `label`: a tool or the selection) without emitting changes."""
        self._style = style
        self.target_label.setText(f"Estilo de: <b>{label}</b>")
        self._updating = True
        try:
            self.current_color.setIcon(color_icon(QColor(style.color), 30))
            self.width_spin.setValue(round(style.width))
            self.dashed_button.setChecked(style.dashed)
            self.filled_button.setChecked(style.filled)
            self.font_spin.setValue(style.font_size)
            # Only the standard choices, plus the drawing's own duration if it is not one of them
            # (e.g. "until the end of the event" once resolved to seconds).
            for i in range(self.hold_combo.count() - 1, len(HOLD_CHOICES) - 1, -1):
                self.hold_combo.removeItem(i)
            index = self.hold_combo.findData(style.hold_ms)
            if index < 0:
                self.hold_combo.addItem(f"{style.hold_ms / 1000:.1f} s", style.hold_ms)
                index = self.hold_combo.count() - 1
            self.hold_combo.setCurrentIndex(index)
        finally:
            self._updating = False

    def show_style(self, style: Style):
        self.show_target("herramienta", style)

    def _pick_color(self):
        color = QColorDialog.getColor(QColor(self._style.color), self, "Color de dibujo")
        if color.isValid():
            self._emit({"color": color})

    def _emit(self, fields: dict):
        if self._updating:
            return
        if "color" in fields:
            self.current_color.setIcon(color_icon(QColor(fields["color"]), 30))
        self.styleFieldsChanged.emit(fields)


def style_to_settings(style: Style) -> dict:
    return {"color": QColor(style.color).name(), "width": style.width, "dashed": style.dashed,
            "filled": style.filled, "font_size": style.font_size, "hold_ms": style.hold_ms}


def style_from_settings(data: dict, fallback: Style) -> Style:
    try:
        return Style(color=QColor(data.get("color", QColor(fallback.color).name())),
                     width=float(data.get("width", fallback.width)),
                     dashed=bool(data.get("dashed", fallback.dashed)),
                     filled=bool(data.get("filled", fallback.filled)),
                     font_size=int(data.get("font_size", fallback.font_size)),
                     hold_ms=int(data.get("hold_ms", fallback.hold_ms)))
    except (TypeError, ValueError):
        return fallback
