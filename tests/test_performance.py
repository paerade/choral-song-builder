"""Round-trip the exported MIDI and inspect the events an organ receives."""
import tempfile
import unittest
from pathlib import Path

import mido

from choral_builder.model import Event, PPQ, Project, Variant
from choral_builder.performance import PRESETS, compile_arrangement, compile_excerpt, write_midi


class PerformanceTests(unittest.TestCase):
    def test_allen_routing_and_unisons(self):
        preset_maps = {tuple(value[v] for v in "SATB") for value in PRESETS.values()}
        self.assertIn((2, 2, 2, 3), preset_maps)
        self.assertIn((1, 2, 2, 3), preset_maps)
        project = Project(name="Unison")
        project.tracks["A"] = [Event(2 * PPQ, 60), Event(PPQ, 60)]
        project.tracks["T"] = [Event(PPQ, 60), Event(2 * PPQ, rest=True)]
        project.tracks["B"] = [Event(3 * PPQ, 36)]
        routing = dict(zip("SATB", [1, 2, 2, 3]))
        performance = compile_excerpt(project, channels=routing)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "unison.mid"
            write_midi(performance, target)
            midi = mido.MidiFile(target)
        self.assertEqual(midi.type, 1)
        self.assertFalse(any(message.type == "program_change" for track in midi.tracks for message in track))
        self.assertTrue(any(message.type == "set_tempo" for message in midi.tracks[0]))
        events = []
        for track in midi.tracks:
            tick = 0
            for message in track:
                tick += message.time
                if getattr(message, "channel", -1) == 1 and message.type in ("note_on", "note_off"):
                    self.assertEqual(message.note, 60)
                    on = message.type == "note_on" and message.velocity > 0
                    events.append((tick, on))
        unit = midi.ticks_per_beat
        self.assertEqual(events, [(0, True), (2 * unit, False), (2 * unit, True), (3 * unit, False)])

    def test_last_phrase_intro_and_distinct_stanza_settings(self):
        project = Project(name="Pickup", pickup=PPQ)
        project.tempo, project.beat_ticks = 60, PPQ
        project.tracks["S"] = [Event(PPQ, 67), Event(3 * PPQ, 72)]
        project.phrases = [0, PPQ + PPQ // 2]
        records = {}
        for name, pitch in [("First", 48), ("Last", 60)]:
            tracks = {v: list(events) for v, events in project.tracks.items()}
            tracks["B"] = [Event(4 * PPQ, pitch)]
            records[name] = Variant(name=name, tracks=tracks, chords={0: "I"}, source=project.fingerprint())
        project.variants = records
        performance = compile_arrangement(
            project, intro="last_phrase", intro_variant="Last", stanzas=["First", "Last"],
            channels=dict(zip("SATB", [1, 2, 2, 3])),
        )
        intro = 4 * PPQ - project.phrases[-1]
        self.assertEqual(performance.duration, intro + 8 * PPQ)
        bass = [(note.start, note.end, note.pitch) for note in performance.notes if note.channel == 3]
        self.assertEqual(bass, [
            (0, intro, 60),
            (intro, intro + 4 * PPQ, 48),
            (intro + 4 * PPQ, intro + 8 * PPQ, 60),
        ])
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "arrangement.mid"
            write_midi(performance, target)
            loaded = mido.MidiFile(target)
        self.assertAlmostEqual(loaded.length, performance.duration / PPQ)

    def test_ties_and_touching_attacks_have_distinct_midi_articulation(self):
        project = Project(name="Ties")
        project.tracks["S"] = [Event(PPQ, 72), Event(PPQ, 72, tie=True), Event(PPQ, 72)]
        performance = compile_excerpt(project, channels=dict(zip("SATB", [1, 2, 2, 3])))
        top = [(note.start, note.end) for note in performance.notes if note.pitch == 72]
        self.assertEqual(top, [(0, 2 * PPQ), (2 * PPQ, 3 * PPQ)])


if __name__ == "__main__":
    unittest.main()
