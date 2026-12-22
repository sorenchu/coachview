"""Dictating descriptors: turns recognised speech into descriptor choices (no Qt, no audio).

The speech recogniser (Vosk, in `ui.voice_input`) is limited to the words of the
descriptors being asked plus a few commands, so the text it returns is short and close
to the labels. `interpret()` maps that text to actions:

* "éxito", "veintidós rival", "nueve medio de melé" → choose that option;
* "zona medio campo", "jugadores en touche cinco" → the descriptor name first removes ambiguity;
* a bare number picks the option that starts with it ("nueve" → "9 · Medio de melé") or
  fills a number descriptor;
* "quitar zona" clears a descriptor; "listo" / "guardar" / "aceptar" save; "cancelar" skips.

Words the recogniser does not know (its `known` predicate) are replaced by a known word
they start with ("placaje" → "placa", "touche" → "touch", see `substitutes()`), or left out
of the labels, so "Medio de melé" is still found from "medio".

The same interpreter, with other commands, tags events from the main window: "placaje",
"golpe de castigo"; "pausa" / "continuar" control the video, "deshacer" undoes and "fin"
(alone or with the event: "fin posesión propia") ends a recording event.
"""

import re
import unicodedata
from dataclasses import dataclass

NUMBER = "number"

ACCEPT = "accept"
CANCEL = "cancel"
CLEAR = "clear"
CHOOSE = "choose"
PAUSE = "pause"
PLAY = "play"
UNDO = "undo"
STOP = "stop"        # end a recording event ("fin", "fin posesión propia")

ACCEPT_WORDS = ("listo", "guardar", "aceptar", "vale")
CANCEL_WORDS = ("cancelar", "omitir")
CLEAR_WORDS = ("quitar", "borrar")

# Commands of the descriptor dialog, and of the main window (tagging by voice).
DIALOG_COMMANDS = {**{w: ACCEPT for w in ACCEPT_WORDS}, **{w: CANCEL for w in CANCEL_WORDS}}
PLAYER_COMMANDS = {"pausa": PAUSE, "para": PAUSE, "stop": PAUSE, "alto": PAUSE,
                   "continuar": PLAY, "continua": PLAY, "sigue": PLAY, "seguir": PLAY, "play": PLAY,
                   "deshacer": UNDO,
                   "fin": STOP, "terminar": STOP, "termina": STOP, "finalizar": STOP, "acabar": STOP,
                   "acaba": STOP, "corta": STOP, "cortar": STOP}
MIN_SUBSTITUTE = 3   # letters of the shortest known word that may stand for an unknown one

# Ignored when matching (articles, prepositions and "número" in labels such as "Nº 8").
STOPWORDS = {"de", "del", "la", "el", "los", "las", "a", "al", "en", "y", "numero", "n", "no"}

_UNITS = ["cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve",
          "diez", "once", "doce", "trece", "catorce", "quince", "dieciséis", "diecisiete", "dieciocho",
          "diecinueve", "veinte", "veintiuno", "veintidós", "veintitrés", "veinticuatro", "veinticinco",
          "veintiséis", "veintisiete", "veintiocho", "veintinueve"]
_TENS = {30: "treinta", 40: "cuarenta", 50: "cincuenta", 60: "sesenta", 70: "setenta", 80: "ochenta",
         90: "noventa"}


def number_words(n: int) -> str:
    """Spanish words for 0..199 ("veintidós", "treinta y cinco", "ciento dos")."""
    if n < 30:
        return _UNITS[n]
    if n < 100:
        tens, unit = divmod(n, 10)
        return _TENS[tens * 10] + (f" y {_UNITS[unit]}" if unit else "")
    if n == 100:
        return "cien"
    if n < 200:
        return "ciento " + number_words(n - 100)
    return str(n)


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


_WORD_VALUES = {strip_accents(w): i for i, w in enumerate(_UNITS)}
_WORD_VALUES.update({"veintiun": 21})
_TENS_VALUES = {strip_accents(w): v for v, w in _TENS.items()}
_TENS_VALUES.update({"cien": 100, "ciento": 100})


def tokens(text: str) -> list[str]:
    """Lower-case words without accents; numbers (in figures or in words) become figures."""
    text = strip_accents(text.lower()).replace("nº", " numero ").replace("n.º", " numero ")
    words = re.findall(r"\d+|[a-zñ]+", text)
    result = []
    i = 0
    while i < len(words):
        word = words[i]
        value = None
        if word in _WORD_VALUES:
            value = _WORD_VALUES[word]
        elif word in _TENS_VALUES:
            value = _TENS_VALUES[word]
            if value < 100 and words[i + 1:i + 2] == ["y"] and _WORD_VALUES.get(words[i + 2] if i + 2 < len(words) else "", 99) < 10:
                value += _WORD_VALUES[words[i + 2]]      # "treinta y dos"
                i += 2
            elif word == "ciento" and i + 1 < len(words) and (words[i + 1] in _WORD_VALUES or words[i + 1] in _TENS_VALUES):
                rest = tokens(" ".join(words[i + 1:i + 4]))  # "ciento veinte", "ciento treinta y uno"
                value += int(rest[0])
                i += len(number_words(int(rest[0])).split())
        result.append(str(value) if value is not None else word)
        i += 1
    return result


def spoken(text: str) -> str:
    """Label as it is said: figures written in words, symbols removed ("22 propia" → "veintidós propia")."""
    text = text.lower().replace("nº", " número ").replace("n.º", " número ")
    parts = re.findall(r"\d+|[^\W\d_]+", text)
    return " ".join(number_words(int(p)) if p.isdigit() and int(p) < 200 else p for p in parts)


@dataclass
class Target:
    """What can be dictated for one descriptor."""
    name: str
    options: list            # option labels (buttons / dropdown)
    kind: str = "buttons"    # "buttons" | "dropdown" | "number"
    minimum: int = 0
    maximum: int = 0


@dataclass
class Action:
    kind: str                # CHOOSE | CLEAR | ACCEPT | CANCEL
    name: str | None = None
    value: str | None = None


def targets_from(descriptors) -> list[Target]:
    """Targets for dashboard descriptor elements."""
    return [Target(d.label, [o.label for o in d.options], d.display,
                   getattr(d, "min_value", 0), getattr(d, "max_value", 0)) for d in descriptors]


def substitutes(words, known) -> dict:
    """{unknown word: the longest known word it starts with} ("placaje" → "placa").

    Said aloud, the unknown word sounds like that beginning, and the recogniser (limited
    to the dialog's phrases) returns it."""
    result = {}
    for word in words:
        if word.isdigit() or known(word):
            continue
        for n in range(len(word) - 1, MIN_SUBSTITUTE - 1, -1):
            if known(word[:n]):
                result[word] = word[:n]
                break
    return result


def _content(words, known=None, aliases=None) -> list[str]:
    if aliases:
        words = [aliases.get(w, w) for w in words]
    return [w for w in words if w not in STOPWORDS and (known is None or w.isdigit() or known(w))]


class Interpreter:
    """Matches recognised text against the descriptors of one dialog."""

    def __init__(self, targets, known=None, commands=None, aliases=None):
        self.targets = list(targets)
        # `known(word)` (accent-free) tells whether the recogniser can produce a word;
        # `aliases` {unknown: known} are said in its place (see substitutes()).
        self.known = known
        self.aliases = dict(aliases or {})
        self.commands = dict(DIALOG_COMMANDS if commands is None else commands)
        self.names = [(t, _content(tokens(t.name), known, self.aliases)) for t in self.targets]
        self.options = []    # (target, label, content tokens)
        for t in self.targets:
            if t.kind == NUMBER:
                continue
            for label in t.options:
                words = _content(tokens(label), known, self.aliases)
                if words:
                    self.options.append((t, label, words))
                if len(words) > 1 and words[0].isdigit():
                    # "15 · Zaguero" can also be said by its name alone
                    self.options.append((t, label, words[1:]))

    # --- recogniser vocabulary --------------------------------------------------

    def phrases(self, with_names=True) -> list[str]:
        """Phrases for the recogniser's grammar (labels as said, with and without the descriptor name)."""
        result = set()
        for t in self.targets:
            name = self._say(t.name)
            if with_names:
                result.add(name)
                result.add(f"{CLEAR_WORDS[0]} {name}")
            values = ([self._say(o) for o in t.options] if t.kind != NUMBER
                      else [number_words(n) for n in range(t.minimum, t.maximum + 1)])
            for value in values:
                result.add(value)
                if with_names:
                    result.add(f"{name} {value}")
        result.update(self.commands)
        return sorted(result)

    def _say(self, label):
        words = spoken(label).split()
        return " ".join(self.aliases.get(strip_accents(w), w) for w in words)

    # --- matching ---------------------------------------------------------------

    def interpret(self, text: str, filled=()) -> list[Action]:
        """Actions for one utterance. `filled`: names that already have a value (for ambiguous words)."""
        words = [w for w in tokens(text) if w not in STOPWORDS]
        actions = []
        context = None
        i = 0
        while i < len(words):
            word = words[i]
            if word in self.commands:
                actions.append(Action(self.commands[word]))
                i += 1
                continue
            if word in CLEAR_WORDS and DIALOG_COMMANDS.keys() & self.commands.keys():
                target, length = self._name_at(words, i + 1)
                if target is not None:
                    actions.append(Action(CLEAR, target.name))
                    i += 1 + length
                else:
                    i += 1
                continue
            target, length = self._name_at(words, i)
            if target is not None and (length > 1 or not self._option_at(words, i, None, filled)[2] > length):
                context = target
                i += length
                if target.kind == NUMBER and i < len(words) and words[i].isdigit():
                    value = int(words[i])
                    if target.minimum <= value <= target.maximum:
                        actions.append(Action(CHOOSE, target.name, str(value)))
                        context = None
                    i += 1
                continue
            chosen_target, label, length = self._option_at(words, i, context, filled)
            if label is not None:
                actions.append(Action(CHOOSE, chosen_target.name, label))
                context = None
                i += length
                continue
            if word.isdigit():
                number_target = self._number_target(int(word), context, filled)
                if number_target is not None:
                    actions.append(Action(CHOOSE, number_target.name, word))
                    context = None
            i += 1
        return actions

    def _name_at(self, words, i):
        best, best_len = None, 0
        for target, name in self.names:
            if name and words[i:i + len(name)] == name and len(name) > best_len:
                best, best_len = target, len(name)
        return best, best_len

    def _option_at(self, words, i, context, filled):
        """(target, label, words used) of the option said at `i`, or (None, None, 0).

        An option matches by the beginning of its label ("nueve" or "nueve medio" for
        "9 · Medio de melé"). The longest match wins; on a tie, a complete label, then the
        descriptor named just before, then one still empty, then the dashboard order."""
        candidates = []
        for order, (target, label, option) in enumerate(self.options):
            if context is not None and target is not context:
                continue
            length = 0
            while length < len(option) and i + length < len(words) and words[i + length] == option[length]:
                length += 1
            if length:
                complete = length == len(option)
                candidates.append((length, complete, target.name not in filled, -order, target, label))
        if not candidates:
            return None, None, 0
        candidates.sort(key=lambda c: c[:4], reverse=True)
        best = candidates[0]
        # A partial match shared with other labels ("medio" → "Medio campo" / "Medio de melé") is ambiguous.
        rivals = [c for c in candidates if c[0] == best[0] and c[1] == best[1] and c[2] == best[2]]
        if not best[1] and len(rivals) > 1 and len({c[5] for c in rivals}) > 1:
            return None, None, 0
        return best[4], best[5], best[0]

    def _number_target(self, value, context, filled):
        numbers = [t for t in self.targets if t.kind == NUMBER and t.minimum <= value <= t.maximum]
        if context is not None:
            return context if context in numbers else None
        empty = [t for t in numbers if t.name not in filled]
        return (empty or numbers or [None])[0]
