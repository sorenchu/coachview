"""Descriptor editor for one or several events.

* Dashboard descriptors appear as their buttons / dropdowns (with hotkeys). Dropdowns
  accept new values typed in, and every descriptor has a ✕ to remove it.
* Only the descriptors this kind of event asks for are shown (set in the dashboard editor).
* "Otros descriptores" lists values the event has for descriptors it does not ask for
  (e.g. from older analyses) so they can be edited or removed; new ones are not added here.
* With several events, a descriptor whose values differ shows "(varios valores)" and is
  left untouched unless you change it.
* After tagging, this same dialog pops up (Enter saves, Esc skips).
* With the microphone button (or its key, F2 by default) the descriptors can be dictated:
  each option said is selected; "listo" saves and "cancelar" skips (see core.voice).
"""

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
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.voice import ACCEPT, CANCEL, CHOOSE, CLEAR, Interpreter, targets_from
from ..models.event import DURATION, format_time
from ..models.dashboard import NUMBER
from .dashboard_panel import NO_VALUE, button_style, number_spin, set_spin_value, spin_value
from .pitch import PitchWidget

AUTO_CLOSE_DELAY_MS = 250  # leave the last choice visible for a moment
MIXED = object()           # the selected events have different values
MIXED_TEXT = "(varios valores)"


def needs_dialog(dashboard, event=None) -> bool:
    """Whether there is anything to ask for this event (its descriptors or the pitch)."""
    if event is None:
        return bool(dashboard.descriptors()) or dashboard.pitch() is not None
    return bool(dashboard.descriptors_for(event)) or dashboard.pitch_for(event) is not None


def common_values(events) -> dict:
    """{name: value | MIXED} for every descriptor used by any of the events."""
    names = {name for e in events for name in e.qualifiers}
    result = {}
    for name in names:
        values = {e.qualifiers.get(name) for e in events}
        result[name] = values.pop() if len(values) == 1 else MIXED
    return result


class CustomRow(QWidget):
    """Editable "name: value" row for a descriptor that is not in the dashboard."""

    def __init__(self, dialog, name="", value=None, names=(), values=()):
        super().__init__()
        self.dialog = dialog
        self.original_name = name or None
        self.original_value = value
        self.name = QComboBox()
        self.name.setEditable(True)
        self.name.addItems(sorted(set(names)))
        self.name.setCurrentText(name)
        self.name.lineEdit().setPlaceholderText("Descriptor (p. ej. «Tipo de placaje»)")
        self.value = QComboBox()
        self.value.setEditable(True)
        self.value.addItems(sorted(set(values)))
        self.value.setCurrentText("" if value is MIXED or value is None else value)
        self.value.lineEdit().setPlaceholderText(MIXED_TEXT if value is MIXED else "Valor")
        self.name.currentTextChanged.connect(self._update_values)
        remove = QToolButton()
        remove.setText("✕")
        remove.setToolTip("Quitar este descriptor del evento")
        remove.setAutoRaise(True)
        remove.clicked.connect(lambda: dialog.remove_custom_row(self))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.name, 1)
        layout.addWidget(QLabel(":"))
        layout.addWidget(self.value, 1)
        layout.addWidget(remove)

    def _update_values(self, name):
        current = self.value.currentText()
        self.value.clear()
        self.value.addItems(sorted(self.dialog.known_values(name)))
        self.value.setCurrentText(current)

    def result(self):
        return self.name.currentText().strip(), self.value.currentText().strip()


class DescriptorDialog(QDialog):
    def __init__(self, dashboard, events, auto_close=False, other_locations=(), usage=None, parent=None,
                 voice=None, voice_key="F2", listen=False):
        super().__init__(parent)
        self.voice = voice          # ui.voice_input.VoiceInput, or None
        self.voice_key = voice_key or "F2"
        self.interpreter = None
        events = events if isinstance(events, (list, tuple)) else [events]
        self.events = list(events)
        self.single = len(self.events) == 1
        self.usage = usage or {}
        first = self.events[0]
        self.setWindowTitle(f"Descriptores — {first.category}" if self.single
                            else f"Descriptores de {len(self.events)} eventos")

        self.state = common_values(self.events)   # name -> value | MIXED; missing = no value
        self.touched = set()                       # names changed in this dialog
        self.location = first.location if self.single else None
        # Descriptors asked by every selected event (each kind of event asks for its own).
        asked = [set(d.id for d in dashboard.descriptors_for(e)) for e in self.events]
        common = set.intersection(*asked) if asked else set()
        self.descriptors = [d for d in dashboard.descriptors() if d.id in common]
        self.dashboard_names = {d.label for d in self.descriptors}
        # With several kinds of event, descriptors asked by only some of them are left out
        # entirely (editing them together could put e.g. "Salida" on a lineout).
        some = set.union(*asked) if asked else set()
        self.hidden_names = {d.label for d in dashboard.descriptors() if d.id in some - common}
        self._buttons = {}   # descriptor name -> {option: button}
        self._combos = {}
        self._spins = {}
        self._mixed_labels = {}
        self.custom_rows = []
        self.removed_custom = set()

        layout = QVBoxLayout(self)
        layout.addWidget(self._header())

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        for descriptor in self.descriptors:
            body.addWidget(self._dashboard_group(descriptor))
        body.addWidget(self._custom_group())

        self.pitch = None
        pitch = dashboard.pitch_for(first)
        if pitch is not None and self.single:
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
            body.addWidget(box)
            self._others = list(other_locations)
        body.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        if self.voice is not None and self.descriptors:
            layout.addWidget(self._voice_row())
            if listen and self.voice.available():
                # Tagged by voice: keep listening for the descriptors as soon as the dialog shows.
                QTimer.singleShot(0, lambda: self.voice_button.setChecked(True))

        self.auto_close = QCheckBox("Cerrar al completar todos los descriptores del tablero")
        self.auto_close.setChecked(auto_close)
        self.auto_close.setVisible(self.single)
        layout.addWidget(self.auto_close)
        buttons = QDialogButtonBox()
        save = buttons.addButton("Guardar (Intro)", QDialogButtonBox.AcceptRole)
        skip = buttons.addButton("Cancelar (Esc)" if not self.single else "Omitir (Esc)", QDialogButtonBox.RejectRole)
        save.setDefault(True)
        skip.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(460, min(820, 260 + 90 * len(self.descriptors)))
        self._refresh()

    # --- construction -------------------------------------------------------

    def _header(self):
        if self.single:
            e = self.events[0]
            when = format_time(e.start_ms) + (f" → {format_time(e.end_ms)}" if e.kind == DURATION else "")
            text = (f"<span style='font-size:15px'><b style='color:{e.color}'>■</b> <b>{e.category}</b></span>"
                    f" &nbsp; {when}")
        else:
            categories = sorted({e.category for e in self.events})
            text = (f"<span style='font-size:15px'><b>{len(self.events)} eventos</b></span> &nbsp; "
                    f"{', '.join(categories[:4])}{'…' if len(categories) > 4 else ''}<br>"
                    "<small>Solo se cambia lo que toques; lo marcado como «varios valores» se mantiene.</small>")
        label = QLabel(text)
        label.setWordWrap(True)
        return label

    def _dashboard_group(self, descriptor):
        name = descriptor.label
        box = QGroupBox(name)
        box.setStyleSheet(f"QGroupBox {{ font-weight: bold; color: {descriptor.color}; }}")
        outer = QVBoxLayout(box)
        row = QHBoxLayout()
        mixed = QLabel(f"<i>{MIXED_TEXT}</i>")
        self._mixed_labels[name] = mixed
        clear = QToolButton()
        clear.setText("✕")
        clear.setAutoRaise(True)
        clear.setToolTip(f"Quitar «{name}» del evento")
        clear.clicked.connect(lambda _=False, n=name: self._choose(n, None))
        if descriptor.display == NUMBER:
            spin = number_spin(descriptor)
            spin.setFocusPolicy(Qt.StrongFocus)
            spin.valueChanged.connect(lambda _v, n=name, sp=spin: self._choose(n, spin_value(sp)))
            row.addWidget(spin, 0)
            row.addStretch(1)
            self._spins[name] = spin
        elif descriptor.display == "dropdown":
            combo = QComboBox()
            combo.setEditable(True)  # a value that is not in the list can be typed
            combo.lineEdit().setPlaceholderText(NO_VALUE)
            known = [o.label for o in descriptor.options]
            extra = sorted(v for v in self.usage.get(name, {}) if v not in known)
            for option in descriptor.options:
                combo.addItem(option.label, option.label)
            for value in extra:
                combo.addItem(value, value)
            combo.lineEdit().editingFinished.connect(lambda n=name, c=combo: self._combo_edited(n, c))
            combo.activated.connect(lambda _i, n=name, c=combo: self._combo_edited(n, c))
            row.addWidget(combo, 1)
            self._combos[name] = combo
        else:
            grid = QGridLayout()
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
                button.clicked.connect(lambda checked, n=name, o=option.label: self._choose(n, o if checked else None))
                grid.addWidget(button, i // columns, i % columns)
                buttons[option.label] = button
            self._buttons[name] = buttons
            row.addLayout(grid, 1)
        row.addWidget(clear, 0, Qt.AlignTop)
        outer.addLayout(row)
        outer.addWidget(mixed)
        for option in descriptor.options:
            if option.hotkey:
                shortcut = QShortcut(QKeySequence(option.hotkey), self)
                shortcut.activated.connect(lambda n=name, o=option.label: self._toggle(n, o))
        return box

    def _voice_row(self):
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        key = QKeySequence(self.voice_key).toString(QKeySequence.NativeText)
        self.voice_button = QPushButton(f"🎤 Dictar ({key})")
        self.voice_button.setCheckable(True)
        self.voice_button.setAutoDefault(False)
        self.voice_button.setToolTip("Di las opciones (p. ej. «éxito», «veintidós rival», «jugador nueve»); "
                                     "«listo» guarda, «cancelar» omite, «quitar zona» borra un descriptor")
        self.voice_button.toggled.connect(self._toggle_voice)
        self.voice_status = QLabel()
        self.voice_status.setWordWrap(True)
        line.addWidget(self.voice_button)
        line.addWidget(self.voice_status, 1)
        if not self.voice.available():
            self.voice_button.setEnabled(False)
            self.voice_status.setText("<small>Para dictar, instala el paquete «vosk» "
                                      "(pip install vosk).</small>")
        else:
            shortcut = QShortcut(QKeySequence(self.voice_key), self)
            shortcut.activated.connect(self.voice_button.toggle)
        return row

    # --- dictation ----------------------------------------------------------

    def _toggle_voice(self, on):
        if on:
            if not self._start_voice():
                self.voice_button.blockSignals(True)
                self.voice_button.setChecked(False)
                self.voice_button.blockSignals(False)
        else:
            self._stop_voice()

    def _start_voice(self) -> bool:
        if not self.voice.ensure_model(self):
            return False
        try:
            labels = [d.label for d in self.descriptors] + [o.label for d in self.descriptors for o in d.options]
            known, aliases = self.voice.vocabulary(labels)
            self.interpreter = Interpreter(targets_from(self.descriptors), known.__contains__, aliases=aliases)
            self.voice.final.connect(self._on_speech)
            self.voice.partial.connect(self._on_partial)
            self.voice.error.connect(self._on_voice_error)
            if not self.voice.start(self.interpreter.phrases()):
                self._disconnect_voice()
                return False
        except Exception as exc:  # model or audio problems must not lose the event being tagged
            self._disconnect_voice()
            self.voice_status.setText(f"<span style='color:#c62828'>No se pudo iniciar el dictado: {exc}</span>")
            return False
        self.voice_status.setText("<b style='color:#c62828'>● Escuchando…</b>")
        return True

    def _stop_voice(self):
        if self.voice is not None and self.interpreter is not None:
            self._disconnect_voice()
            self.voice.stop()
            self.voice_status.setText("")

    def _disconnect_voice(self):
        for signal, slot in ((self.voice.final, self._on_speech), (self.voice.partial, self._on_partial),
                             (self.voice.error, self._on_voice_error)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def _on_partial(self, text):
        if text:
            self.voice_status.setText(f"<b style='color:#c62828'>●</b> «{text}»")

    def _on_voice_error(self, message):
        self.voice_status.setText(f"<span style='color:#c62828'>{message}</span>")
        self.voice_button.setChecked(False)

    def _on_speech(self, text):
        """One finished utterance: apply what was recognised."""
        if self.interpreter is None:
            return
        filled = {name for name, value in self.state.items() if value not in (None, MIXED)}
        actions = self.interpreter.interpret(text, filled)
        done = []
        for action in actions:
            if action.kind == CHOOSE:
                done.append(f"{action.name}: <b>{action.value}</b>")
                self._choose(action.name, action.value)
            elif action.kind == CLEAR:
                done.append(f"{action.name}: —")
                self._choose(action.name, None)
            elif action.kind == ACCEPT:
                self.accept()
                return
            elif action.kind == CANCEL:
                self.reject()
                return
        if done:
            self.voice_status.setText(f"<b style='color:#c62828'>●</b> «{text}» → " + " · ".join(done))
        else:
            self.voice_status.setText(f"<b style='color:#c62828'>●</b> No he entendido «{text}»")

    def done(self, result):
        self._stop_voice()  # the microphone never stays open after the dialog
        super().done(result)

    def _custom_group(self):
        """Values for descriptors this event does not ask for: shown only if there are any."""
        box = QGroupBox("Otros descriptores")
        box.setToolTip("Descriptores que este tipo de evento no pide (p. ej. de análisis anteriores)")
        self._custom_layout = QVBoxLayout(box)
        for name in sorted(n for n in self.state if n not in self.dashboard_names and n not in self.hidden_names):
            self._add_custom_row(name, self.state[name])
        box.setVisible(bool(self.custom_rows))
        return box

    def known_values(self, name):
        return set(self.usage.get(name, {}))

    def _add_custom_row(self, name="", value=None, focus=False):
        names = [n for n in self.usage if n not in self.dashboard_names]
        row = CustomRow(self, name, value, names, self.known_values(name))
        self._custom_layout.addWidget(row)
        self.custom_rows.append(row)
        if focus:
            row.name.setFocus()
        return row

    def remove_custom_row(self, row):
        if row.original_name:
            self.removed_custom.add(row.original_name)
        self.custom_rows.remove(row)
        row.deleteLater()

    # --- state --------------------------------------------------------------

    def _choose(self, name, value):
        if value:
            self.state[name] = value
        else:
            self.state.pop(name, None)
        self.touched.add(name)
        self._refresh()
        self._maybe_close()

    def _combo_edited(self, name, combo):
        """Only a real change counts (leaving an untouched "varios valores" box keeps them)."""
        text = combo.currentText().strip()
        current = self.state.get(name)
        if text == ("" if current in (None, MIXED) else current):
            return
        self._choose(name, text or None)

    def _toggle(self, name, option):
        """Hotkey: pick the option, or clear it if it was already chosen."""
        self._choose(name, None if self.state.get(name) == option else option)

    def _set_location(self, x, y):
        self.location = (round(x, 4), round(y, 4)) if x is not None else None
        self._refresh()

    def _refresh(self):
        for name, buttons in self._buttons.items():
            for label, button in buttons.items():
                button.setChecked(self.state.get(name) == label)
        for name, combo in self._combos.items():
            value = self.state.get(name)
            combo.blockSignals(True)
            combo.setCurrentText("" if value is MIXED or value is None else value)
            combo.blockSignals(False)
        for name, spin in self._spins.items():
            value = self.state.get(name)
            set_spin_value(spin, None if value is MIXED else value)
        for name, label in self._mixed_labels.items():
            label.setVisible(self.state.get(name) is MIXED)
        if self.pitch is not None:
            self.pitch.set_marker(self.location, self._others)

    def complete(self) -> bool:
        return all(self.state.get(d.label) not in (None, MIXED) for d in self.descriptors)

    def _maybe_close(self):
        if self.single and self.auto_close.isChecked() and self.descriptors and self.complete():
            QTimer.singleShot(AUTO_CLOSE_DELAY_MS, self.accept)

    # --- result -------------------------------------------------------------

    def _custom_changes(self) -> dict:
        """{name: value | None} for the custom descriptors that were added, edited or removed."""
        changes = {name: None for name in self.removed_custom}
        for row in self.custom_rows:
            name, value = row.result()
            if row.original_name and name != row.original_name:
                changes[row.original_name] = None   # renamed
            if not name:
                continue
            untouched_mixed = row.original_value is MIXED and not value and name == row.original_name
            if untouched_mixed:
                continue
            if row.original_name == name and value == (row.original_value or ""):
                continue
            changes[name] = value or None
        return changes

    def result_qualifiers(self) -> dict:
        """{event id: qualifiers after the dialog}."""
        changes = {name: (None if self.state.get(name) in (None, MIXED) else self.state[name])
                   for name in self.touched}
        changes.update(self._custom_changes())
        result = {}
        for event in self.events:
            q = dict(event.qualifiers)
            for name, value in changes.items():
                if value is None:
                    q.pop(name, None)
                else:
                    q[name] = value
            result[event.id] = q
        return result

    @property
    def qualifiers(self) -> dict:
        """Qualifiers of the single event (kept for callers that edit one event)."""
        return self.result_qualifiers()[self.events[0].id]
