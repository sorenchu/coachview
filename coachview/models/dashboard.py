"""Tagging dashboard templates: a grid layout of event buttons, descriptors,
pitches and labels, saved as JSON (`format: coachview-dashboard`)."""

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .pitch import DEFAULTS as PITCH_DEFAULTS
from .pitch import FOOTBALL, RUGBY, PitchSpec

FORMAT = "coachview-dashboard"
VERSION = 1
DEFAULT_GRID = 20

EVENT_POINT = "event_point"
EVENT_DURATION = "event_duration"
EVENT_TOGGLE = "event_toggle"   # interactive recording: first press starts, second press ends
DESCRIPTOR = "descriptor"
PITCH = "pitch"
LABEL = "label"
ELEMENT_TYPES = (EVENT_POINT, EVENT_DURATION, EVENT_TOGGLE, DESCRIPTOR, PITCH, LABEL)
EVENT_TYPES = (EVENT_POINT, EVENT_DURATION, EVENT_TOGGLE)

NUMBER = "number"  # descriptor display: a number between min_value and max_value
NO_EVENTS = "-"    # applies_to marker: asked by no event (an empty list means every event)

TYPE_NAMES = {
    EVENT_POINT: "Evento puntual",
    EVENT_DURATION: "Evento con duración",
    EVENT_TOGGLE: "Evento de grabación (inicio/fin)",
    DESCRIPTOR: "Descriptor",
    PITCH: "Campo de juego",
    LABEL: "Etiqueta",
}

# Default size in grid cells for each element type.
DEFAULT_CELLS = {
    EVENT_POINT: (6, 3),
    EVENT_DURATION: (6, 3),
    EVENT_TOGGLE: (8, 3),
    DESCRIPTOR: (10, 4),
    PITCH: (16, 9),
    LABEL: (8, 2),
}


class DashboardError(ValueError):
    pass


@dataclass
class DescriptorOption:
    label: str
    hotkey: str = ""


@dataclass
class DashboardElement:
    type: str
    x: int = 0
    y: int = 0
    w: int = 120
    h: int = 60
    label: str = ""
    color: str = "#0a84ff"
    hotkey: str = ""
    # event_duration
    lead_ms: int = 5000
    lag_ms: int = 5000
    # event_toggle: starting one recording stops the others with the same group
    group: str = ""
    # descriptor
    options: list[DescriptorOption] = field(default_factory=list)
    display: str = "buttons"  # "buttons" | "dropdown" | "number"
    min_value: int = 0        # display "number"
    max_value: int = 15
    # descriptor / pitch: ids of the event buttons that ask for it (empty = every event)
    applies_to: list[str] = field(default_factory=list)
    # pitch (real dimensions, used by the heatmap)
    sport: str = RUGBY
    length_m: float = 100.0
    width_m: float = 70.0
    in_goal_m: float = 10.0
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def is_event(self) -> bool:
        return self.type in EVENT_TYPES

    def pitch_spec(self) -> PitchSpec:
        return PitchSpec(self.sport, self.length_m, self.width_m, self.in_goal_m)

    def to_dict(self) -> dict:
        data = {"id": self.id, "type": self.type, "x": self.x, "y": self.y, "w": self.w, "h": self.h,
                "label": self.label, "color": self.color}
        if self.is_event:
            data["hotkey"] = self.hotkey
        if self.type in (EVENT_DURATION, EVENT_TOGGLE):
            data["lead_ms"] = self.lead_ms
            data["lag_ms"] = self.lag_ms
        if self.type == EVENT_TOGGLE:
            data["group"] = self.group
        if self.type == DESCRIPTOR:
            data["display"] = self.display
            data["options"] = [asdict(o) for o in self.options]
            if self.display == NUMBER:
                data["min_value"] = self.min_value
                data["max_value"] = self.max_value
        if self.type in (DESCRIPTOR, PITCH):
            data["applies_to"] = list(self.applies_to)
        if self.type == PITCH:
            data["sport"] = self.sport
            data["length_m"] = self.length_m
            data["width_m"] = self.width_m
            data["in_goal_m"] = self.in_goal_m
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "DashboardElement":
        if data.get("type") not in ELEMENT_TYPES:
            raise DashboardError(f"tipo de elemento desconocido: {data.get('type')!r}")
        element = cls(type=data["type"])
        if element.type == PITCH:
            # Templates written before rugby support only had football pitches.
            element.sport = data.get("sport", FOOTBALL)
            if element.sport not in PITCH_DEFAULTS:
                raise DashboardError(f"deporte desconocido: {element.sport!r}")
            element.length_m, element.width_m, element.in_goal_m = PITCH_DEFAULTS[element.sport]
        for name in ("id", "label", "color", "hotkey", "display", "group"):
            if name in data:
                setattr(element, name, str(data[name]))
        for name in ("x", "y", "w", "h", "lead_ms", "lag_ms", "min_value", "max_value"):
            if name in data:
                setattr(element, name, int(data[name]))
        for name in ("length_m", "width_m", "in_goal_m"):
            if name in data:
                setattr(element, name, float(data[name]))
        element.options = [DescriptorOption(str(o.get("label", "")), str(o.get("hotkey", "")))
                           for o in data.get("options", [])]
        element.applies_to = [str(i) for i in data.get("applies_to", [])]
        return element

    def number_values(self) -> list[str]:
        """Values of a "number" descriptor, as stored in events."""
        return [str(n) for n in range(self.min_value, self.max_value + 1)]

    def copy(self) -> "DashboardElement":
        return DashboardElement.from_dict(self.to_dict())


@dataclass
class Dashboard:
    name: str = "Nuevo tablero"
    grid: int = DEFAULT_GRID
    elements: list[DashboardElement] = field(default_factory=list)

    def element(self, element_id) -> DashboardElement | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def event_buttons(self) -> list[DashboardElement]:
        return [e for e in self.elements if e.is_event]

    def descriptors(self) -> list[DashboardElement]:
        return [e for e in self.elements if e.type == DESCRIPTOR]

    def pitch(self) -> DashboardElement | None:
        return next((e for e in self.elements if e.type == PITCH), None)

    # --- which descriptors each event asks for ------------------------------

    def event_element(self, event) -> DashboardElement | None:
        """The button that created `event` (by id, or by name if the dashboard was rebuilt)."""
        element = self.element(event.category_id)
        if element is None or not element.is_event:
            element = next((e for e in self.event_buttons() if e.label == event.category), None)
        return element

    @staticmethod
    def applies(element, event_element) -> bool:
        """Whether a descriptor/pitch is asked for events of `event_element`
        (unknown events get everything, so nothing is hidden by mistake)."""
        return not element.applies_to or event_element is None or event_element.id in element.applies_to

    def descriptors_for(self, event) -> list[DashboardElement]:
        source = self.event_element(event)
        return [d for d in self.descriptors() if self.applies(d, source)]

    def pitch_for(self, event) -> DashboardElement | None:
        pitch = self.pitch()
        return pitch if pitch is not None and self.applies(pitch, self.event_element(event)) else None

    def set_applies(self, element, event_id, enabled: bool):
        """Ask (or stop asking) `element` for one event button; all buttons = every event."""
        all_ids = [e.id for e in self.event_buttons()]
        current = set(element.applies_to or all_ids)
        current.discard(NO_EVENTS)
        current.add(event_id) if enabled else current.discard(event_id)
        if current >= set(all_ids):
            element.applies_to = []
        else:
            element.applies_to = [i for i in all_ids if i in current] or [NO_EVENTS]

    def clean_applies_to(self):
        """Forget event buttons that no longer exist."""
        ids = {e.id for e in self.event_buttons()}
        for element in self.elements:
            if element.applies_to:
                # Keep "no event" rather than letting an emptied list mean "every event".
                element.applies_to = [i for i in element.applies_to if i in ids] or [NO_EVENTS]

    def pitch_spec(self) -> PitchSpec:
        """Geometry of the dashboard's pitch (a default rugby pitch if it has none)."""
        pitch = self.pitch()
        return pitch.pitch_spec() if pitch else PitchSpec()

    def hotkeys(self) -> dict[str, str]:
        """Normalized hotkey -> description, for every element and option."""
        keys = {}
        for e in self.elements:
            if e.is_event and e.hotkey:
                keys[e.hotkey] = e.label
            if e.type == DESCRIPTOR:
                for o in e.options:
                    if o.hotkey:
                        keys[o.hotkey] = f"{e.label}: {o.label}"
        return keys

    def validate(self, reserved=()) -> list[str]:
        """Human-readable problems: duplicate hotkeys/names, reserved keys, empty options."""
        problems = []
        seen = {}
        reserved = set(reserved)

        def check_key(key, owner):
            if not key:
                return
            if key in reserved or key.startswith(("Ctrl+", "Alt+", "Meta+")):
                problems.append(f"«{owner}»: la tecla {key} está reservada por la aplicación")
            elif key in seen:
                problems.append(f"«{owner}» y «{seen[key]}» comparten la tecla {key}")
            else:
                seen[key] = owner

        labels = {}
        for e in self.elements:
            if e.is_event:
                if not e.label.strip():
                    problems.append(f"Hay un {TYPE_NAMES[e.type].lower()} sin nombre")
                elif e.label in labels:
                    problems.append(f"Hay dos eventos llamados «{e.label}»")
                labels[e.label] = e
                check_key(e.hotkey, e.label)
            elif e.type == DESCRIPTOR:
                if not e.label.strip():
                    problems.append("Hay un descriptor sin nombre")
                if e.display == NUMBER:
                    if e.min_value > e.max_value:
                        problems.append(f"El descriptor «{e.label}»: el mínimo es mayor que el máximo")
                elif not e.options:
                    problems.append(f"El descriptor «{e.label}» no tiene opciones")
                ids = {b.id for b in self.event_buttons()}
                if e.applies_to and not any(i in ids for i in e.applies_to):
                    problems.append(f"El descriptor «{e.label}» no se pide en ningún evento")
                for o in e.options:
                    check_key(o.hotkey, f"{e.label}: {o.label}")
        names = [d.label for d in self.descriptors()]
        for name in set(names):
            if names.count(name) > 1:
                problems.append(f"Hay dos descriptores llamados «{name}»")
        if len([e for e in self.elements if e.type == PITCH]) > 1:
            problems.append("Solo se admite un campo de juego por tablero")
        return problems

    def to_dict(self) -> dict:
        return {
            "format": FORMAT,
            "version": VERSION,
            "name": self.name,
            "grid": self.grid,
            "elements": [e.to_dict() for e in self.elements],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Dashboard":
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise DashboardError("no es una plantilla de tablero de CoachView")
        if data.get("version", 0) > VERSION:
            raise DashboardError(f"versión {data.get('version')} no soportada")
        return cls(
            name=str(data.get("name", "Tablero")),
            grid=int(data.get("grid", DEFAULT_GRID)),
            elements=[DashboardElement.from_dict(e) for e in data.get("elements", [])],
        )

    def copy(self) -> "Dashboard":
        return Dashboard.from_dict(self.to_dict())

    def save(self, path):
        Path(path).write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path) -> "Dashboard":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise DashboardError(f"JSON no válido: {exc}") from exc
        return cls.from_dict(data)


def new_element(type_: str, x: int, y: int, grid: int) -> DashboardElement:
    cw, ch = DEFAULT_CELLS[type_]
    element = DashboardElement(type=type_, x=x, y=y, w=cw * grid, h=ch * grid)
    if type_ == EVENT_POINT:
        element.label, element.color = "Placaje", "#0a84ff"
    elif type_ == EVENT_DURATION:
        element.label, element.color = "Melé", "#a2845e"
    elif type_ == EVENT_TOGGLE:
        element.label, element.color = "Posesión", "#ff2d55"
        element.lead_ms = element.lag_ms = 0
    elif type_ == DESCRIPTOR:
        element.label, element.color = "Resultado", "#5856d6"
        element.options = [DescriptorOption("Éxito"), DescriptorOption("Fallo")]
    elif type_ == PITCH:
        element.label, element.color = "Campo", "#2e7d32"
    else:
        element.label, element.color = "Sección", "#8e8e93"
    return element


RUGBY_POSITIONS = [
    "1 · Pilier izquierdo", "2 · Talonador", "3 · Pilier derecho", "4 · Segunda línea",
    "5 · Segunda línea", "6 · Tercera ala ciego", "7 · Tercera ala abierto", "8 · Número 8",
    "9 · Medio de melé", "10 · Apertura", "11 · Ala izquierdo", "12 · Primer centro",
    "13 · Segundo centro", "14 · Ala derecho", "15 · Zaguero",
] + [f"{n} · Reserva" for n in range(16, 24)]


def default_dashboard() -> Dashboard:
    """Rugby union template so a fresh install is usable right away."""
    g = DEFAULT_GRID
    E = DashboardElement
    O = DescriptorOption
    scrum = E(EVENT_DURATION, 0, 16 * g, 8 * g, 3 * g, "Melé", "#a2845e", "9", 3000, 12000)
    lineout = E(EVENT_DURATION, 8 * g, 16 * g, 8 * g, 3 * g, "Touche", "#30b0c7", "0", 3000, 12000)
    return Dashboard(name="Rugby XV", grid=g, elements=[
        E(LABEL, 0, 0, 16 * g, 2 * g, "Juego abierto", "#8e8e93"),
        E(EVENT_POINT, 0, 2 * g, 8 * g, 3 * g, "Placaje", "#0a84ff", "1"),
        E(EVENT_POINT, 8 * g, 2 * g, 8 * g, 3 * g, "Placaje fallado", "#ff3b30", "2"),
        E(EVENT_POINT, 0, 5 * g, 8 * g, 3 * g, "Ruptura de línea", "#34c759", "3"),
        E(EVENT_POINT, 8 * g, 5 * g, 8 * g, 3 * g, "Ensayo", "#ffcc00", "4"),
        E(EVENT_POINT, 0, 8 * g, 8 * g, 3 * g, "Balón recuperado", "#af52de", "5"),
        E(EVENT_POINT, 8 * g, 8 * g, 8 * g, 3 * g, "Golpe de castigo", "#ff9500", "6"),
        E(EVENT_POINT, 0, 11 * g, 8 * g, 3 * g, "Avant", "#8e8e93", "7"),
        E(EVENT_POINT, 8 * g, 11 * g, 8 * g, 3 * g, "Patada", "#5ac8fa", "8"),
        E(LABEL, 0, 14 * g, 16 * g, 2 * g, "Fases estáticas", "#8e8e93"),
        scrum,
        lineout,
        E(LABEL, 0, 19 * g, 16 * g, 2 * g, "Posesión (inicio / fin)", "#8e8e93"),
        E(EVENT_TOGGLE, 0, 21 * g, 8 * g, 3 * g, "Posesión propia", "#34c759", "P", 0, 0, group="Posesión"),
        E(EVENT_TOGGLE, 8 * g, 21 * g, 8 * g, 3 * g, "Posesión rival", "#ff3b30", "R", 0, 0, group="Posesión"),
        E(DESCRIPTOR, 0, 25 * g, 16 * g, 4 * g, "Equipo", "#1c1c1e",
          options=[O("Propio", "A"), O("Rival", "S")]),
        E(DESCRIPTOR, 0, 29 * g, 16 * g, 4 * g, "Resultado", "#5856d6",
          options=[O("Éxito", "Q"), O("Fallo", "W")]),
        E(DESCRIPTOR, 0, 33 * g, 16 * g, 4 * g, "Zona", "#5856d6",
          options=[O("22 propia", "Z"), O("Medio campo", "X"), O("22 rival", "C")]),
        E(DESCRIPTOR, 0, 37 * g, 16 * g, 3 * g, "Jugador", "#5856d6", display="dropdown",
          options=[O(label) for label in RUGBY_POSITIONS]),
        # Descriptors asked only for some events (editable in the dashboard editor).
        E(DESCRIPTOR, 0, 40 * g, 8 * g, 3 * g, "Jugadores en touche", "#30b0c7", display=NUMBER,
          min_value=2, max_value=7, applies_to=[lineout.id]),
        E(DESCRIPTOR, 8 * g, 40 * g, 8 * g, 3 * g, "Saque a", "#30b0c7", display="dropdown",
          options=[O(label) for label in RUGBY_POSITIONS], applies_to=[lineout.id]),
        E(DESCRIPTOR, 0, 43 * g, 16 * g, 4 * g, "Salida", "#a2845e",
          options=[O("Nº 8"), O("Medio de melé"), O("Apertura")], applies_to=[scrum.id]),
        E(PITCH, 0, 47 * g, 16 * g, 9 * g, "Campo", "#2e7d32"),
    ])
