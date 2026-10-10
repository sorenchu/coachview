"""Drawing tool palette and style bar."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QSpinBox,
    QToolBar,
    QToolButton,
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

# Palette layout: a tool id is a button; (title, icon, [tools]) is a button with a menu
# that remembers the last tool used from it.
PALETTE = [
    "select",
    None,
    "pen", "line", "arrow",
    ("Formas", "shapes", ["rect", "ellipse", "polygon"]),
    ("Resaltar", "highlight", ["spotlight", "spotlight_polygon", "track", "track_spotlight"]),
    "text",
    None,
    ("Medir", "measure", ["distance", "angle", "area", "calibrate"]),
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


def reserved_keys() -> set[str]:
    """Keys the application already uses; dashboard hotkeys must avoid them."""
    keys = {f"Shift+{info[2]}" for info in TOOL_INFO.values()}
    keys |= {"Space", "Left", "Right", "Shift+Left", "Shift+Right", "Del", "Backspace", "Esc", "Return",
             "Enter", "Tab"}
    return keys


SWATCHES = ["#ff3b30", "#ffcc00", "#34c759", "#0a84ff", "#ffffff", "#000000"]


def color_icon(color: QColor, size=18) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(color)
    return QIcon(pixmap)


class ToolsToolBar(QToolBar):
    """Icon palette: the most used tools at hand, the rest grouped in menus."""

    toolChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__("Herramientas", parent)
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setIconSize(QSize(28, 28))
        self.group = QActionGroup(self)
        self.group.setExclusive(True)
        self.actions_by_tool = {}
        self._group_buttons = {}   # tool -> group button holding it
        for entry in PALETTE:
            if entry is None:
                self.addSeparator()
            elif isinstance(entry, str):
                self.addAction(self._action(entry))
            else:
                self._add_group(*entry)
        self.group.triggered.connect(self._on_triggered)
        for button in self.findChildren(QToolButton):
            button.setFocusPolicy(Qt.NoFocus)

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

    def _add_group(self, title, icon, tools):
        button = QToolButton(self)
        button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        button.setPopupMode(QToolButton.MenuButtonPopup)
        menu = QMenu(button)
        for tool in tools:
            menu.addAction(self._action(tool))
            self._group_buttons[tool] = button
        button.setMenu(menu)
        button.setDefaultAction(self.actions_by_tool[tools[0]])
        button.setToolTip(f"<b>{title}</b>: {', '.join(TOOL_INFO[t][0] for t in tools)}<br>"
                          "Clic: última usada · flecha: elegir otra")
        self.addWidget(button)

    def _on_triggered(self, action):
        tool = action.data()
        button = self._group_buttons.get(tool)
        if button is not None:
            button.setDefaultAction(action)  # the group button now shows this tool
        self.toolChanged.emit(tool)

    def set_tool(self, tool: str):
        action = self.actions_by_tool[tool]
        action.setChecked(True)
        button = self._group_buttons.get(tool)
        if button is not None:
            button.setDefaultAction(action)


class StyleToolBar(QToolBar):
    """Style of the selected drawings, or of the current tool when nothing is selected."""

    styleFieldsChanged = Signal(dict)
    presetsChanged = Signal(list)

    def __init__(self, style: Style, presets=None, parent=None):
        super().__init__("Estilo", parent)
        self.setIconSize(QSize(18, 18))
        self.presets = list(presets or DEFAULT_PRESETS)

        self.target_label = QLabel()
        self.target_label.setToolTip("Si hay dibujos seleccionados, el estilo se aplica a ellos; "
                                     "si no, a la herramienta (que lo recuerda)")
        self.addWidget(self.target_label)
        self.addSeparator()

        self.current_color = QToolButton()
        self.current_color.setToolTip("Elegir otro color…")
        self.current_color.setIconSize(QSize(26, 18))
        self.current_color.clicked.connect(self._pick_color)
        self.addWidget(self.current_color)
        for hex_color in SWATCHES:
            action = self.addAction(color_icon(QColor(hex_color)), "")
            action.setToolTip(hex_color)
            action.triggered.connect(lambda _=False, c=hex_color: self._emit({"color": QColor(c)}))

        self.addWidget(QLabel(" Grosor "))
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 40)
        self.width_spin.valueChanged.connect(lambda v: self._emit({"width": float(v)}))
        self.addWidget(self.width_spin)
        self.dashed_action = self.addAction("┄ Discontinua")
        self.dashed_action.setCheckable(True)
        self.dashed_action.toggled.connect(lambda v: self._emit({"dashed": v}))
        self.filled_action = self.addAction("■ Relleno")
        self.filled_action.setCheckable(True)
        self.filled_action.setToolTip("Relleno semitransparente para formas cerradas")
        self.filled_action.toggled.connect(lambda v: self._emit({"filled": v}))
        self.addWidget(QLabel(" Texto "))
        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 160)
        self.font_spin.setSuffix(" px")
        self.font_spin.valueChanged.connect(lambda v: self._emit({"font_size": v}))
        self.addWidget(self.font_spin)
        self.addSeparator()

        self.addWidget(QLabel(" En pantalla "))
        self.hold_combo = QComboBox()
        for value, text in HOLD_CHOICES:
            self.hold_combo.addItem(text, value)
        self.hold_combo.setToolTip("Cuánto tiempo se ve el dibujo al avanzar o reproducir el vídeo")
        self.hold_combo.currentIndexChanged.connect(lambda i: self._emit({"hold_ms": self.hold_combo.itemData(i)}))
        self.addWidget(self.hold_combo)
        self.addSeparator()

        # Quick styles live in their own toolbar (placed by the window where there is room).
        self.presets_bar = QToolBar("Estilos rápidos", self)
        self.presets_bar.setObjectName("presets")
        self.presets_bar.addWidget(QLabel(" Estilos rápidos: "))
        # Buttons live in a plain container: rebuilding it relays out correctly even while shown.
        self._presets_box = QWidget()
        self._presets_layout = QHBoxLayout(self._presets_box)
        self._presets_layout.setContentsMargins(0, 0, 0, 0)
        self._presets_layout.setSpacing(2)
        self.presets_bar.addWidget(self._presets_box)
        self.presets_button = QToolButton()
        self.presets_button.setText("⋯")
        self.presets_button.setToolTip("Guardar o eliminar estilos rápidos")
        self.presets_button.setPopupMode(QToolButton.InstantPopup)
        self.presets_button.setMenu(QMenu(self.presets_button))
        self.presets_button.menu().aboutToShow.connect(self._fill_presets_menu)
        self.presets_bar.addWidget(self.presets_button)
        self._preset_buttons = []
        self._rebuild_preset_actions()

        for button in self.findChildren(QToolButton):
            button.setFocusPolicy(Qt.NoFocus)
        self._updating = False
        self._style = style
        self.show_target("herramienta", style)

    # --- presets ------------------------------------------------------------

    def _rebuild_preset_actions(self):
        for button in self._preset_buttons:
            self._presets_layout.removeWidget(button)
            button.deleteLater()
        self._preset_buttons = []
        for preset in self.presets:
            button = QToolButton()
            button.setIcon(color_icon(QColor(preset["color"])))
            button.setText(preset["name"])
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            button.setAutoRaise(True)
            button.setFocusPolicy(Qt.NoFocus)
            button.setToolTip(f"Estilo «{preset['name']}»: color {preset['color']}, grosor {preset['width']:g}"
                              + (", discontinua" if preset.get("dashed") else ""))
            button.clicked.connect(lambda _=False, p=preset: self.apply_preset(p))
            self._presets_layout.addWidget(button)
            self._preset_buttons.append(button)
        self._presets_box.adjustSize()
        self.presets_bar.updateGeometry()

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
        self.target_label.setText(f" Estilo de: <b>{label}</b> ")
        self._updating = True
        try:
            self.current_color.setIcon(color_icon(QColor(style.color), 26))
            self.width_spin.setValue(round(style.width))
            self.dashed_action.setChecked(style.dashed)
            self.filled_action.setChecked(style.filled)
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
            self.current_color.setIcon(color_icon(QColor(fields["color"]), 26))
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
