"""Live tagging panel: renders a dashboard template as real buttons."""

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QScrollArea,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..models.dashboard import DESCRIPTOR, EVENT_DURATION, EVENT_TOGGLE, NUMBER, PITCH, Dashboard
from ..models.event import format_time
from .pitch import PitchWidget

NO_VALUE = "—"

# Fitting the dashboard to its panel: never smaller than this (readability), never larger than that.
MIN_SCALE_X = 0.6
MIN_SCALE_Y = 0.65
MAX_SCALE = 2.5
MIN_TEXT_SCALE = 0.95
MAX_TEXT_SCALE = 1.6


def text_color_for(background: QColor) -> str:
    return "#000000" if background.lightnessF() > 0.6 else "#ffffff"


def button_style(color: str, checked_border=True) -> str:
    bg = QColor(color)
    fg = text_color_for(bg)
    return (
        f"QPushButton {{ background: {bg.name()}; color: {fg}; border: 1px solid {bg.darker(130).name()};"
        f" border-radius: 6px; font-weight: bold; padding: 2px; }}"
        f"QPushButton:hover {{ background: {bg.lighter(115).name()}; }}"
        f"QPushButton:pressed {{ background: {bg.darker(120).name()}; }}"
        + ("QPushButton:checked { border: 3px solid #ffcc00; }" if checked_border else "")
        + "QPushButton:disabled { background: #b0b0b0; color: #e0e0e0; border-color: #a0a0a0; }"
    )


def number_spin(element) -> QSpinBox:
    """Spin box for a "number" descriptor; the value below the minimum means "no value"."""
    spin = QSpinBox()
    spin.setRange(element.min_value - 1, element.max_value)
    spin.setSpecialValueText(NO_VALUE)
    spin.setValue(element.min_value - 1)
    spin.setFocusPolicy(Qt.ClickFocus)
    return spin


def spin_value(spin) -> str | None:
    return None if spin.value() == spin.minimum() else str(spin.value())


def set_spin_value(spin, value):
    spin.blockSignals(True)
    try:
        spin.setValue(int(value) if value not in (None, "") else spin.minimum())
    except (TypeError, ValueError):
        spin.setValue(spin.minimum())
    spin.blockSignals(False)


def duration_caption(element) -> str:
    if element.type == EVENT_TOGGLE:
        return "⏺ inicio / fin"
    return f"−{element.lead_ms / 1000:g}s / +{element.lag_ms / 1000:g}s"


RECORDING_STYLE = ("QPushButton { background: #c62828; color: white; border: 3px solid #ffeb3b;"
                   " border-radius: 6px; font-weight: bold; padding: 2px; }")


class DescriptorWidget(QFrame):
    valueChosen = Signal(str, object)  # descriptor name, option label or None

    def __init__(self, element, parent=None):
        super().__init__(parent)
        self.element = element
        self.setFrameShape(QFrame.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 4)
        layout.setSpacing(2)
        title = QLabel(f"<b>{element.label}</b>")
        title.setStyleSheet(f"color: {element.color};")
        layout.addWidget(title)
        self._updating = False
        self.spin = None

        if element.display == NUMBER:
            self.combo = None
            self.buttons = {}
            self.spin = number_spin(element)
            self.spin.valueChanged.connect(self._on_spin)
            layout.addWidget(self.spin)
            layout.addStretch(1)
        elif element.display == "dropdown":
            self.combo = QComboBox()
            self.combo.addItem(NO_VALUE, None)
            for option in element.options:
                text = f"{option.label}  [{option.hotkey}]" if option.hotkey else option.label
                self.combo.addItem(text, option.label)
            self.combo.currentIndexChanged.connect(self._on_combo)
            layout.addWidget(self.combo)
            layout.addStretch(1)
            self.buttons = {}
        else:
            self.combo = None
            grid = QGridLayout()
            grid.setSpacing(3)
            columns = max(1, element.w // 90)
            self.group = QButtonGroup(self)
            self.group.setExclusive(False)  # we enforce exclusivity, allowing "no value"
            self.buttons = {}
            for i, option in enumerate(element.options):
                text = f"{option.label} [{option.hotkey}]" if option.hotkey else option.label
                button = QPushButton(text)
                button.setCheckable(True)
                button.setFocusPolicy(Qt.NoFocus)
                button.setStyleSheet(button_style(element.color))
                button.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
                button.clicked.connect(lambda checked, label=option.label: self._on_button(label, checked))
                button.setProperty("full_text", text)
                button.setProperty("short_text", option.label)
                if option.hotkey:
                    button.setToolTip(f"{option.label} (tecla {option.hotkey})")
                grid.addWidget(button, i // columns, i % columns)
                self.buttons[option.label] = button
            layout.addLayout(grid, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_texts()

    def fit_texts(self):
        """Show "Option [key]" when it fits, else just "Option" (the key stays in the tooltip)."""
        for button in self.buttons.values():
            full = button.property("full_text")
            room = button.width() - 10
            fits = button.fontMetrics().horizontalAdvance(full) <= room
            button.setText(full if fits else button.property("short_text"))

    def _on_button(self, label, checked):
        if self._updating:
            return
        self.valueChosen.emit(self.element.label, label if checked else None)

    def _on_spin(self, value):
        if not self._updating:
            self.valueChosen.emit(self.element.label, spin_value(self.spin))

    def _on_combo(self, index):
        if not self._updating:
            self.valueChosen.emit(self.element.label, self.combo.itemData(index))

    def show_value(self, value):
        self._updating = True
        try:
            if self.combo is not None:
                index = self.combo.findData(value) if value else 0
                self.combo.setCurrentIndex(max(0, index))
            if self.spin is not None:
                set_spin_value(self.spin, value)
            for label, button in self.buttons.items():
                button.setChecked(label == value)
        finally:
            self._updating = False

    def toggle_option(self, label, current_value):
        """Hotkey behaviour: choosing the current value again clears it."""
        self.valueChosen.emit(self.element.label, None if current_value == label else label)


class DashboardPanel(QWidget):
    eventRequested = Signal(object)        # DashboardElement of an event button
    cancelRecordingRequested = Signal(str)  # element id of a recording button
    qualifierChosen = Signal(str, object)  # descriptor name, value or None
    locationChosen = Signal(float, float)
    layoutChanged = Signal()               # a new dashboard was laid out (design size changed)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dashboard = Dashboard()
        self.descriptors: dict[str, DescriptorWidget] = {}
        self.pitch = None
        self.event_buttons = {}
        self._event = None
        self._recording_ids = set()
        self._placed = []            # (element, widget) in design coordinates
        self._headers = set()        # ids of section labels that only head descriptors
        self.design_size = QSize(0, 0)
        self.scale = (1.0, 1.0)

    def set_dashboard(self, dashboard: Dashboard):
        for child in self.findChildren(QWidget, options=Qt.FindDirectChildrenOnly):
            child.deleteLater()
        self.dashboard = dashboard
        self.descriptors = {}
        self.event_buttons = {}
        self._recording_ids = set()
        self.pitch = None
        self._placed = []
        for element in dashboard.elements:
            widget = self._build(element)
            widget.setParent(self)
            widget.show()
            self._placed.append((element, widget))
        self._headers = descriptor_headers(dashboard.elements)
        self.design_size = QSize(0, 0)
        self.show_event(self._event)
        self.layoutChanged.emit()

    def _update_design_size(self) -> bool:
        """Size of the visible part of the dashboard (descriptors hidden while no event is
        being edited, so the event buttons get the room). True if it changed."""
        width = height = 0
        for element, widget in self._placed:
            if not widget.isHidden():
                width = max(width, element.x + element.w)
                height = max(height, element.y + element.h)
        size = QSize(width + 4, height + 4)
        if size == self.design_size:
            return False
        self.design_size = size
        self.apply_scale(*self.scale)
        return True

    # --- fitting the dashboard to the available space -----------------------

    def fitted_scale(self, available: QSize):
        """(sx, sy) that fills `available` without making buttons unreadably small; when that is
        not possible the minimum is kept and the panel scrolls."""
        if self.design_size.isEmpty():
            return 1.0, 1.0
        sx = available.width() / self.design_size.width()
        sy = available.height() / self.design_size.height()
        return (min(MAX_SCALE, max(MIN_SCALE_X, sx)), min(MAX_SCALE, max(MIN_SCALE_Y, sy)))

    def apply_scale(self, sx: float, sy: float):
        self.scale = (sx, sy)
        text_scale = min(MAX_TEXT_SCALE, max(MIN_TEXT_SCALE, min(sx, sy)))
        font = QFont(self.font())
        font.setPointSizeF(self._base_point_size() * text_scale)
        for element, widget in self._placed:
            widget.setGeometry(round(element.x * sx), round(element.y * sy),
                               max(1, round(element.w * sx)), max(1, round(element.h * sy)))
            widget.setFont(font)
            if isinstance(widget, DescriptorWidget):
                QTimer.singleShot(0, widget.fit_texts)  # once its inner layout has settled
        size = QSize(round(self.design_size.width() * sx), round(self.design_size.height() * sy))
        self.setFixedSize(size)
        self._fit_event_captions()

    def _base_point_size(self) -> float:
        app_font = QApplication.font()
        return app_font.pointSizeF() if app_font.pointSizeF() > 0 else 10.0

    @staticmethod
    def _caption(element, max_lines=3) -> str:
        """Button text; with little room the hotkey joins the first line and then the
        duration note is left to the tooltip."""
        title = element.label
        detail = duration_caption(element) if element.type in (EVENT_DURATION, EVENT_TOGGLE) else ""
        key = f"[{element.hotkey}]" if element.hotkey else ""
        lines = [title] + ([detail] if detail else []) + ([key] if key else [])
        if len(lines) > max_lines and key:
            lines = [f"{title} {key}"] + ([detail] if detail else [])
        if len(lines) > max_lines and detail:
            lines = lines[:1]
        return "\n".join(lines)

    def _fit_event_captions(self):
        for element, widget in self._placed:
            if element.id in self.event_buttons and element.id not in self._recording_ids:
                spacing = widget.fontMetrics().lineSpacing()
                max_lines = max(1, int((widget.height() - 6) // spacing))
                widget.setText(self._caption(element, max_lines))

    def _build(self, element):
        if element.is_event:
            button = QPushButton(self._caption(element))
            button.setFocusPolicy(Qt.NoFocus)
            button.setStyleSheet(button_style(element.color, checked_border=False))
            if element.type == EVENT_TOGGLE:
                tip = "Evento de grabación: pulsa para empezar y otra vez para terminar (clic derecho: cancelar)"
                if element.group:
                    tip += f". Grupo exclusivo «{element.group}»"
                button.setContextMenuPolicy(Qt.CustomContextMenu)
                button.customContextMenuRequested.connect(
                    lambda _pos, e=element: e.id in self._recording_ids and self.cancelRecordingRequested.emit(e.id))
            elif element.type == EVENT_DURATION:
                tip = "Evento con duración " + duration_caption(element)
            else:
                tip = "Evento puntual"
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, e=element: self.eventRequested.emit(e))
            self.event_buttons[element.id] = button
            return button
        if element.type == DESCRIPTOR:
            widget = DescriptorWidget(element)
            widget.valueChosen.connect(self.qualifierChosen)
            self.descriptors[element.label] = widget
            return widget
        if element.type == PITCH:
            self.pitch = PitchWidget(element.pitch_spec(), element.color)
            self.pitch.clicked.connect(self.locationChosen)
            return self.pitch
        label = QLabel(element.label)
        label.setAlignment(Qt.AlignLeft | Qt.AlignBottom)
        # No font-size here: the panel scales fonts when it fits the dashboard to its space.
        label.setStyleSheet(f"color: {element.color}; font-weight: bold; border-bottom: 2px solid {element.color};")
        return label

    def show_event(self, event, other_locations=(), editing=True):
        """Reflect the selected event's qualifiers. While analysing only the event buttons show;
        editing an event (`editing`) shows the descriptors it asks for. A just-tagged event is
        selected without editing: its descriptor hotkeys work, but the buttons stay hidden."""
        self._event = event
        source = self.dashboard.event_element(event) if event is not None else None
        shown = event if editing else None
        for name, widget in self.descriptors.items():
            widget.setVisible(shown is not None and self.dashboard.applies(widget.element, source))
            widget.show_value(event.qualifiers.get(name) if event else None)
        if self.pitch is not None:
            pitch = self.dashboard.pitch()
            self.pitch.setVisible(shown is not None and (pitch is None or self.dashboard.applies(pitch, source)))
            self.pitch.set_marker(event.location if event else None, other_locations)
        for element, widget in self._placed:
            if element.id in self._headers:
                widget.setVisible(shown is not None)
        if self._update_design_size():
            self.layoutChanged.emit()

    def applies_to_selected(self, descriptor) -> bool:
        if self._event is None:
            return False
        return self.dashboard.applies(descriptor, self.dashboard.event_element(self._event))

    def show_recordings(self, recordings: dict, position_ms: int):
        """`recordings`: element id -> start ms. Recording buttons show REC and the elapsed time."""
        for element in self.dashboard.event_buttons():
            if element.type != EVENT_TOGGLE or element.id not in self.event_buttons:
                continue
            button = self.event_buttons[element.id]
            if element.id in recordings:
                elapsed = max(0, position_ms - recordings[element.id])
                key = f" [{element.hotkey}]" if element.hotkey else ""
                button.setText(f"⏺ REC {format_time(elapsed)}\n{element.label}{key}")
                if element.id not in self._recording_ids:
                    button.setStyleSheet(RECORDING_STYLE)
            elif element.id in self._recording_ids:
                self._recording_ids.discard(element.id)
                self._fit_event_captions()
                button.setStyleSheet(button_style(element.color, checked_border=False))
        self._recording_ids = set(recordings) & set(self.event_buttons)

    def hotkey_bindings(self):
        """[(key, callback, description)] for every hotkey in the dashboard."""
        bindings = []
        for element in self.dashboard.elements:
            if element.is_event and element.hotkey:
                bindings.append((element.hotkey, lambda e=element: self.eventRequested.emit(e), element.label))
            if element.type == DESCRIPTOR:
                widget = self.descriptors.get(element.label)
                for option in element.options:
                    if option.hotkey and widget is not None:
                        bindings.append((option.hotkey,
                                         lambda w=widget, o=option.label: self._descriptor_hotkey(w, o),
                                         f"{element.label}: {option.label}"))
        return bindings

    def _descriptor_hotkey(self, widget, option):
        if not self.applies_to_selected(widget.element):
            return  # this event does not ask for that descriptor
        widget.toggle_option(option, self._event.qualifiers.get(widget.element.label))

    def flash(self, element_id):
        """Brief visual feedback when an event button fires from its hotkey."""
        button = self.event_buttons.get(element_id)
        if button is not None:
            button.setDown(True)  # not animateClick(): that would emit clicked and tag twice
            QTimer.singleShot(150, lambda: button.setDown(False))


def descriptor_headers(elements) -> set:
    """Ids of the section labels whose section holds only descriptors or the pitch: the
    nearest elements below the label, across its width, are all of that kind."""
    result = set()
    for label in elements:
        if label.is_event or label.type in (DESCRIPTOR, PITCH):
            continue
        below = [e for e in elements if e is not label and e.y >= label.y + label.h - 2
                 and e.x < label.x + label.w and e.x + e.w > label.x]
        if not below:
            continue
        top = min(e.y for e in below)
        nearest = [e for e in below if e.y <= top + 2]
        if all(e.type in (DESCRIPTOR, PITCH) for e in nearest):
            result.add(label.id)
    return result


class FittingScrollArea(QScrollArea):
    """Scroll area that scales the dashboard to its viewport (when fitting is enabled)."""

    def __init__(self, panel: DashboardPanel, parent=None):
        super().__init__(parent)
        self.panel = panel
        self.fit_enabled = True
        self._fitting = False
        self.setWidget(panel)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        panel.layoutChanged.connect(self.refit)

    def set_fit_enabled(self, enabled: bool):
        self.fit_enabled = enabled
        self.refit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refit()

    def refit(self):
        if self._fitting:
            return
        self._fitting = True
        try:
            if not self.fit_enabled:
                self.panel.apply_scale(1.0, 1.0)
                return
            # Two passes: showing/hiding a scroll bar changes the room left for the panel.
            for _ in range(2):
                available = self.viewport().size()
                scale = self.panel.fitted_scale(available)
                if all(abs(a - b) < 0.005 for a, b in zip(scale, self.panel.scale)):
                    break
                self.panel.apply_scale(*scale)
        finally:
            self._fitting = False
