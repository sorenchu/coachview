"""Dictated descriptors: `python -m unittest tests.test_voice` (no microphone or model needed)."""

import unittest

from coachview.core.voice import (ACCEPT, CANCEL, CHOOSE, CLEAR, PAUSE, PLAY, PLAYER_COMMANDS, STOP, UNDO, Interpreter, Target,
                                  number_words, spoken, substitutes, targets_from, tokens)
from coachview.models.dashboard import default_dashboard

# Words of the default dashboard that the small Spanish Vosk model does not know.
UNKNOWN = {"mele", "pilier", "talonador", "touche", "placaje"}


def known(word):
    return word not in UNKNOWN


def interpreter(*names):
    descriptors = [d for d in default_dashboard().descriptors() if not names or d.label in names]
    return Interpreter(targets_from(descriptors), known)


def chosen(actions):
    return [(a.name, a.value) for a in actions if a.kind == CHOOSE]


class NumbersTest(unittest.TestCase):
    def test_words_and_figures(self):
        self.assertEqual(tokens("veintidós rival"), ["22", "rival"])
        self.assertEqual(tokens("treinta y dos"), ["32"])
        self.assertEqual(tokens("Nº 8"), ["numero", "8"])
        self.assertEqual(number_words(22), "veintidós")
        self.assertEqual(number_words(45), "cuarenta y cinco")
        self.assertEqual(spoken("9 · Medio de melé"), "nueve medio de melé")


class InterpretTest(unittest.TestCase):
    def setUp(self):
        self.rugby = interpreter("Equipo", "Resultado", "Zona", "Jugador")

    def test_single_options(self):
        self.assertEqual(chosen(self.rugby.interpret("éxito")), [("Resultado", "Éxito")])
        self.assertEqual(chosen(self.rugby.interpret("rival")), [("Equipo", "Rival")])
        self.assertEqual(chosen(self.rugby.interpret("veintidós rival")), [("Zona", "22 rival")])

    def test_several_in_one_sentence(self):
        actions = self.rugby.interpret("propio fallo medio campo nueve medio de")
        self.assertEqual(chosen(actions), [("Equipo", "Propio"), ("Resultado", "Fallo"),
                                           ("Zona", "Medio campo"), ("Jugador", "9 · Medio de melé")])

    def test_player_by_number_or_by_name(self):
        self.assertEqual(chosen(self.rugby.interpret("diez")), [("Jugador", "10 · Apertura")])
        self.assertEqual(chosen(self.rugby.interpret("zaguero")), [("Jugador", "15 · Zaguero")])
        # "Talonador" is unknown to the model: the number is enough.
        self.assertEqual(chosen(self.rugby.interpret("jugador dos")), [("Jugador", "2 · Talonador")])

    def test_descriptor_name_removes_ambiguity(self):
        both = interpreter("Jugador", "Saque a")
        self.assertEqual(chosen(both.interpret("saque a nueve")), [("Saque a", "9 · Medio de melé")])
        # Without a name, the first empty one.
        self.assertEqual(chosen(both.interpret("nueve", filled={"Jugador"})), [("Saque a", "9 · Medio de melé")])

    def test_ambiguous_partial_word_is_ignored(self):
        descriptors = [d for d in default_dashboard().descriptors() if d.label in ("Zona", "Salida")]
        full_vocabulary = Interpreter(targets_from(descriptors))
        # "medio" alone could be "Medio campo" or "Medio de melé".
        self.assertEqual(chosen(full_vocabulary.interpret("medio")), [])
        self.assertEqual(chosen(full_vocabulary.interpret("salida medio")), [("Salida", "Medio de melé")])
        # Without "melé" in the model, "medio de melé" arrives as "medio": it is the whole label.
        scrum = interpreter("Zona", "Salida")
        self.assertEqual(chosen(scrum.interpret("medio de")), [("Salida", "Medio de melé")])
        self.assertEqual(chosen(scrum.interpret("medio campo")), [("Zona", "Medio campo")])
        self.assertEqual(chosen(scrum.interpret("número ocho")), [("Salida", "Nº 8")])

    def test_number_descriptor(self):
        lineout = interpreter("Jugadores en touche", "Saque a")
        # "touche" is unknown: "jugadores en" is enough for the name.
        self.assertEqual(chosen(lineout.interpret("jugadores en cinco")), [("Jugadores en touche", "5")])
        self.assertEqual(chosen(lineout.interpret("jugadores en nueve")), [])  # out of range 2–7

    def test_commands(self):
        kinds = [a.kind for a in self.rugby.interpret("éxito listo")]
        self.assertEqual(kinds, [CHOOSE, ACCEPT])
        self.assertEqual([a.kind for a in self.rugby.interpret("cancelar")], [CANCEL])
        clear = self.rugby.interpret("quitar zona")
        self.assertEqual([(a.kind, a.name) for a in clear], [(CLEAR, "Zona")])

    def test_unknown_words_change_nothing(self):
        self.assertEqual(self.rugby.interpret("hola qué tal"), [])

    def test_grammar_phrases(self):
        phrases = self.rugby.phrases()
        self.assertIn("veintidós rival", phrases)
        self.assertIn("zona medio campo", phrases)
        self.assertIn("listo", phrases)
        self.assertIn("nueve medio de melé", phrases)


class TaggingTest(unittest.TestCase):
    """Saying an event of the dashboard in the main window."""

    def setUp(self):
        labels = [e.label for e in default_dashboard().event_buttons()]
        words = {w for label in labels for w in tokens(label)}
        vocabulary = (words - UNKNOWN) | {"placa", "touch", "mel"}
        self.vocabulary = vocabulary
        self.aliases = substitutes(words, vocabulary.__contains__)
        self.events = Interpreter([Target("Evento", labels)], vocabulary.__contains__, PLAYER_COMMANDS, self.aliases)

    def test_unknown_words_are_said_by_their_beginning(self):
        self.assertEqual(self.aliases, {"placaje": "placa", "touche": "touch", "mele": "mel"})
        phrases = self.events.phrases(with_names=False)
        self.assertIn("placa", phrases)
        self.assertIn("placa fallado", phrases)
        self.assertNotIn("evento", phrases)

    def test_events(self):
        self.assertEqual(chosen(self.events.interpret("placa")), [("Evento", "Placaje")])
        self.assertEqual(chosen(self.events.interpret("placa fallado")), [("Evento", "Placaje fallado")])
        self.assertEqual(chosen(self.events.interpret("golpe de castigo")), [("Evento", "Golpe de castigo")])
        self.assertEqual(chosen(self.events.interpret("touch")), [("Evento", "Touche")])

    def test_player_commands(self):
        self.assertEqual([a.kind for a in self.events.interpret("pausa")], [PAUSE])
        self.assertEqual([a.kind for a in self.events.interpret("continuar")], [PLAY])
        self.assertEqual([a.kind for a in self.events.interpret("deshacer")], [UNDO])
        self.assertEqual(self.events.interpret("listo"), [])  # dialog commands do not apply here

    def test_end_recording(self):
        self.assertEqual([a.kind for a in self.events.interpret("fin")], [STOP])
        actions = self.events.interpret("fin posesión propia")
        self.assertEqual([(a.kind, a.value) for a in actions], [(STOP, None), (CHOOSE, "Posesión propia")])
        actions = self.events.interpret("terminar posesión rival")
        self.assertEqual([(a.kind, a.value) for a in actions], [(STOP, None), (CHOOSE, "Posesión rival")])


if __name__ == "__main__":
    unittest.main()
