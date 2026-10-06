"""Live tagging panel: renders a dashboard template as real buttons."""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..models.dashboard import DESCRIPTOR, EVENT_DURATION, EVENT_TOGGLE, PITCH, Dashboard
from ..models.event import format_time
from .pitch import PitchWidget

NO_VALUE = "—"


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

        if element.display == "dropdown":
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
                grid.addWidget(button, i // columns, i % columns)
                self.buttons[option.label] = button
            layout.addLayout(grid, 1)

    def _on_button(self, label, checked):
        if self._updating:
            return
        self.valueChosen.emit(self.element.label, label if checked else None)

    def _on_combo(self, index):
        if not self._updating:
            self.valueChosen.emit(self.element.label, self.combo.itemData(index))

    def show_value(self, value):
        self._updating = True
        try:
            if self.combo is not None:
                index = self.combo.findData(value) if value else 0
                self.combo.setCurrentIndex(max(0, index))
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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dashboard = Dashboard()
        self.descriptors: dict[str, DescriptorWidget] = {}
        self.pitch = None
        self.event_buttons = {}
        self._event = None
        self._recording_ids = set()

    def set_dashboard(self, dashboard: Dashboard):
        for child in self.findChildren(QWidget, options=Qt.FindDirectChildrenOnly):
            child.deleteLater()
        self.dashboard = dashboard
        self.descriptors = {}
        self.event_buttons = {}
        self._recording_ids = set()
        self.pitch = None
        width = height = 0
        for element in dashboard.elements:
            widget = self._build(element)
            widget.setParent(self)
            widget.setGeometry(element.x, element.y, element.w, element.h)
            widget.show()
            width = max(width, element.x + element.w)
            height = max(height, element.y + element.h)
        self.setMinimumSize(width + 4, height + 4)
        self.resize(width + 4, height + 4)
        self.show_event(self._event)

    @staticmethod
    def _caption(element) -> str:
        text = element.label
        if element.type in (EVENT_DURATION, EVENT_TOGGLE):
            text += f"\n{duration_caption(element)}"
        if element.hotkey:
            text += f"\n[{element.hotkey}]"
        return text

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
        label.setStyleSheet(f"color: {element.color}; font-weight: bold; font-size: 14px;"
                            f" border-bottom: 2px solid {element.color};")
        return label

    def show_event(self, event, other_locations=()):
        """Reflect the selected event's qualifiers; descriptors need a selected event."""
        self._event = event
        for name, widget in self.descriptors.items():
            widget.setEnabled(event is not None)
            widget.show_value(event.qualifiers.get(name) if event else None)
        if self.pitch is not None:
            self.pitch.setEnabled(event is not None)
            self.pitch.set_marker(event.location if event else None, other_locations)

    def show_recordings(self, recordings: dict, position_ms: int):
        """`recordings`: element id -> start ms. Recording buttons show REC and the elapsed time."""
        for element in self.dashboard.event_buttons():
            if element.type != EVENT_TOGGLE or element.id not in self.event_buttons:
                continue
            button = self.event_buttons[element.id]
            if element.id in recordings:
                elapsed = max(0, position_ms - recordings[element.id])
                key = f"\n[{element.hotkey}]" if element.hotkey else ""
                button.setText(f"⏺ REC {format_time(elapsed)}\n{element.label}{key}")
                if element.id not in self._recording_ids:
                    button.setStyleSheet(RECORDING_STYLE)
            elif element.id in self._recording_ids:
                button.setText(self._caption(element))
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
        if self._event is None:
            return
        widget.toggle_option(option, self._event.qualifiers.get(widget.element.label))

    def flash(self, element_id):
        """Brief visual feedback when an event button fires from its hotkey."""
        button = self.event_buttons.get(element_id)
        if button is not None:
            button.setDown(True)  # not animateClick(): that would emit clicked and tag twice
            QTimer.singleShot(150, lambda: button.setDown(False))
