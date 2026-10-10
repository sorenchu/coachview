"""Tagging logic: creates events from dashboard buttons, edits their qualifiers
and keeps the list of drawings attached to each one.

Every change goes through the shared QUndoStack, so Ctrl+Z also undoes tags.
"""

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand

from ..models.dashboard import EVENT_DURATION, EVENT_TOGGLE, DashboardElement
from ..models.event import (
    DEFAULT_POINT_AFTER_MS,
    DEFAULT_POINT_BEFORE_MS,
    DURATION,
    POINT,
    Event,
)


class _EventCommand(QUndoCommand):
    frame = None  # not tied to a video frame (see VideoOverlayView._history_step)


class AddEventsCommand(_EventCommand):
    def __init__(self, manager, events, text):
        super().__init__(text)
        self.manager = manager
        self.events = [e.copy() for e in events]

    def redo(self):
        self.manager._insert(self.events)

    def undo(self):
        self.manager._remove([e.id for e in self.events])


class RemoveEventsCommand(_EventCommand):
    def __init__(self, manager, events, text="Eliminar evento"):
        super().__init__(text)
        self.manager = manager
        self.events = [e.copy() for e in events]

    def redo(self):
        self.manager._remove([e.id for e in self.events])

    def undo(self):
        self.manager._insert(self.events)


class UpdateEventCommand(_EventCommand):
    def __init__(self, manager, old: Event, new: Event, text):
        super().__init__(text)
        self.manager = manager
        self.old = old.copy()
        self.new = new.copy()

    def redo(self):
        self.manager._replace(self.new)

    def undo(self):
        self.manager._replace(self.old)


class UpdateEventsCommand(_EventCommand):
    """Several events changed at once (bulk descriptor edits) as a single undo step."""

    def __init__(self, manager, olds, news, text):
        super().__init__(text)
        self.manager = manager
        self.olds = [e.copy() for e in olds]
        self.news = [e.copy() for e in news]

    def redo(self):
        self.manager._replace_many(self.news)

    def undo(self):
        self.manager._replace_many(self.olds)


class EventManager(QObject):
    eventsChanged = Signal()
    eventTagged = Signal(str)       # id of an event created by the user
    eventUpdated = Signal(str)
    recordingChanged = Signal()     # a recording started, stopped or was cancelled

    def __init__(self, undo_stack, parent=None):
        super().__init__(parent)
        self.undo_stack = undo_stack
        self._events: dict[str, Event] = {}
        self.point_before_ms = DEFAULT_POINT_BEFORE_MS
        self.point_after_ms = DEFAULT_POINT_AFTER_MS
        self.video_duration_ms = 0
        self._annotation_times: list[tuple[str, int]] = []
        # element id -> (element, start position) of interactive recordings in progress
        self._recordings: dict[str, tuple[DashboardElement, int]] = {}

    # --- queries ------------------------------------------------------------

    def events(self) -> list[Event]:
        """All events in chronological order."""
        return sorted(self._events.values(), key=lambda e: (e.start_ms, e.timestamp_ms, e.category))

    def event(self, event_id) -> Event | None:
        return self._events.get(event_id)

    def __len__(self):
        return len(self._events)

    def clip_range(self, event: Event) -> tuple[int, int]:
        return event.clip_range(self.point_before_ms, self.point_after_ms, self.video_duration_ms or None)

    def categories(self) -> list[str]:
        seen = []
        for e in self.events():
            if e.category not in seen:
                seen.append(e.category)
        return seen

    def filter(self, category=None, qualifier=None) -> list[Event]:
        """Events matching a category and/or a (descriptor name, value) pair."""
        result = []
        for e in self.events():
            if category is not None and e.category != category:
                continue
            if qualifier is not None and e.qualifiers.get(qualifier[0]) != qualifier[1]:
                continue
            result.append(e)
        return result

    # --- user actions (undoable) --------------------------------------------

    def tag(self, element: DashboardElement, position_ms: int) -> Event:
        """Create an event for a point/duration button pressed at `position_ms`."""
        if element.type == EVENT_TOGGLE:
            raise ValueError("los eventos de grabación se crean con toggle()")
        position_ms = max(0, int(position_ms))
        if element.type == EVENT_DURATION:
            start = max(0, position_ms - element.lead_ms)
            end = position_ms + element.lag_ms
            if self.video_duration_ms:
                end = min(end, self.video_duration_ms)
            kind = DURATION
        else:
            start = end = position_ms
            kind = POINT
        event = Event(category_id=element.id, category=element.label, kind=kind,
                      timestamp_ms=position_ms, start_ms=start, end_ms=end, color=element.color)
        event.drawings = self._drawings_for(event)
        self.undo_stack.push(AddEventsCommand(self, [event], f"Etiquetar «{element.label}»"))
        self.eventTagged.emit(event.id)
        return event

    # --- interactive recordings (event_toggle buttons) ------------------------

    def recordings(self) -> dict[str, int]:
        """element id -> start position (ms) of the recordings in progress."""
        return {eid: start for eid, (_e, start) in self._recordings.items()}

    def is_recording(self, element_id) -> bool:
        return element_id in self._recordings

    def toggle(self, element: DashboardElement, position_ms: int) -> Event | None:
        """First press starts recording; the second one ends it and returns the new event."""
        if element.id in self._recordings:
            return self.stop_recording(element.id, position_ms)
        self.start_recording(element, position_ms)
        return None

    def start_recording(self, element: DashboardElement, position_ms: int) -> list[Event]:
        """Start recording `element`; returns the events closed because they share its group."""
        closed = []
        if element.group:
            for other_id, (other, _start) in list(self._recordings.items()):
                if other.group == element.group:
                    event = self.stop_recording(other_id, position_ms)
                    if event:
                        closed.append(event)
        self._recordings[element.id] = (element, max(0, int(position_ms)))
        self.recordingChanged.emit()
        return closed

    def stop_recording(self, element_id, position_ms: int) -> Event | None:
        element, start = self._recordings.pop(element_id, (None, None))
        if element is None:
            return None
        end = max(0, int(position_ms))
        start, end = min(start, end), max(start, end)  # the user may have scrubbed backwards
        start = max(0, start - element.lead_ms)
        end += element.lag_ms
        if self.video_duration_ms:
            end = min(end, self.video_duration_ms)
        event = Event(category_id=element.id, category=element.label, kind=DURATION,
                      timestamp_ms=start, start_ms=start, end_ms=end, color=element.color)
        event.drawings = self._drawings_for(event)
        self.recordingChanged.emit()
        self.undo_stack.push(AddEventsCommand(self, [event], f"Grabar «{element.label}»"))
        self.eventTagged.emit(event.id)
        return event

    def cancel_recording(self, element_id=None):
        """Discard one recording (or all of them) without creating events."""
        if element_id is None:
            self._recordings.clear()
        else:
            self._recordings.pop(element_id, None)
        self.recordingChanged.emit()

    def set_details(self, event_id, qualifiers: dict, location):
        """Replace qualifiers and location in one undoable step (descriptor dialog)."""
        old = self._events.get(event_id)
        if old is None:
            return
        new = old.copy()
        new.qualifiers = {k: v for k, v in qualifiers.items() if v}
        new.location = tuple(location) if location else None
        if new.qualifiers != old.qualifiers or new.location != old.location:
            self.undo_stack.push(UpdateEventCommand(self, old, new, f"Descriptores de «{old.category}»"))

    def update_qualifiers(self, changes: dict, text="Editar descriptores", locations=None):
        """`changes`: {event id: new qualifiers dict}; `locations`: optional {event id: location}.
        Everything is applied as one undo step."""
        locations = locations or {}
        olds, news = [], []
        for event_id, qualifiers in changes.items():
            old = self._events.get(event_id)
            if old is None:
                continue
            new = old.copy()
            new.qualifiers = {k: v for k, v in qualifiers.items() if k and v}
            if event_id in locations:
                new.location = tuple(locations[event_id]) if locations[event_id] else None
            if new.qualifiers != old.qualifiers or new.location != old.location:
                olds.append(old)
                news.append(new)
        if news:
            self.undo_stack.push(UpdateEventsCommand(self, olds, news, text))
        return len(news)

    def qualifier_usage(self) -> dict:
        """{descriptor name: {value: number of events}} over all events."""
        usage = {}
        for e in self._events.values():
            for name, value in e.qualifiers.items():
                usage.setdefault(name, {})
                usage[name][value] = usage[name].get(value, 0) + 1
        return usage

    def rename_qualifier(self, name, new_name, value=None, new_value=None):
        """Rename a descriptor (value None) or one of its values in every event.
        Renaming onto an existing descriptor merges them (the renamed value wins)."""
        changes = {}
        for e in self._events.values():
            if name not in e.qualifiers or (value is not None and e.qualifiers[name] != value):
                continue
            q = dict(e.qualifiers)
            current = q.pop(name)
            q[new_name] = new_value if value is not None else current
            changes[e.id] = q
        what = f"{name}: {value} → {new_value}" if value is not None else f"{name} → {new_name}"
        return self.update_qualifiers(changes, f"Renombrar {what}")

    def remove_qualifier(self, name, value=None):
        """Remove a descriptor (or only one of its values) from every event."""
        changes = {}
        for e in self._events.values():
            if name in e.qualifiers and (value is None or e.qualifiers[name] == value):
                q = dict(e.qualifiers)
                q.pop(name)
                changes[e.id] = q
        what = f"{name}: {value}" if value is not None else name
        return self.update_qualifiers(changes, f"Quitar {what}")

    def remove(self, event_ids):
        events = [self._events[i] for i in event_ids if i in self._events]
        if events:
            text = "Eliminar evento" if len(events) == 1 else f"Eliminar {len(events)} eventos"
            self.undo_stack.push(RemoveEventsCommand(self, events, text))

    def set_qualifier(self, event_id, name: str, value: str | None):
        """Set (or clear, with None) a descriptor value on an event."""
        old = self._events.get(event_id)
        if old is None or old.qualifiers.get(name) == value:
            return
        new = old.copy()
        if value is None:
            new.qualifiers.pop(name, None)
        else:
            new.qualifiers[name] = value
        self.undo_stack.push(UpdateEventCommand(self, old, new, f"{name}: {value or '—'}"))

    def set_location(self, event_id, location):
        old = self._events.get(event_id)
        if old is None:
            return
        new = old.copy()
        new.location = tuple(location) if location else None
        self.undo_stack.push(UpdateEventCommand(self, old, new, "Posición en el campo"))

    def set_times(self, event_id, start_ms: int, end_ms: int):
        old = self._events.get(event_id)
        if old is None:
            return
        new = old.copy()
        new.start_ms, new.end_ms = min(start_ms, end_ms), max(start_ms, end_ms)
        if new.kind == POINT:
            new.timestamp_ms = new.start_ms
            new.end_ms = new.start_ms
        new.drawings = self._drawings_for(new)
        self.undo_stack.push(UpdateEventCommand(self, old, new, "Ajustar tiempos"))

    # --- loading ------------------------------------------------------------

    def replace_all(self, events):
        """Load a set of events (e.g. from a file); not undoable."""
        self._events = {e.id: e for e in events}
        self._refresh_drawings()
        self.eventsChanged.emit()

    def clear(self):
        self._recordings.clear()
        self.recordingChanged.emit()
        self.replace_all([])

    # --- drawings -----------------------------------------------------------

    def set_annotation_times(self, annotation_times):
        """`annotation_times`: list of (annotation id, timestamp_ms)."""
        self._annotation_times = list(annotation_times)
        if self._refresh_drawings():
            self.eventsChanged.emit()

    def set_point_margins(self, before_ms: int, after_ms: int):
        self.point_before_ms, self.point_after_ms = before_ms, after_ms
        if self._refresh_drawings():
            self.eventsChanged.emit()

    def _drawings_for(self, event: Event) -> list[str]:
        start, end = self.clip_range(event)
        return [uid for uid, ms in self._annotation_times if start <= ms <= end]

    def _refresh_drawings(self) -> bool:
        changed = False
        for e in self._events.values():
            drawings = self._drawings_for(e)
            if drawings != e.drawings:
                e.drawings = drawings
                changed = True
        return changed

    # --- primitives used by the undo commands -------------------------------

    def _insert(self, events):
        for e in events:
            copy = e.copy()
            copy.drawings = self._drawings_for(copy)
            self._events[copy.id] = copy
        self.eventsChanged.emit()

    def _remove(self, ids):
        for i in ids:
            self._events.pop(i, None)
        self.eventsChanged.emit()

    def _replace_many(self, events):
        for event in events:
            copy = event.copy()
            copy.drawings = self._drawings_for(copy)
            self._events[copy.id] = copy
        self.eventsChanged.emit()
        for event in events:
            self.eventUpdated.emit(event.id)

    def _replace(self, event):
        copy = event.copy()
        copy.drawings = self._drawings_for(copy)
        self._events[copy.id] = copy
        self.eventsChanged.emit()
        self.eventUpdated.emit(copy.id)
