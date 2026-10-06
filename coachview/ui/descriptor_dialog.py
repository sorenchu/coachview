"""Pop-up to fill an event's descriptors (and pitch position) right after tagging it."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from ..models.event import DURATION, format_time
from .dashboard_panel import NO_VALUE, button_style
from .pitch import PitchWidget

AUTO_CLOSE_DELAY_MS = 250  # leave the last choice visible for a moment


def needs_dialog(dashboard) -> bool:
    return bool(dashboard.descriptors()) or dashboard.pitch() is not None


class DescriptorDialog(QDialog):
    """Descriptor buttons/dropdowns with their hotkeys; Enter saves, Esc skips."""

    def __init__(self, dashboard, event, auto_close=False, other_locations=(), parent=None):
        super().__init__(parent)
        when = format_time(event.start_ms)
        if event.kind == DURATION:
            when += f" → {format_time(event.end_ms)}"
        self.setWindowTitle(f"Descriptores — {event.category}")
        self.qualifiers = dict(event.qualifiers)
        self.location = event.location
        self.descriptors = dashboard.descriptors()
        self._buttons = {}   # descriptor name -> {option: button}
        self._combos = {}

        header = QLabel(f"<span style='font-size:15px'><b style='color:{event.color}'>■</b> "
                        f"<b>{event.category}</b></span> &nbsp; {when}")
        layout = QVBoxLayout(self)
        layout.addWidget(header)

        for descriptor in self.descriptors:
            box = QGroupBox(descriptor.label)
            box.setStyleSheet(f"QGroupBox {{ font-weight: bold; color: {descriptor.color}; }}")
            if descriptor.display == "dropdown":
                combo = QComboBox()
                combo.addItem(NO_VALUE, None)
                for option in descriptor.options:
                    combo.addItem(f"{option.label}  [{option.hotkey}]" if option.hotkey else option.label, option.label)
                current = self.qualifiers.get(descriptor.label)
                combo.setCurrentIndex(max(0, combo.findData(current)) if current else 0)
                combo.currentIndexChanged.connect(
                    lambda _i, d=descriptor, c=combo: self._choose(d.label, c.currentData()))
                QHBoxLayout(box).addWidget(combo)
                self._combos[descriptor.label] = combo
            else:
                grid = QGridLayout(box)
                columns = max(2, min(4, len(descriptor.options)))
                buttons = {}
                for i, option in enumerate(descriptor.options):
                    text = f"{option.label} [{option.hotkey}]" if option.hotkey else option.label
                    button = QPushButton(text)
                    button.setCheckable(True)
                    button.setAutoDefault(False)
                    button.setMinimumHeight(34)
                    button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                    button.setStyleSheet(button_style(descriptor.color))
                    button.clicked.connect(lambda checked, d=descriptor.label, o=option.label:
                                           self._choose(d, o if checked else None))
                    grid.addWidget(button, i // columns, i % columns)
                    buttons[option.label] = button
                self._buttons[descriptor.label] = buttons
            layout.addWidget(box)
            for option in descriptor.options:
                if option.hotkey:
                    shortcut = QShortcut(QKeySequence(option.hotkey), self)
                    shortcut.activated.connect(lambda d=descriptor.label, o=option.label: self._toggle(d, o))

        self.pitch = None
        pitch = dashboard.pitch()
        if pitch is not None:
            box = QGroupBox(f"{pitch.label} — haz clic para marcar la posición")
            box_layout = QVBoxLayout(box)
            self.pitch = PitchWidget(pitch.pitch_spec(), pitch.color)
            self.pitch.setMinimumHeight(170)
            self.pitch.clicked.connect(self._set_location)
            clear = QPushButton("Quitar posición")
            clear.setAutoDefault(False)
            clear.clicked.connect(lambda: self._set_location(None, None))
            box_layout.addWidget(self.pitch)
            box_layout.addWidget(clear, 0, Qt.AlignRight)
            layout.addWidget(box)
            self._others = list(other_locations)

        self.auto_close = QCheckBox("Cerrar al completar todos los descriptores")
        self.auto_close.setChecked(auto_close)
        layout.addWidget(self.auto_close)
        buttons = QDialogButtonBox()
        save = buttons.addButton("Guardar (Intro)", QDialogButtonBox.AcceptRole)
        skip = buttons.addButton("Omitir (Esc)", QDialogButtonBox.RejectRole)
        save.setDefault(True)
        skip.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh()

    # --- state --------------------------------------------------------------

    def _choose(self, name, value):
        if value:
            self.qualifiers[name] = value
        else:
            self.qualifiers.pop(name, None)
        self._refresh()
        self._maybe_close()

    def _toggle(self, name, option):
        """Hotkey: pick the option, or clear it if it was already chosen."""
        self._choose(name, None if self.qualifiers.get(name) == option else option)

    def _set_location(self, x, y):
        self.location = (round(x, 4), round(y, 4)) if x is not None else None
        self._refresh()

    def _refresh(self):
        for name, buttons in self._buttons.items():
            for label, button in buttons.items():
                button.setChecked(self.qualifiers.get(name) == label)
        for name, combo in self._combos.items():
            combo.blockSignals(True)
            value = self.qualifiers.get(name)
            combo.setCurrentIndex(max(0, combo.findData(value)) if value else 0)
            combo.blockSignals(False)
        if self.pitch is not None:
            self.pitch.set_marker(self.location, self._others)

    def complete(self) -> bool:
        return all(d.label in self.qualifiers for d in self.descriptors)

    def _maybe_close(self):
        if self.auto_close.isChecked() and self.descriptors and self.complete():
            QTimer.singleShot(AUTO_CLOSE_DELAY_MS, self.accept)
