"""Check instantaneous local playback against the displayed harmonization."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from choral_builder.model import Event, PPQ, Setting
from choral_builder.performance import compile_audition, compile_excerpt
from choral_builder.playback import Auditioner, _Synth
from choral_builder.session import Session
from helpers import score, suggest


class AuditionTests(unittest.TestCase):
    def setUp(self):
        self.project = score([72, 74], tempo=60, fermatas={PPQ: 2.0}, voices={
            "A": [Event(2 * PPQ, 64)],
            "T": [55, Event(PPQ, tie=True)],
            "B": [48, "r"],
        })

    def test_chord_includes_held_and_tied_pitches_at_the_attack_boundary(self):
        p = self.project
        sound = compile_audition(p, p.setting, "S", PPQ, "chord")
        self.assertEqual(sorted(n.pitch for n in sound.notes), [55, 64, 74])
        self.assertTrue(all(n.start == 0 and n.end == sound.duration for n in sound.notes))
        self.assertAlmostEqual(sound.seconds, .38)
        self.assertAlmostEqual(compile_excerpt(p, p.setting).seconds, 3.0)
        synth = _Synth(sound, 44100, 2, "int16")
        pcm = synth.render(synth.length)
        self.assertEqual(len(pcm), synth.length * 4)
        self.assertTrue(any(pcm))

    def test_note_preview_uses_the_selected_part_and_skips_silence(self):
        p = self.project
        held = compile_audition(p, p.active, "T", PPQ + 1, "note")
        self.assertEqual([n.pitch for n in held.notes], [55])
        self.assertIsNone(compile_audition(p, p.active, "B", PPQ, "note"))
        p.tune[1].pitch = None
        self.assertIsNone(compile_audition(p, p.active, "S", PPQ, "note"))
        self.assertIsNone(compile_audition(p, p.active, "A", 2 * PPQ, "chord"))
        self.assertIsNone(compile_audition(p, p.active, "A", 0, "off"))

    def test_preview_uses_the_displayed_setting_without_filling_in_sparse_voices(self):
        p = self.project
        p.settings["Other"] = Setting("Other", {"A": [Event(2 * PPQ, 67)]})
        before = deepcopy(p)
        sound = compile_audition(p, "Other", "A", 0, "note")
        self.assertEqual([n.pitch for n in sound.notes], [67])
        melody = compile_audition(p, None, "S", 0, "chord")
        self.assertEqual([n.pitch for n in melody.notes], [72])
        self.assertEqual(before, p)

    def test_pending_suggestion_can_be_heard_before_accepting_it(self):
        p = score([72, 71, 72])
        session = Session(p)
        before = deepcopy(p)
        suggest(session, "generate")
        tracks = session.proposed_tracks()
        sound = compile_audition(p, tracks, "A", PPQ, "note")
        self.assertEqual([n.pitch for n in sound.notes], [tracks["A"][1].pitch])
        self.assertIsNone(compile_audition(p, p.active, "A", PPQ, "note"))
        self.assertEqual(before, p)

    def test_preview_failure_never_opens_the_full_playback_error_dialog(self):
        player = Auditioner()
        previews, errors = [], []
        player.preview_error.connect(previews.append)
        player.error.connect(errors.append)
        missing = SimpleNamespace(defaultAudioOutput=lambda: SimpleNamespace(isNull=lambda: True))
        audio = SimpleNamespace(QAudioFormat=None, QAudioSink=None, QMediaDevices=missing)
        with patch.dict("sys.modules", {"PySide6.QtMultimedia": audio}):
            p = self.project
            self.assertFalse(player.audition(p, p.setting, "S", 0, "chord"))
            player.play_performance(compile_excerpt(p, p.setting), quiet=True)
            self.assertEqual(len(previews), 1)
            self.assertFalse(errors)
            self.assertFalse(player.playing)
            self.assertFalse(player.previewing)
            player.play(p)
            self.assertEqual(len(errors), 1)
