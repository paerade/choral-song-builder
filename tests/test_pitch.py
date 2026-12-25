"""Keyboard and wheel pitch semantics independent of the input device."""
import unittest
from copy import deepcopy

from choral_builder.model import Event, PPQ, Project, degree, parse_pitch, validate_project
from choral_builder.pitch import adjust_pitch, held_position, shifted_pitch, tie_bounds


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
        project = Project("Ties")
        line = [Event(PPQ, 60), Event(PPQ, 60, tie=True), Event(PPQ, tie=True), Event(PPQ, 60)]
        project.tracks["A"] = line
        before = project.fingerprint()
        variant = deepcopy(project.tracks)
        self.assertEqual(tie_bounds(line, 1), (0, 3))
        self.assertTrue(adjust_pitch(project, variant, "A", 1, "whole", -1))
        self.assertEqual(project.fingerprint(), before)
        self.assertEqual([e.pitch for e in variant["A"]], [58, 58, 58, 60])
        self.assertEqual([e.tie for e in variant["A"]], [False, True, True, False])
        self.assertEqual([e.duration for e in variant["A"]], [PPQ] * 4)
        self.assertTrue(adjust_pitch(project, project.tracks, "A", 2, "half", 1))
        self.assertEqual([e.pitch for e in line], [61, 61, 61, 60])
        validate_project(project)

    def test_boundaries_and_silent_slots_do_not_mutate(self):
        project = Project("Edges")
        project.tracks["B"] = [Event(PPQ, 0), Event(PPQ, 127), Event(PPQ, rest=True), Event(PPQ)]
        before = project.fingerprint()
        for index, unit, steps in ((0, "scale", -1), (1, "whole", 1), (2, "half", 1),
                                   (3, "half", -1), (-1, "octave", 1), (4, "half", 1)):
            with self.assertRaises(ValueError):
                adjust_pitch(project, project.tracks, "B", index, unit, steps)
        self.assertFalse(adjust_pitch(project, project.tracks, "B", 1, "whole", 0))
        self.assertEqual(project.fingerprint(), before)

    def test_slot_at_time_in_an_independent_rhythm(self):
        tracks = {"T": [Event(2 * PPQ, 56), Event(PPQ, rest=True), Event(PPQ)]}
        probes = [-1, 0, PPQ + 1, 2 * PPQ, 3 * PPQ, 4 * PPQ]
        self.assertEqual([held_position(tracks, "T", t) for t in probes], [None, 0, 0, 1, 2, None])


if __name__ == "__main__":
    unittest.main()
