"""Tagging dashboard templates: a grid layout of event buttons, descriptors,
pitches and labels, saved as JSON (`format: coachview-dashboard`)."""

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

FORMAT = "coachview-dashboard"
VERSION = 1
DEFAULT_GRID = 20

EVENT_POINT = "event_point"
EVENT_DURATION = "event_duration"
DESCRIPTOR = "descriptor"
PITCH = "pitch"
LABEL = "label"
ELEMENT_TYPES = (EVENT_POINT, EVENT_DURATION, DESCRIPTOR, PITCH, LABEL)
EVENT_TYPES = (EVENT_POINT, EVENT_DURATION)

TYPE_NAMES = {
    EVENT_POINT: "Evento puntual",
    EVENT_DURATION: "Evento con duración",
    DESCRIPTOR: "Descriptor",
    PITCH: "Campo de juego",
    LABEL: "Etiqueta",
}

# Default size in grid cells for each element type.
DEFAULT_CELLS = {
    EVENT_POINT: (6, 3),
    EVENT_DURATION: (6, 3),
    DESCRIPTOR: (10, 4),
    PITCH: (16, 11),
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
    # descriptor
    options: list[DescriptorOption] = field(default_factory=list)
    display: str = "buttons"  # "buttons" | "dropdown"
    # pitch (real dimensions, used by the heatmap)
    length_m: float = 105.0
    width_m: float = 68.0
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def is_event(self) -> bool:
        return self.type in EVENT_TYPES

    def to_dict(self) -> dict:
        data = {"id": self.id, "type": self.type, "x": self.x, "y": self.y, "w": self.w, "h": self.h,
                "label": self.label, "color": self.color}
        if self.is_event:
            data["hotkey"] = self.hotkey
        if self.type == EVENT_DURATION:
            data["lead_ms"] = self.lead_ms
            data["lag_ms"] = self.lag_ms
        if self.type == DESCRIPTOR:
            data["display"] = self.display
            data["options"] = [asdict(o) for o in self.options]
        if self.type == PITCH:
            data["length_m"] = self.length_m
            data["width_m"] = self.width_m
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "DashboardElement":
        if data.get("type") not in ELEMENT_TYPES:
            raise DashboardError(f"tipo de elemento desconocido: {data.get('type')!r}")
        element = cls(type=data["type"])
        for name in ("id", "label", "color", "hotkey", "display"):
            if name in data:
                setattr(element, name, str(data[name]))
        for name in ("x", "y", "w", "h", "lead_ms", "lag_ms"):
            if name in data:
                setattr(element, name, int(data[name]))
        for name in ("length_m", "width_m"):
            if name in data:
                setattr(element, name, float(data[name]))
        element.options = [DescriptorOption(str(o.get("label", "")), str(o.get("hotkey", "")))
                           for o in data.get("options", [])]
        return element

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
                if not e.options:
                    problems.append(f"El descriptor «{e.label}» no tiene opciones")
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
        element.label, element.color = "Tiro a puerta", "#ff3b30"
    elif type_ == EVENT_DURATION:
        element.label, element.color = "Falta", "#ff9500"
    elif type_ == DESCRIPTOR:
        element.label, element.color = "Resultado", "#5856d6"
        element.options = [DescriptorOption("Éxito"), DescriptorOption("Fallo")]
    elif type_ == PITCH:
        element.label, element.color = "Campo", "#2e7d32"
    else:
        element.label, element.color = "Sección", "#8e8e93"
    return element


def default_dashboard() -> Dashboard:
    """A small football template so a fresh install is usable right away."""
    g = DEFAULT_GRID
    E = DashboardElement
    O = DescriptorOption
    return Dashboard(name="Fútbol básico", grid=g, elements=[
        E(LABEL, 0, 0, 16 * g, 2 * g, "Eventos", "#8e8e93"),
        E(EVENT_POINT, 0, 2 * g, 8 * g, 3 * g, "Tiro a puerta", "#ff3b30", "1"),
        E(EVENT_POINT, 8 * g, 2 * g, 8 * g, 3 * g, "Pase clave", "#34c759", "2"),
        E(EVENT_DURATION, 0, 5 * g, 8 * g, 3 * g, "Falta", "#ff9500", "3", 5000, 5000),
        E(EVENT_DURATION, 8 * g, 5 * g, 8 * g, 3 * g, "Contraataque", "#0a84ff", "4", 3000, 10000),
        E(EVENT_POINT, 0, 8 * g, 8 * g, 3 * g, "Recuperación", "#af52de", "5"),
        E(EVENT_POINT, 8 * g, 8 * g, 8 * g, 3 * g, "Pérdida", "#8e8e93", "6"),
        E(DESCRIPTOR, 0, 12 * g, 16 * g, 4 * g, "Resultado", "#5856d6",
          options=[O("Éxito", "Q"), O("Fallo", "W")]),
        E(DESCRIPTOR, 0, 16 * g, 16 * g, 4 * g, "Zona", "#5856d6",
          options=[O("Defensa", "Z"), O("Medio", "X"), O("Ataque", "B")]),
        E(DESCRIPTOR, 0, 20 * g, 16 * g, 3 * g, "Jugador", "#5856d6", display="dropdown",
          options=[O(f"Jugador {n}") for n in range(1, 12)]),
        E(PITCH, 0, 24 * g, 16 * g, 11 * g, "Campo", "#2e7d32"),
    ])
