"""Round-trip the exported MIDI and inspect the events an organ receives."""
import tempfile
import unittest
from pathlib import Path

import mido

from choral_builder.model import Event, PPQ, Project, Variant
from choral_builder.performance import (
    INTRODUCTIONS, PRESETS, compass_misses, compile_arrangement, compile_excerpt,
    introduction_ranges, write_midi,
)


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

    def test_fermata_slows_the_tempo_over_its_note_and_nowhere_else(self):
        project = Project(name="Hold")
        project.tempo = 60
        project.tracks["S"] = [Event(PPQ, 60), Event(PPQ, 62), Event(2 * PPQ, 64)]
        project.tracks["B"] = [Event(4 * PPQ, 48)]
        project.fermatas = {PPQ: 1.5, 2 * PPQ: 2.0}
        performance = compile_excerpt(project)
        self.assertEqual(performance.tempo_changes,
                         ((PPQ, 1_500_000), (2 * PPQ, 2_000_000), (4 * PPQ, 1_000_000)))
        self.assertAlmostEqual(performance.seconds, 1 + 1.5 + 4)
        self.assertAlmostEqual(performance.seconds_at(PPQ + PPQ // 2), 1.75)
        # The notes keep their written places; only the clock stretches.
        self.assertEqual([(n.start, n.end) for n in performance.notes if n.pitch != 48],
                         [(0, PPQ), (PPQ, 2 * PPQ), (2 * PPQ, 4 * PPQ)])
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "hold.mid"
            write_midi(performance, target)
            loaded = mido.MidiFile(target)
        self.assertAlmostEqual(loaded.length, 6.5)
        tempos, tick = [], 0
        for message in loaded.tracks[0]:
            tick += message.time
            if message.type == "set_tempo":
                tempos.append((tick, message.tempo))
        self.assertEqual(tempos, [(0, 1_000_000), (PPQ, 1_500_000), (2 * PPQ, 2_000_000)])

    def test_fermata_on_a_tied_note_holds_all_of_it_and_follows_an_excerpt(self):
        project = Project(name="Tied hold")
        project.tempo = 60
        project.tracks["S"] = [Event(PPQ, 60), Event(PPQ, 67), Event(PPQ, 67, tie=True)]
        project.fermatas = {PPQ: 2.0}
        self.assertEqual(compile_excerpt(project).tempo_changes, ((PPQ, 2_000_000), (3 * PPQ, 1_000_000)))
        clipped = compile_excerpt(project, start=2 * PPQ)
        self.assertEqual(clipped.tempo_changes, ((0, 2_000_000), (PPQ, 1_000_000)))
        self.assertAlmostEqual(clipped.seconds, 2.0)

    def form(self):
        project = Project(name="Form")
        project.tempo = 60
        project.tracks["S"] = [Event(PPQ, 60 + beat) for beat in range(12)]
        project.intro_end = 2 * PPQ
        project.phrases = [0, 2 * PPQ, 5 * PPQ, 8 * PPQ, 10 * PPQ]
        project.refrain = 8 * PPQ
        return project

    def test_introduction_choices(self):
        project = self.form()
        beats = {kind: [(a // PPQ, b // PPQ) for a, b in introduction_ranges(project, kind)]
                 for kind in INTRODUCTIONS}
        self.assertEqual(beats, {
            "none": [], "written": [(0, 2)], "stanza": [(2, 8)],
            "first_last": [(2, 5), (10, 12)], "last_phrase": [(10, 12)],
        })
        project.phrases = [0, 10 * PPQ]   # Two phrases from the stanza on: they meet, so play through.
        project.refrain = None
        self.assertEqual(introduction_ranges(project, "first_last"), [(2 * PPQ, 12 * PPQ)])
        project.intro_end = 0
        with self.assertRaises(ValueError):
            compile_arrangement(project, intro="written")
        with self.assertRaises(ValueError):
            compile_arrangement(project, intro="twice")

    def test_stanzas_can_skip_or_repeat_the_refrain(self):
        project = self.form()
        performance = compile_arrangement(project, intro="first_last", stanzas=[
            {"variant": None, "refrains": 0}, {"variant": None, "refrains": 2}])
        played = [note.pitch - 60 for note in sorted(performance.notes, key=lambda n: n.start)]
        stanza, refrain = list(range(2, 8)), list(range(8, 12))
        self.assertEqual(played, [2, 3, 4, 10, 11] + stanza + stanza + refrain + refrain)
        self.assertEqual([(tick // PPQ, label) for tick, label in performance.markers], [
            (0, "Introduction"), (5, "Stanza 1"), (11, "Stanza 2"),
            (17, "Stanza 2 - Refrain 1"), (21, "Stanza 2 - Refrain 2")])
        self.assertEqual(performance.duration, 25 * PPQ)
        # A bare name is the short form: the stanza and then the refrain once.
        short = compile_arrangement(project, stanzas=[None, None])
        self.assertEqual([label for _, label in short.markers],
                         ["Stanza 1", "Stanza 1 - Refrain", "Stanza 2", "Stanza 2 - Refrain"])
        self.assertEqual(short.duration, 20 * PPQ)
        with self.assertRaises(ValueError):
            compile_arrangement(project, stanzas=[{"variant": None, "refrains": 9}])
        project.refrain = None            # With no refrain the count is ignored.
        self.assertEqual(compile_arrangement(project, stanzas=[{"variant": None, "refrains": 2}]).duration,
                         10 * PPQ)

    def test_notes_outside_the_organ_compass_are_counted(self):
        project = Project(name="Compass")
        project.tracks["S"] = [Event(PPQ, 98)]
        project.tracks["B"] = [Event(PPQ, 70)]
        pedal_bass = compile_excerpt(project, channels=dict(zip("SATB", [2, 2, 2, 3])))
        self.assertEqual(compass_misses(pedal_bass), 2)   # Above the manual and above the pedalboard.
        manual_bass = compile_excerpt(project, channels=dict(zip("SATB", [2, 2, 2, 2])))
        self.assertEqual(compass_misses(manual_bass), 1)


if __name__ == "__main__":
    unittest.main()
