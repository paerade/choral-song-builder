"""The editor previews the sounding instant, including overlapping rhythms."""
from copy import deepcopy
import unittest

from choral_builder.model import Event, PPQ, Project, Variant
from choral_builder.performance import compile_audition
from choral_builder.playback import _Synth


class AuditionTests(unittest.TestCase):
    def setUp(self):
        self.project = Project("Overlapping voices")
        self.project.tracks["S"] = [Event(PPQ, 72), Event(PPQ, 74)]
        self.project.tracks["A"] = [Event(2 * PPQ, 64)]
        self.project.tracks["T"] = [Event(PPQ, 55), Event(PPQ, tie=True)]
        self.project.tracks["B"] = [Event(PPQ, 48), Event(PPQ, rest=True)]

    def test_chord_includes_held_and_tied_pitches_at_the_attack_boundary(self):
        sound = compile_audition(self.project, None, "S", PPQ, "chord")
        self.assertEqual(sorted(n.pitch for n in sound.notes), [55, 64, 74])
        self.assertTrue(all(n.start == 0 and n.end == sound.duration for n in sound.notes))
        self.assertAlmostEqual(sound.seconds, .38)
        synth = _Synth(sound, 44100, 2, "int16")
        pcm = synth.render(synth.length)
        self.assertEqual(len(pcm), synth.length * 4)
        self.assertTrue(any(pcm))

    def test_note_preview_uses_the_selected_part_and_skips_silence(self):
        held = compile_audition(self.project, None, "T", PPQ + 1, "note")
        self.assertEqual([n.pitch for n in held.notes], [55])
        self.assertIsNone(compile_audition(self.project, None, "B", PPQ, "note"))
        self.project.tracks["S"][1].pitch = None
        self.assertIsNone(compile_audition(self.project, None, "S", PPQ, "note"))
        self.assertIsNone(compile_audition(self.project, None, "A", 2 * PPQ, "chord"))
        self.assertIsNone(compile_audition(self.project, None, "A", 0, "off"))

    def test_preview_uses_the_displayed_snapshot_and_leaves_the_source_alone(self):
        old = Variant("Saved", deepcopy(self.project.tracks), {}, "earlier revision")
        old.tracks["S"][0].pitch = 67
        before = deepcopy(self.project)
        sound = compile_audition(self.project, old, "S", 0, "note")
        self.assertEqual([n.pitch for n in sound.notes], [67])
        self.assertEqual(before, self.project)
