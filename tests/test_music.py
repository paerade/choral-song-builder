"""Regression tests for timing, score persistence and the strict SATB profile."""
import tempfile
import unittest
from pathlib import Path

from choral_builder.harmony import generate
from choral_builder.model import Event, Project, PPQ, VOICES, load_project, save_project


def phrase(pitches, names):
    project = Project(name="Cadence")
    project.tracks["S"] = [Event(PPQ, pitch) for pitch in pitches]
    project.chords = {i * PPQ: chord for i, chord in enumerate(names)}
    return project


class HarmonyTests(unittest.TestCase):
    def test_major_cadence_keeps_melody_and_strict_intervals(self):
        project = phrase([72, 72, 71, 72], ["I", "IV", "V", "I"])
        result = generate(project)
        self.assertEqual(result.chords, project.chords)
        self.assertEqual(result.tracks["S"], project.tracks["S"])
        pitches = [[result.tracks[v][i].pitch for v in VOICES] for i in range(4)]
        self.assertEqual([row[-1] % 12 for row in pitches], [0, 5, 7, 0])
        for row in pitches:
            self.assertEqual(row, sorted(row, reverse=True))
        for before, after in zip(pitches, pitches[1:]):
            for high in range(3):
                for low in range(high + 1, 4):
                    previous = (before[high] - before[low]) % 12
                    current = (after[high] - after[low]) % 12
                    same_direction = (before[high] - after[high]) * (before[low] - after[low]) > 0
                    self.assertFalse(same_direction and previous == current and current in (0, 7))
        self.assertEqual(generate(project).tracks, result.tracks)

    def test_alternates_distinguish_the_voicing_from_the_progression(self):
        project = phrase([72, 72, 71, 72], ["", "", "", ""])
        first = generate(project)
        revoiced = generate(project, fixed_chords=first.chords, alternative=1)
        reharmonized = generate(project, alternative=1)
        self.assertEqual(first.chords, revoiced.chords)
        self.assertNotEqual(first.tracks, revoiced.tracks)
        self.assertNotEqual(first.chords, reharmonized.chords)
        for variant in (first, revoiced, reharmonized):
            self.assertEqual(variant.tracks["S"], project.tracks["S"])
            self.assertTrue(set(variant.chords.values()) <= {"I", "IV", "V"})

    def test_minor_dominant_uses_raised_leading_tone(self):
        project = phrase([76, 72], ["V", "i"])
        project.tonic, project.mode = "A", "minor"
        result = generate(project)
        dominant = {result.tracks[v][0].pitch % 12 for v in VOICES}
        self.assertIn(8, dominant)  # G-sharp, the third of E major.
        self.assertTrue(dominant <= {4, 8, 11})
        self.assertEqual(result.tracks["B"][0].pitch % 12, 4)

    def test_passing_melody_does_not_force_bass_reattack(self):
        project = Project(name="Passing tone")
        project.tracks["S"] = [Event(PPQ // 2, 72), Event(PPQ // 2, 74), Event(PPQ, 76)]
        project.tracks["B"] = [Event(2 * PPQ, 48)]
        project.chords = {0: "I"}
        result = generate(project)
        self.assertEqual(result.tracks["B"], project.tracks["B"])
        self.assertEqual(result.chords, {0: "I"})
        self.assertEqual(result.tracks["S"], project.tracks["S"])

    def test_locked_bass_conflict_cannot_overwrite_input(self):
        project = phrase([72, 71], ["I", "V"])
        project.tracks["B"] = [Event(PPQ, 48), Event(PPQ, 48, tie=True)]
        with self.assertRaises(ValueError):
            generate(project)
        self.assertTrue(project.tracks["B"][1].tie)
        self.assertEqual(project.tracks["B"][1].pitch, 48)

    def test_saved_variant_survives_source_edit_and_reload(self):
        project = phrase([71, 72], ["V", "I"])
        version = generate(project)
        version.name = "First setting"
        project.variants[version.name] = version
        original = project.fingerprint()
        project.tracks["S"][0].pitch = 67
        self.assertNotEqual(project.fingerprint(), original)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cadence.json"
            save_project(project, path)
            reopened = load_project(path)
        self.assertEqual(reopened.variants[version.name], version)
        self.assertEqual(reopened.variants[version.name].source, original)
        self.assertEqual(reopened.fingerprint(), project.fingerprint())


if __name__ == "__main__":
    unittest.main()
