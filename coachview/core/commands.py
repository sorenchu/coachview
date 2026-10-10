"""Undo/redo commands for annotation edits.

Every command exposes `frame`, the video frame it affects, so the view can jump
there when the command is undone or redone from a different frame.
"""

from PySide6.QtGui import QUndoCommand

from .annotations import apply_state


class _Command(QUndoCommand):
    def __init__(self, text: str, frame: int, applied: bool):
        super().__init__(text)
        self.frame = frame
        # Edits the user already performed interactively must not be re-applied on push().
        self._skip_redo = applied

    def redo(self):
        if self._skip_redo:
            self._skip_redo = False
            return
        self._redo()

    def _redo(self):
        raise NotImplementedError


class AddItemsCommand(_Command):
    def __init__(self, view, items, frame, text="Añadir"):
        super().__init__(text, frame, applied=False)
        self.view = view
        self.items = list(items)

    def _redo(self):
        for item in self.items:
            self.view.attach(item, self.frame)

    def undo(self):
        for item in self.items:
            self.view.detach(item)


class RemoveItemsCommand(_Command):
    def __init__(self, view, items, text="Eliminar"):
        items = list(items)
        super().__init__(text, items[0].frame, applied=False)
        self.view = view
        self.entries = [(item, item.frame) for item in items]

    def _redo(self):
        for item, _ in self.entries:
            self.view.detach(item)

    def undo(self):
        for item, frame in self.entries:
            self.view.attach(item, frame)


class MoveCommand(_Command):
    def __init__(self, moves):
        """`moves`: list of (item, old_pos, new_pos); the items are already moved."""
        super().__init__("Mover", moves[0][0].frame, applied=True)
        self.moves = moves

    def _redo(self):
        for item, _, new in self.moves:
            item.setPos(new)

    def undo(self):
        for item, old, _ in self.moves:
            item.setPos(old)


class TransformCommand(_Command):
    def __init__(self, item, old_state, new_state, text):
        super().__init__(text, item.frame, applied=True)
        self.item = item
        self.old_state = old_state
        self.new_state = new_state

    def _redo(self):
        apply_state(self.item, self.new_state)

    def undo(self):
        apply_state(self.item, self.old_state)


class StyleCommand(_Command):
    def __init__(self, items, old_styles, new_styles):
        super().__init__("Cambiar estilo", items[0].frame, applied=False)
        self.items = list(items)
        self.old_styles = list(old_styles)
        self.new_styles = list(new_styles)

    def _redo(self):
        for item, style in zip(self.items, self.new_styles):
            item.set_style(style)

    def undo(self):
        for item, style in zip(self.items, self.old_styles):
            item.set_style(style)


class TextEditCommand(_Command):
    def __init__(self, item, old_text, new_text):
        super().__init__("Editar texto", item.frame, applied=True)
        self.item = item
        self.old_text = old_text
        self.new_text = new_text

    def _redo(self):
        self.item.setPlainText(self.new_text)

    def undo(self):
        self.item.setPlainText(self.old_text)


class CalibrationCommand(QUndoCommand):
    def __init__(self, view, old_value, new_value):
        super().__init__("Calibrar escala" if new_value else "Quitar calibración")
        self.frame = None
        self.view = view
        self.old_value = old_value
        self.new_value = new_value

    def redo(self):
        self.view.apply_calibration(self.new_value)

    def undo(self):
        self.view.apply_calibration(self.old_value)


class TrackEditCommand(_Command):
    """Change of a player track (end, correction, re-tracking); `frame` is where it happened."""

    def __init__(self, view, item, old_state, new_state, text, frame):
        super().__init__(text, frame, applied=False)
        self.view = view
        self.item = item
        self.old_state = old_state
        self.new_state = new_state

    def _redo(self):
        self.item.set_state(self.new_state)
        self.view.track_state_changed(self.item)

    def undo(self):
        self.item.set_state(self.old_state)
        self.view.track_state_changed(self.item)


class GeometryCommand(_Command):
    """Vertices moved or a line bent with the selection handles (already applied while dragging)."""

    def __init__(self, item, old_geometry, new_geometry, text="Editar forma"):
        super().__init__(text, item.frame, applied=True)
        self.item = item
        self.old = old_geometry
        self.new = new_geometry

    def _redo(self):
        self.item.set_geometry(self.new)

    def undo(self):
        self.item.set_geometry(self.old)
