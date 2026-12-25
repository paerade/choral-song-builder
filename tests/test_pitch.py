"""Keyboard and wheel pitch semantics independent of the input device."""
import unittest
from copy import deepcopy

from choral_builder.model import Event, PPQ, Project, degree, parse_pitch, validate_project
from choral_builder.pitch import held_position, shifted_pitch
from choral_builder.session import Refused, Session


class PitchTests(unittest.TestCase):
    def test_whole_half_and_diatonic_steps(self):
        c = Project("E to F")
        self.assertEqual(shifted_pitch(c, 64, "whole", 1), (66, "F#4"))
        self.assertEqual(shifted_pitch(c, 64, "half", 1), (65, "F4"))
        self.assertEqual(shifted_pitch(c, 64, "scale", 1), (65, "F4"))
        self.assertEqual(shifted_pitch(c, 66, "scale", -1), (65, "F4"))
        self.assertEqual(shifted_pitch(c, 66, "scale", 2), (69, "A4"))
        self.assertEqual(shifted_pitch(c, 71, "scale", 1), (72, "C5"))
        self.assertEqual(shifted_pitch(Project("Flat", tonic="F"), 69, "half", 1), (70, "Bb4"))

    def test_minor_scale_and_raised_leading_tone(self):
        project = Project("Natural minor", tonic="A", mode="minor")
        self.assertEqual(shifted_pitch(project, 69, "scale", -1), (67, "G4"))
        pitch, name = shifted_pitch(project, 67, "half", 1)
        self.assertEqual((pitch, name), (68, "G#4"))
        self.assertEqual(degree(pitch, "A", "minor", name), "♯7")

    def test_octave_preserves_exact_spelling(self):
        project = Project("Octave")
        for initial, written in (("Db4", "Db5"), ("B#3", "B#4"), ("Cb4", "Cb5")):
            pitch = parse_pitch(initial)
            self.assertEqual(shifted_pitch(project, pitch, "octave", 1, initial),
                             (pitch + 12, written))

    def test_selecting_continuation_updates_only_that_tied_note(self):
        project = Project("Ties", tune=[Event(4 * PPQ, 67)])
        project.setting.voices["A"] = [
            Event(PPQ, 60), Event(PPQ, 60, tie=True), Event(PPQ, 60, tie=True), Event(PPQ, 60),
        ]
        session = Session(project)
        original = project.active
        session.add_setting("Edited")
        before = deepcopy(project.settings[original].voices["A"])
        self.assertEqual(session.transpose("A", 1, "whole", -1), 58)
        self.assertEqual(project.settings[original].voices["A"], before)
        line = session.track("A")
        self.assertEqual([e.pitch for e in line], [58, 58, 58, 60])
        self.assertEqual([e.tie for e in line], [False, True, True, False])
        self.assertEqual([e.locked for e in line], [True, True, True, False])
        self.assertEqual([e.duration for e in line], [PPQ] * 4)
        session.undo()
        self.assertEqual(session.track("A"), before)
        self.assertEqual(session.transpose("A", 2, "half", 1), 61)
        self.assertEqual([e.pitch for e in session.track("A")], [61, 61, 61, 60])
        validate_project(project)

    def test_boundaries_and_silent_slots_do_not_mutate(self):
        project = Project("Edges", tune=[Event(4 * PPQ, 67)])
        project.setting.voices["B"] = [Event(PPQ, 0), Event(PPQ, 127), Event(PPQ, rest=True), Event(PPQ)]
        session = Session(project)
        before = deepcopy(project)
        for index, unit, steps in ((0, "scale", -1), (1, "whole", 1), (2, "half", 1),
                                   (3, "half", -1), (-1, "octave", 1), (4, "half", 1)):
            with self.assertRaises(Refused):
                session.transpose("B", index, unit, steps)
        self.assertEqual(project, before)
        self.assertFalse(session.can_undo)

    def test_multistep_scale_actions_respect_midi_edges(self):
        project = Project("Scale")
        self.assertEqual(shifted_pitch(project, 64, "scale", -2), (60, "C4"))
        self.assertEqual(shifted_pitch(project, 64, "scale", 0), (64, "E4"))
        for start, steps in [(127, 1), (0, -1), (60, 10000)]:
            with self.assertRaises(ValueError):
                shifted_pitch(project, start, "scale", steps)

    def test_wheel_undo_keeps_settings_and_different_notes_separate(self):
        project = Project("Wheel edits", tune=[Event(PPQ, 67), Event(PPQ, 69)])
        project.setting.voices["A"] = [Event(PPQ, 60), Event(PPQ, 62)]
        project.setting.chords = {0: "I"}
        project.setting.pinned = [0]
        session = Session(project)
        first = project.active
        session.add_setting("Edited")
        group = object()
        session.transpose("A", 0, "half", 1, group=group)
        session.transpose("A", 0, "half", 1, group=group)
        session.transpose("A", 1, "half", 1, group=group)
        session.select(first)
        session.transpose("A", 1, "half", 1, group=group)
        self.assertEqual([e.pitch for e in session.track("A")], [60, 63])
        session.undo()
        self.assertEqual([e.pitch for e in session.track("A")], [60, 62])
        session.undo()
        self.assertEqual(project.active, "Edited")
        self.assertEqual([e.pitch for e in session.track("A")], [62, 62])
        session.undo()
        self.assertEqual([e.pitch for e in session.track("A")], [60, 62])
        self.assertFalse(session.track("A")[0].locked)
        session.redo()
        self.assertEqual(session.track("A")[0].pitch, 62)
        self.assertTrue(session.track("A")[0].locked)
        self.assertEqual(project.setting.pinned, [0])
        self.assertEqual(project.setting.chords[0], "I")
        validate_project(project)

    def test_slot_at_time_in_an_independent_rhythm(self):
        tracks = {"T": [Event(2 * PPQ, 56), Event(PPQ, rest=True), Event(PPQ)]}
        probes = [-1, 0, PPQ + 1, 2 * PPQ, 3 * PPQ, 4 * PPQ]
        self.assertEqual([held_position(tracks, "T", t) for t in probes], [None, 0, 0, 1, 2, None])


if __name__ == "__main__":
    unittest.main()
