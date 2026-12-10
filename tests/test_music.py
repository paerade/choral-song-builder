"""Regression tests for timing, score persistence and the strict SATB profile."""
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from choral_builder import harmony, model
from choral_builder.harmony import generate, next_alternative
from choral_builder.model import (
    Event, Project, PPQ, VOICES, chord_reach, default_chords, delete_slot, extend_chords,
    insert_slot, load_project, phrase_starts, save_project, sections, validate_project,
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


class EditingTests(unittest.TestCase):
    def score(self):
        project = Project(name="Edit")
        project.tracks["S"] = [Event(PPQ, 60 + i) for i in range(4)]
        project.tracks["B"] = [Event(2 * PPQ, 48), Event(2 * PPQ, 43)]
        project.chords = {0: "I", 2 * PPQ: "V"}
        project.phrases = [0, 2 * PPQ]
        project.refrain = 3 * PPQ
        project.fermatas = {PPQ: 1.5, 3 * PPQ: 2.0}
        return project

    def shape(self, project, voice):
        return [(e.duration, e.pitch, e.rest) for e in project.tracks[voice]]

    def test_insert_makes_the_same_room_in_every_voice(self):
        project = self.score()
        insert_slot(project, "S", 1, PPQ // 2)  # Inside the bass's first half note.
        self.assertEqual(self.shape(project, "S"),
                         [(96, 60, False), (48, None, False), (96, 61, False), (96, 62, False), (96, 63, False)])
        self.assertEqual(self.shape(project, "B"), [(240, 48, False), (192, 43, False)])
        self.assertEqual(project.chords, {0: "I", 240: "V"})
        self.assertEqual((project.phrases, project.refrain), ([0, 240], 336))
        self.assertEqual(project.fermatas, {144: 1.5, 336: 2.0})  # Each stays with its note.
        validate_project(project)

        project = self.score()
        insert_slot(project, "S", 2, PPQ, rest=True)  # Where the bass starts its second note.
        self.assertEqual(self.shape(project, "S")[2], (96, None, True))
        self.assertEqual(self.shape(project, "B"), [(192, 48, False), (96, None, False), (192, 43, False)])
        self.assertEqual((project.chords, project.phrases, project.refrain),
                         ({0: "I", 288: "V"}, [0, 288], 384))
        validate_project(project)

    def test_insert_before_the_first_note_leaves_the_opening_marks_in_place(self):
        project = self.score()
        insert_slot(project, "S", 0, PPQ)
        self.assertEqual(self.shape(project, "B")[0], (96, None, False))
        self.assertEqual((project.chords, project.phrases), ({0: "I", 288: "V"}, [0, 288]))
        self.assertEqual(project.fermatas, {192: 1.5, 384: 2.0})
        validate_project(project)

    def test_delete_removes_the_time_from_every_voice(self):
        project = self.score()
        delete_slot(project, "S", 1)
        self.assertEqual(self.shape(project, "S"), [(96, 60, False), (96, 62, False), (96, 63, False)])
        self.assertEqual(self.shape(project, "B"), [(96, 48, False), (192, 43, False)])
        self.assertEqual((project.chords, project.phrases, project.refrain),
                         ({0: "I", 96: "V"}, [0, 96], 192))
        self.assertEqual(project.fermatas, {192: 2.0})  # The deleted note takes its fermata along.
        validate_project(project)
        for _ in range(3):
            delete_slot(project, "S", 0)
        self.assertEqual((project.tracks["S"], project.tracks["B"], project.length), ([], [], 0))
        self.assertEqual((project.chords, project.phrases, project.refrain, project.fermatas),
                         ({0: "I"}, [0], None, {}))
        validate_project(project)

    def test_delete_mends_a_tie_left_without_its_note(self):
        project = Project(name="Tie")
        project.tracks["S"] = [Event(PPQ, 60), Event(PPQ, 60, tie=True), Event(PPQ, 62)]
        delete_slot(project, "S", 0)
        self.assertEqual([(e.pitch, e.tie) for e in project.tracks["S"]], [(60, False), (62, False)])

    def test_insert_inside_a_tie_keeps_the_pitch_of_what_follows(self):
        project = Project(name="Tie")
        project.tracks["S"] = [Event(PPQ, 60), Event(PPQ, 60, tie=True)]
        project.tracks["B"] = [Event(PPQ, 48), Event(PPQ, 48, tie=True)]
        insert_slot(project, "S", 1, PPQ)
        for voice, pitch in (("S", 60), ("B", 48)):
            self.assertEqual([(e.pitch, e.tie) for e in project.tracks[voice]],
                             [(pitch, False), (None, False), (pitch, False)])
        validate_project(project)

    def test_sections_and_implied_phrase_starts(self):
        project = self.score()
        self.assertEqual(sections(project),
                         {"introduction": None, "stanza": (0, 288), "refrain": (288, 384)})
        project.intro_end = PPQ
        self.assertEqual(sections(project),
                         {"introduction": (0, 96), "stanza": (96, 288), "refrain": (288, 384)})
        self.assertEqual(phrase_starts(project), [0, 96, 192, 288])
        project.refrain = PPQ  # A refrain cannot begin before the stanza does.
        with self.assertRaises(ValueError):
            validate_project(project)

    def test_introduction_and_fermatas_survive_saving(self):
        project = self.score()
        project.intro_end = PPQ
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "marks.json"
            save_project(project, path)
            reopened = load_project(path)
        self.assertEqual((reopened.intro_end, reopened.fermatas), (PPQ, {PPQ: 1.5, 3 * PPQ: 2.0}))
        self.assertEqual(reopened.fingerprint(), project.fingerprint())
        for tick, factor in ((PPQ, 5.0), (PPQ, 1.0), (40 * PPQ, 1.5)):
            project.fermatas = {tick: factor}
            with self.assertRaises(ValueError):
                validate_project(project)

    def test_marks_do_not_start_a_new_revision(self):
        project = self.score()
        revision = project.fingerprint()
        project.intro_end, project.fermatas = PPQ, {0: 3.0}
        self.assertEqual(project.fingerprint(), revision)


if __name__ == "__main__":
    unittest.main()
