"""Regression tests for timing, score persistence and the strict SATB profile."""
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from choral_builder import harmony, model
from choral_builder.harmony import generate, next_alternative
from choral_builder.model import (
    Event, Project, PPQ, VOICES, chord_reach, default_chords, extend_chords,
    load_project, save_project,
)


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

    def test_dotted_quarter_then_eighth_changes_chord_on_the_eighth(self):
        # Hymn to Joy, m. 3-4 in G major: G G A B | B. A A(half).
        project = Project(name="Dotted", tonic="G")
        rhythm = [(67, PPQ), (67, PPQ), (69, PPQ), (71, PPQ),
                  (71, PPQ * 3 // 2), (69, PPQ // 2), (69, 2 * PPQ)]
        project.tracks["S"] = [Event(duration, pitch) for pitch, duration in rhythm]
        eighth = 5 * PPQ + PPQ // 2
        grid = default_chords(project)
        self.assertNotIn(5 * PPQ, grid)  # Beat 2 lies inside the dotted quarter.
        self.assertIn(eighth, grid)
        self.assertNotIn(7 * PPQ, grid)  # No attack follows beat 4 of the half note.
        result = generate(project)
        self.assertEqual(result.chords[4 * PPQ], "I")
        self.assertEqual(result.chords[eighth], "V")
        self.assertEqual(result.tracks["S"], project.tracks["S"])

    def test_written_bass_still_governs_the_suggested_grid(self):
        project = Project(name="Held bass")
        project.tracks["S"] = [Event(PPQ, pitch) for pitch in (72, 74, 76, 72)]
        project.tracks["B"] = [Event(2 * PPQ, 48), Event(PPQ, rest=True), Event(PPQ, 48)]
        self.assertEqual(sorted(default_chords(project)), [0, 2 * PPQ, 3 * PPQ])

    def test_each_alternate_is_new_until_the_ranking_comes_round(self):
        project = phrase([72, 72, 71, 72], ["", "", "", ""])
        first = generate(project)
        with patch.object(harmony, "ALTERNATIVE_LIMIT", 3):
            voicings = [first]
            for _ in range(4):
                voicings.append(next_alternative(project, voicings[-1], voicing=True))
            plans = [first]
            for _ in range(4):
                plans.append(next_alternative(project, plans[-1], voicing=False))
        self.assertEqual([v.name for v in voicings[1:]], ["Voicing 2", "Voicing 3", "Voicing 4", "Voicing 1"])
        self.assertEqual(voicings[4].tracks, first.tracks)
        for i, one in enumerate(voicings[:4]):
            self.assertEqual(one.chords, first.chords)
            for other in voicings[i + 1:4]:
                self.assertNotEqual(one.tracks, other.tracks)
        self.assertEqual(plans[4].chords, first.chords)
        for i, one in enumerate(plans[:4]):
            for other in plans[i + 1:4]:
                self.assertNotEqual(one.chords, other.chords)

    def test_alternate_of_an_unranked_or_only_setting(self):
        project = phrase([72, 72, 71, 72], ["", "", "", ""])
        first = generate(project)
        edited = deepcopy(first)
        edited.tracks["A"][0].pitch += 1  # As Edit selected pitch would leave it.
        self.assertEqual(next_alternative(project, edited, voicing=True).tracks, first.tracks)
        # The caller owns what it receives; renaming it must not reach the next answer.
        again = next_alternative(project, first, voicing=True)
        again.name = "Mine"
        self.assertEqual(next_alternative(project, first, voicing=True).name, "Voicing 2")
        locked = Project(name="Locked")
        locked.tracks = deepcopy(first.tracks)
        locked.chords = dict(first.chords)
        only = generate(locked)
        with self.assertRaises(ValueError):
            next_alternative(locked, only, voicing=True)


class GridAndRevisionTests(unittest.TestCase):
    def test_pinned_grid_follows_notes_entered_later(self):
        project = Project(name="Grid")
        project.tracks["S"] = [Event(PPQ, pitch) for pitch in (67, 67, 69, 71)]
        project.chords = default_chords(project)
        project.chords[0] = "I"  # The first pin makes the grid explicit.
        covered = chord_reach(project.tracks, project.melody)
        project.tracks["S"] += [Event(PPQ, pitch) for pitch in (72, 69, 65, 67)]
        self.assertTrue(extend_chords(project, covered))
        self.assertEqual(list(project.chords), [i * PPQ for i in range(8)])
        self.assertEqual(project.chords[0], "I")
        self.assertEqual(generate(project).chords[0], "I")
        # A point the user removes stays removed while the rhythm is unchanged.
        del project.chords[2 * PPQ]
        self.assertFalse(extend_chords(project, chord_reach(project.tracks, project.melody)))
        self.assertNotIn(2 * PPQ, project.chords)

    def test_unpinned_grid_stays_implicit(self):
        project = Project(name="Open")
        project.tracks["S"] = [Event(PPQ, 67), Event(PPQ, 69)]
        self.assertFalse(extend_chords(project, 0))
        self.assertEqual(project.chords, {})

    def test_refrain_and_spelling_keep_saved_versions_current(self):
        project = phrase([71, 72], ["V", "I"])
        revision = project.fingerprint()
        project.refrain = PPQ
        project.tracks["S"][0].spelling = "Cb5"
        self.assertEqual(project.fingerprint(), revision)
        project.phrases = [0, PPQ]  # Phrase ends shape the cadences.
        self.assertNotEqual(project.fingerprint(), revision)

    def test_versions_saved_under_the_earlier_revision_hash_stay_current(self):
        project = phrase([71, 72], ["V", "I"])
        project.tracks["S"][0].spelling = "B4"
        made_before_refrain = generate(project)
        made_before_refrain.name = "Before refrain"
        made_before_refrain.source, = project.legacy_fingerprints()
        project.refrain = PPQ
        made_after_refrain = deepcopy(made_before_refrain)
        made_after_refrain.name = "After refrain"
        made_after_refrain.source, = project.legacy_fingerprints() - {made_before_refrain.source}
        outdated = deepcopy(made_before_refrain)
        outdated.name, outdated.source = "Outdated", "0" * 64
        project.variants = {v.name: v for v in (made_before_refrain, made_after_refrain, outdated)}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "earlier.json"
            save_project(project, path)
            reopened = load_project(path)
        self.assertEqual(reopened.variants["Before refrain"].source, reopened.fingerprint())
        self.assertEqual(reopened.variants["After refrain"].source, reopened.fingerprint())
        self.assertEqual(reopened.variants["Outdated"].source, "0" * 64)
        example = load_project(Path(model.__file__).with_name("data") / "morning_response.choral.json")
        self.assertEqual({v.source for v in example.variants.values()}, {example.fingerprint()})


if __name__ == "__main__":
    unittest.main()
