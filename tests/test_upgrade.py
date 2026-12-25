"""Retain edits, score layout and MIDI arrangements from the shortcut build."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import mido

from choral_builder.model import PPQ, read_project, save_project
from choral_builder.performance import compile_arrangement, write_midi
from helpers import V1_EXAMPLE


class ShortcutUpgradeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.document = json.loads(V1_EXAMPLE.read_text(encoding="utf-8"))
        self.data = self.document["project"]

    def upgrade(self):
        old = self.folder / "old.choral.json"
        old.write_text(json.dumps(self.document), encoding="utf-8")
        project, notes = read_project(old)
        new = self.folder / "new.choral.json"
        save_project(project, new)
        reopened, new_notes = read_project(new)
        self.assertFalse(new_notes)
        self.assertEqual(project, reopened)
        return reopened, notes

    def test_named_wheel_edit_remains_distinct_locked_and_routed(self):
        # This is the form of a v0.2.0 "Save named version" after a wheel edit.
        versions = self.data["variants"]
        edited = versions["Revised"] = deepcopy(versions["Classic"])
        edited["name"] = "Revised"
        edited["tracks"]["A"][1].update(pitch=61, spelling="C#4")
        channels = {"S": 1, "A": 2, "T": 2, "B": 3}
        self.data["arrangement"].update(stanzas=["Classic", "Revised"], channels=channels)
        project, notes = self.upgrade()
        self.assertEqual(len(notes), 1)
        original = project.settings["Classic"].voices["A"][1]
        changed = project.settings["Revised"].voices["A"][1]
        self.assertEqual((original.pitch, original.locked), (60, False))
        self.assertEqual((changed.pitch, changed.spelling, changed.locked), (61, "C#4", True))
        self.assertEqual(project.clef("T"), "treble8")
        performance = compile_arrangement(project, **project.arrangement)
        self.assertEqual(performance.channels, channels)
        self.assertEqual(performance.duration, 40 * PPQ)
        path = self.folder / "revised.mid"
        write_midi(performance, path)
        midi = mido.MidiFile(path)
        changed_notes = []
        for track in midi.tracks:
            tick = 0
            for message in track:
                tick += message.time
                if message.type == "note_on" and message.velocity and message.note == 61:
                    changed_notes.append((tick, message.channel + 1))
        self.assertEqual(changed_notes, [(25 * midi.ticks_per_beat, 2)])

    def test_voice_entered_before_the_melody_survives_the_upgrade(self):
        self.data.update(variants={}, phrases=[0, PPQ], chords={str(PPQ): "I"})
        self.data["tracks"] = {"S": [], "A": [], "T": [], "B": [
            {"duration": PPQ, "pitch": 48}, {"duration": PPQ, "pitch": 43},
        ]}
        channels = {"S": 4, "A": 5, "T": 6, "B": 16}
        self.data["arrangement"] = {"intro": "none", "stanzas": [None], "channels": channels}
        project, notes = self.upgrade()
        self.assertIn("unpitched", notes[0])
        self.assertEqual((project.length, project.phrases, project.setting.pinned), (2 * PPQ, [0, PPQ], [PPQ]))
        self.assertTrue(all(e.pitch is None for e in project.tune))
        self.assertTrue(all(e.locked for e in project.setting.voices["B"]))
        performance = compile_arrangement(project, **project.arrangement)
        self.assertEqual([(n.pitch, n.channel) for n in performance.notes], [(48, 16), (43, 16)])

    def test_only_earlier_melodies_are_flagged_and_the_source_tune_is_shared(self):
        self.data["variants"]["Alternate"]["tracks"]["S"][0].update(pitch=69, spelling="A4")
        project, notes = self.upgrade()
        self.assertEqual(len(notes), 2)
        self.assertIn("current melody", notes[1])
        self.assertIn("Alternate", notes[1])
        self.assertNotIn("Classic", notes[1])
        for setting in project.settings.values():
            self.assertIs(project.tracks(setting)["S"], project.tune)
        self.assertEqual(project.tune[0].pitch, 67)

    def test_earlier_saved_copy_reports_clipping_to_the_shared_melody(self):
        for events in self.data["tracks"].values():
            events.pop()
        self.data["chords"].pop(str(15 * PPQ))
        project, notes = self.upgrade()
        self.assertEqual(project.length, 15 * PPQ)
        for name in ("Classic", "Alternate"):
            self.assertTrue(any("current melody" in note and name in note for note in notes))
            self.assertTrue(any("trimmed" in note and name in note for note in notes))

    def test_refrain_marker_preserves_both_legacy_intro_spans(self):
        self.data["refrain"] = 10 * PPQ  # Inside a sustained note after the last marked phrase.
        for before, after, beats in (("stanza", "stanza_refrain", 16),
                                     ("last_phrase", "last_score_phrase", 8)):
            with self.subTest(intro=before):
                self.data["arrangement"]["intro"] = before
                project, _ = self.upgrade()
                self.assertEqual(project.arrangement["intro"], after)
                self.assertEqual(project.refrain, 10 * PPQ)
                performance = compile_arrangement(project, **project.arrangement)
                self.assertEqual(performance.duration, (beats + 32) * PPQ)
                self.assertIn((beats * PPQ, "Stanza 1"), performance.markers)
                # V1 did not re-attack the soprano's held note at a refrain marker.
                for offset in (beats, beats + 16):
                    boundary = (offset + 10) * PPQ
                    self.assertTrue(any(n.channel == 1 and n.start < boundary < n.end
                                        for n in performance.notes))


if __name__ == "__main__":
    unittest.main()
