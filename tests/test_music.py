"""Regression tests for timing, the score file and the strict SATB profile."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from choral_builder import harmony, model
from choral_builder.harmony import FOREIGN, generate, next_alternative, nth
from choral_builder.model import (
    FIRST_SETTING, PPQ, VOICES, Event, Setting, default_chords, file_version, load_project,
    phrase_starts, project_to_data, read_project, save_project, sections, validate_project,
)

from helpers import V1_EXAMPLE, beats, pitches, problem, score


class HarmonyTests(unittest.TestCase):
    def test_major_cadence_keeps_melody_and_strict_intervals(self):
        task = problem([72, 72, 71, 72], ["I", "IV", "V", "I"])
        result = generate(task)
        self.assertEqual(result.chords, task.chords)
        self.assertEqual(result.tracks["S"], task.tracks["S"])
        columns = [[result.tracks[v][i].pitch for v in VOICES] for i in range(4)]
        self.assertEqual([row[-1] % 12 for row in columns], [0, 5, 7, 0])
        for row in columns:
            self.assertEqual(row, sorted(row, reverse=True))
        for before, after in zip(columns, columns[1:]):
            for high in range(3):
                for low in range(high + 1, 4):
                    previous = (before[high] - before[low]) % 12
                    current = (after[high] - after[low]) % 12
                    same_direction = (before[high] - after[high]) * (before[low] - after[low]) > 0
                    self.assertFalse(same_direction and previous == current and current in (0, 7))
        self.assertEqual(generate(task).tracks, result.tracks)

    def test_alternates_distinguish_the_voicing_from_the_progression(self):
        task = problem([72, 72, 71, 72], ["", "", "", ""])
        first = generate(task)
        revoiced = generate(replace(task, chords=first.chords), progressions=False, alternative=1)
        reharmonized = generate(task, alternative=1)
        self.assertEqual(first.chords, revoiced.chords)
        self.assertNotEqual(first.tracks, revoiced.tracks)
        self.assertNotEqual(first.chords, reharmonized.chords)
        for result in (first, revoiced, reharmonized):
            self.assertEqual(result.tracks["S"], task.tracks["S"])
            self.assertTrue(set(result.chords.values()) <= {"I", "IV", "V"})

    def test_minor_dominant_uses_raised_leading_tone(self):
        result = generate(problem([76, 72], ["V", "i"], tonic="A", mode="minor"))
        dominant = {result.tracks[v][0].pitch % 12 for v in VOICES}
        self.assertIn(8, dominant)  # G-sharp, the third of E major.
        self.assertTrue(dominant <= {4, 8, 11})
        self.assertEqual(result.tracks["B"][0].pitch % 12, 4)

    def test_passing_melody_does_not_force_bass_reattack(self):
        tune = [Event(PPQ // 2, 72), Event(PPQ // 2, 74), Event(PPQ, 76)]
        task = problem(tune, {0: "I"}, voices={"B": [Event(2 * PPQ, 48)]})
        result = generate(task)
        self.assertEqual(result.tracks["B"], task.tracks["B"])
        self.assertEqual(result.chords, {0: "I"})
        self.assertEqual(result.tracks["S"], task.tracks["S"])

    def test_an_entered_note_that_contradicts_the_chord_is_refused_unless_it_is_locked(self):
        bass = [Event(PPQ, 48), Event(PPQ, 48, tie=True)]  # C held under a dominant.
        task = problem([72, 71], ["I", "V"], voices={"B": bass})
        with self.assertRaises(ValueError):
            generate(task)
        self.assertEqual([(e.pitch, e.tie) for e in task.tracks["B"]], [(48, False), (48, True)])
        for event in bass:
            event.locked = True
        result = generate(task)  # Set by hand: the search works around it.
        self.assertEqual(pitches(result.tracks, "B"), [48, 48])
        self.assertEqual(result.chords, {0: "I", PPQ: "V"})
        self.assertGreaterEqual(result.score, FOREIGN)
        self.assertTrue({result.tracks[v][1].pitch % 12 for v in "AT"} <= {7, 11, 2})

    def test_locked_notes_may_cross_and_move_in_parallel_where_nothing_else_is_possible(self):
        # Alto and tenor are given in both chords and move in parallel fifths; the alto dips under the tenor.
        voices = {"A": [Event(PPQ, 67, locked=True), Event(PPQ, 69, locked=True)],
                  "T": [Event(PPQ, 60, locked=True), Event(PPQ, 62, locked=True)]}
        result = generate(problem([76, 77], ["I", "IV"], voices=voices))
        self.assertEqual((pitches(result.tracks, "A"), pitches(result.tracks, "T")), ([67, 69], [60, 62]))
        self.assertEqual([p % 12 for p in pitches(result.tracks, "B")], [0, 5])
        # With G and C fixed and only the bass free, the chord cannot have its third: accepted, at a cost.
        crossed = {"A": [Event(PPQ, 55, locked=True)], "T": [Event(PPQ, 60, locked=True)]}
        result = generate(problem([72], ["I"], voices=crossed))
        self.assertEqual([result.tracks[v][0].pitch for v in "ATB"], [55, 60, 48])
        with self.assertRaises(ValueError):  # Entered but not locked, the same notes are held to the rule.
            generate(problem([72], ["I"], voices={"A": [55], "T": [60]}))
        # The same parallels between a given voice and a free one are still avoided.
        free = generate(problem([76, 77], ["I", "IV"], voices={"A": voices["A"]}))
        tenor = pitches(free.tracks, "T")
        self.assertFalse((67 - tenor[0]) % 12 == 7 and (69 - tenor[1]) % 12 == 7 and tenor[1] > tenor[0])

    def test_a_chord_written_out_by_hand_is_kept_as_it_stands(self):
        # V7 with every note given: the search cannot voice a seventh chord, so it leaves this one alone.
        voices = {"A": [None, Event(PPQ, 65, locked=True), None],
                  "T": [None, Event(PPQ, 62, locked=True), None],
                  "B": [None, Event(PPQ, 55, locked=True), None]}
        task = problem([72, 71, 72], ["I", "V7", "I"], voices=voices, written=[PPQ])
        result = generate(task)
        self.assertEqual(result.chords, {0: "I", PPQ: "V7", 2 * PPQ: "I"})
        self.assertEqual([result.tracks[v][1].pitch for v in VOICES], [71, 65, 62, 55])
        self.assertTrue(all(event.pitch is not None for v in VOICES for event in result.tracks[v]))
        with self.assertRaises(ValueError):  # Without the exemption the label has to be a triad.
            generate(replace(task, written=frozenset()))
        voices["A"][1] = Event(PPQ)          # With a note missing there is nothing complete to keep.
        with self.assertRaises(ValueError):
            generate(problem([72, 71, 72], ["I", "V7", "I"], voices=voices, written=[PPQ]))

    def test_a_given_chord_without_its_third_no_longer_stops_the_search(self):
        voices = {"A": [Event(PPQ, 67, locked=True)], "T": [Event(PPQ, 60, locked=True)],
                  "B": [Event(PPQ, 48, locked=True)]}
        result = generate(problem([72], ["I"], voices=voices))
        self.assertEqual([result.tracks[v][0].pitch for v in VOICES], [72, 67, 60, 48])

    def test_a_chosen_chord_stands_under_a_melody_note_that_is_foreign_to_it(self):
        result = generate(problem([72, 76, 67, 72], ["I", "IV", "V", "I"]))   # E, reached by leap, over F-A-C.
        self.assertEqual(result.chords[PPQ], "IV")
        self.assertEqual({result.tracks[v][1].pitch % 12 for v in "ATB"}, {5, 9, 0})
        self.assertGreaterEqual(result.score, FOREIGN)
        # Left to choose, the search still takes a chord that contains the melody note,
        with_choice = generate(problem([72, 76, 67, 72], ["I", "", "V", "I"]))
        self.assertEqual(with_choice.chords[PPQ], "I")
        self.assertLess(with_choice.score, FOREIGN)
        with self.assertRaises(ValueError):                               # and refuses a note no chord holds.
            generate(problem([72, 73, 67, 72]))
        # A melody in the bass may sit on the third of a chord chosen for it.
        low = generate(problem([48, 52, 48], ["I", "I", "I"], melody="B"))
        self.assertEqual(pitches(low.tracks, "B"), [48, 52, 48])
        with self.assertRaises(ValueError):
            generate(problem([48, 52, 48], melody="B"))

    def test_dotted_quarter_then_eighth_changes_chord_on_the_eighth(self):
        # Hymn to Joy, m. 3-4 in G major: G G A B | B. A A(half).
        rhythm = [(67, PPQ), (67, PPQ), (69, PPQ), (71, PPQ),
                  (71, PPQ * 3 // 2), (69, PPQ // 2), (69, 2 * PPQ)]
        task = problem([Event(duration, pitch) for pitch, duration in rhythm], tonic="G")
        eighth = 5 * PPQ + PPQ // 2
        grid = default_chords(task, task.tracks)
        self.assertNotIn(5 * PPQ, grid)  # Beat 2 lies inside the dotted quarter.
        self.assertIn(eighth, grid)
        self.assertNotIn(7 * PPQ, grid)  # No attack follows beat 4 of the half note.
        result = generate(task)
        self.assertEqual(result.chords[4 * PPQ], "I")
        self.assertEqual(result.chords[eighth], "V")
        self.assertEqual(result.tracks["S"], task.tracks["S"])

    def test_written_bass_still_governs_the_suggested_grid(self):
        project = score([72, 74, 76, 72], voices={"B": [Event(2 * PPQ, 48), Event(PPQ, rest=True), Event(PPQ, 48)]})
        self.assertEqual(sorted(default_chords(project, project.tracks())), [0, 2 * PPQ, 3 * PPQ])

    def test_each_alternate_is_new_until_the_ranking_comes_round(self):
        task = problem([72, 72, 71, 72], ["", "", "", ""])
        first = generate(task)
        fixed = replace(task, chords=first.chords)
        with patch.object(harmony, "ALTERNATIVE_LIMIT", 3):
            voicings = [first]
            for _ in range(4):
                voicings.append(next_alternative(fixed, voicings[-1].tracks, voicings[-1].chords,
                                                 progressions=False))
            plans = [first]
            for _ in range(4):
                plans.append(next_alternative(task, plans[-1].tracks, plans[-1].chords))
            self.assertEqual([nth(fixed, rank, progressions=False).name for rank in (0, 3, 4, -1)],
                             ["Voicing 1", "Voicing 4", "Voicing 1", "Voicing 4"])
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
        task = problem([72, 72, 71, 72], ["", "", "", ""])
        first = generate(task)
        fixed = replace(task, chords=first.chords)
        edited = generate(task)
        edited.tracks["A"][0].pitch += 1  # As an edit by hand would leave it.
        self.assertEqual(next_alternative(fixed, edited.tracks, edited.chords, progressions=False).tracks,
                         first.tracks)
        # The caller owns what it receives; renaming it must not reach the next answer.
        again = next_alternative(fixed, first.tracks, first.chords, progressions=False)
        again.name = "Mine"
        self.assertEqual(next_alternative(fixed, first.tracks, first.chords, progressions=False).name, "Voicing 2")
        settled = replace(task, tracks=first.tracks, chords=first.chords)
        only = generate(settled, progressions=False)
        with self.assertRaises(ValueError):
            next_alternative(settled, only.tracks, only.chords, progressions=False)


class ProjectTests(unittest.TestCase):
    def test_tracks_compose_the_melody_with_the_displayed_harmonization(self):
        project = score([72, 74], voices={"B": [48, 43]})
        project.settings["Other"] = Setting("Other", {"A": beats([64, 65])})
        self.assertIs(project.tracks()["S"], project.tune)
        self.assertEqual((pitches(project.tracks(), "B"), project.tracks()["A"]), ([48, 43], []))
        other = project.tracks(project.settings["Other"])
        self.assertEqual((pitches(other, "A"), other["B"]), ([64, 65], []))
        self.assertIs(other["S"], project.tune)        # One melody under every harmonization.
        self.assertEqual(project.melody_only(), {"S": project.tune, "A": [], "T": [], "B": []})
        self.assertEqual((project.others, project.length), (("A", "T", "B"), 2 * PPQ))
        tenor = score([60, 62], melody="T")
        self.assertEqual((tenor.others, tenor.tracks()["T"]), (("S", "A", "B"), tenor.tune))

    def test_the_file_keeps_one_melody_and_what_each_harmonization_adds(self):
        project = score([72, Event(PPQ, 71, spelling="Cb5")], voices={"A": [Event(PPQ, 64, locked=True), 62]},
                        chords={0: "I", PPQ: "V"}, pinned=[PPQ], refrain=PPQ, fermatas={PPQ: 2.0})
        project.settings["Plain"] = Setting("Plain")
        project.arrangement = {"intro": "none", "stanzas": [{"setting": "Plain", "refrains": 1}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "layers.choral.json"
            save_project(project, path)
            stored = json.loads(path.read_text(encoding="utf-8"))
            reopened, notes = read_project(path)
            self.assertEqual(file_version(path), 2)
        self.assertEqual(notes, [])
        self.assertEqual(project_to_data(reopened), project_to_data(project))
        data = stored["project"]
        self.assertEqual((stored["version"], data["melody"]["voice"], len(data["melody"]["events"])), (2, "S", 2))
        self.assertEqual(data["melody"]["events"][0], {"duration": PPQ, "pitch": 72})  # Defaults are left out.
        self.assertEqual([item["name"] for item in data["settings"]], [FIRST_SETTING, "Plain"])
        self.assertEqual(data["settings"][0]["voices"]["A"][0], {"duration": PPQ, "pitch": 64, "locked": True})
        self.assertEqual((data["settings"][0]["pinned"], data["settings"][1]["voices"]), ([PPQ], {}))
        self.assertNotIn("tracks", data)

    def test_validation_guards_the_layers(self):
        def broken(change):
            project = score([72, 74], voices={"A": [64, 65]}, chords={0: "I"}, pinned=[0])
            change(project)
            with self.assertRaises(ValueError):
                validate_project(project)

        validate_project(score([72, 74], voices={"A": [64, 65]}, chords={0: "I"}, pinned=[0]))
        broken(lambda p: p.setting.voices.update(S=beats([60, 60])))         # The melody is stored once.
        broken(lambda p: p.setting.voices["A"].pop())                        # A voice is as long as the melody.
        broken(lambda p: setattr(p.tune[0], "locked", True))                 # Only harmony notes lock.
        broken(lambda p: p.setting.voices["A"].__setitem__(0, Event(PPQ, locked=True)))
        broken(lambda p: setattr(p.setting, "pinned", [PPQ]))                # A pin needs a chord.
        broken(lambda p: setattr(p, "active", "Missing"))
        broken(lambda p: p.settings.clear())
        broken(lambda p: p.settings.update(Twin=p.setting))                  # Name and key must agree.

    def test_sections_and_implied_phrase_starts(self):
        project = score([60, 61, 62, 63], phrases=[0, 2 * PPQ], refrain=3 * PPQ)
        self.assertEqual(sections(project),
                         {"introduction": None, "stanza": (0, 288), "refrain": (288, 384)})
        project.intro_end = PPQ
        self.assertEqual(sections(project),
                         {"introduction": (0, 96), "stanza": (96, 288), "refrain": (288, 384)})
        self.assertEqual(phrase_starts(project), [0, 96, 192, 288])
        project.refrain = PPQ  # A refrain cannot begin before the stanza does.
        with self.assertRaises(ValueError):
            validate_project(project)

    def test_fermatas_must_lie_inside_the_score_and_the_allowed_range(self):
        project = score([60, 61, 62, 63], intro_end=PPQ, fermatas={PPQ: 1.5, 3 * PPQ: 2.0})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "marks.json"
            save_project(project, path)
            reopened = load_project(path)
        self.assertEqual((reopened.intro_end, reopened.fermatas), (PPQ, {PPQ: 1.5, 3 * PPQ: 2.0}))
        for tick, factor in ((PPQ, 5.0), (PPQ, 1.0), (40 * PPQ, 1.5)):
            project.fermatas = {tick: factor}
            with self.assertRaises(ValueError):
                validate_project(project)


class UpgradeTests(unittest.TestCase):
    """Files written before harmonizations became layers over one melody."""

    def v1(self, change=lambda data: None):
        stored = json.loads(V1_EXAMPLE.read_text(encoding="utf-8"))
        change(stored["project"])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "old.choral.json"
        path.write_text(json.dumps(stored), encoding="utf-8")
        return stored["project"], path

    def test_saved_versions_become_harmonizations_of_one_melody(self):
        old, path = self.v1()
        self.assertEqual(file_version(path), 1)
        project, notes = read_project(path)
        self.assertEqual(len(notes), 1)
        self.assertIn("earlier version", notes[0])
        self.assertEqual(list(project.settings), list(old["variants"]))
        self.assertEqual(project.active, "Classic")
        self.assertEqual([(e.duration, e.pitch) for e in project.tune],
                         [(e["duration"], e["pitch"]) for e in old["tracks"]["S"]])
        for name, variant in old["variants"].items():
            setting = project.settings[name]
            self.assertEqual(set(setting.voices), {"A", "T", "B"})
            for voice in "ATB":
                self.assertEqual([e.pitch for e in setting.voices[voice]],
                                 [e["pitch"] for e in variant["tracks"][voice]])
            self.assertEqual(setting.chords, {int(tick): label for tick, label in variant["chords"].items()})
            # A chord the old source score named stays pinned; the rest were the search's choice.
            self.assertEqual(setting.pinned, [int(t) for t, label in old["chords"].items() if label])
        self.assertEqual(project.arrangement["intro_setting"], old["arrangement"]["intro_variant"])
        self.assertEqual([row["setting"] for row in project.arrangement["stanzas"]], ["Classic", "Alternate"])
        self.assertNotIn("intro_variant", project.arrangement)
        validate_project(project)
        upgraded = path.with_name("new.choral.json")
        save_project(project, upgraded)
        self.assertEqual(file_version(upgraded), 2)
        again, notes = read_project(upgraded)
        self.assertEqual((notes, project_to_data(again)), ([], project_to_data(project)))
        self.assertLess(upgraded.stat().st_size, path.stat().st_size)

    def test_parts_entered_in_the_old_source_score_are_kept_and_locked(self):
        def change(data):
            data["tracks"]["B"] = [dict(event, pitch=None if i else 48, spelling="")
                                   for i, event in enumerate(data["tracks"]["S"])]
            data["variants"].pop("Alternate")
            data["variants"]["Classic"]["tracks"]["B"][0]["pitch"] = 48
        _, path = self.v1(change)
        project, _ = read_project(path)
        bass = project.settings["Classic"].voices["B"]
        self.assertEqual(([e.locked for e in bass][:2], bass[0].pitch), ([True, False], 48))
        self.assertEqual(list(project.settings), ["Classic"])  # The version already holds the entered note.

        def unrepresented(data):
            change(data)
            data["variants"]["Classic"]["tracks"]["B"][0]["pitch"] = 36
        _, path = self.v1(unrepresented)
        project, _ = read_project(path)
        self.assertEqual(list(project.settings), ["Classic", "Entered parts"])
        entered = project.settings["Entered parts"].voices
        self.assertEqual((entered["B"][0].pitch, entered["B"][0].locked), (48, True))
        self.assertTrue(all(e.pitch is None and not e.locked for e in entered["A"]))  # Rhythm only, as entered.
        self.assertEqual(project.arrangement["stanzas"][1]["setting"], None)  # Alternate is gone.

    def test_a_score_without_saved_versions_becomes_one_harmonization(self):
        def change(data):
            data["variants"] = {}
            data["arrangement"] = {}
            data["tracks"]["A"] = [dict(event, pitch=60, spelling="") for event in data["tracks"]["S"]]
        _, path = self.v1(change)
        project, _ = read_project(path)
        self.assertEqual(list(project.settings), [FIRST_SETTING])
        self.assertTrue(all(e.pitch == 60 and e.locked for e in project.setting.voices["A"] if not e.rest))
        self.assertEqual(project.arrangement, {})

    def test_a_version_made_for_another_form_of_the_melody_is_kept_and_reported(self):
        def change(data):
            data["tracks"]["S"] = data["tracks"]["S"][:-1]          # The tune lost its last note.
            data["phrases"] = [t for t in data["phrases"] if t < 1000]
        old, path = self.v1(change)
        project, notes = read_project(path)
        self.assertEqual(len(notes), 2)
        self.assertIn("Classic", notes[1])
        self.assertEqual(set(project.settings), {"Classic", "Alternate"})
        for setting in project.settings.values():
            for track in setting.voices.values():
                self.assertEqual(sum(e.duration for e in track), project.length)
        validate_project(project)

    def test_newer_and_damaged_files_are_refused(self):
        def version(number):
            stored = json.loads(V1_EXAMPLE.read_text(encoding="utf-8"))
            stored["version"] = number
            return stored
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.json"
            for content in (json.dumps(version(3)), json.dumps({"format": "choral-builder"}), "[]", "{"):
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_project(path)
            self.assertIsNone(file_version(Path(folder) / "missing.json"))

    def test_bundled_example_is_in_the_current_format(self):
        path = Path(model.__file__).with_name("data") / "morning_response.choral.json"
        self.assertEqual(file_version(path), 2)
        project, notes = read_project(path)
        self.assertEqual((notes, list(project.settings)), ([], ["Classic", "Alternate"]))
        old, _ = read_project(V1_EXAMPLE)
        # The v1 tenor was displayed in octave treble. V2 uses bass by default.
        self.assertEqual((old.clefs, project.clefs), ({"T": "treble8"}, {}))
        old.clefs.clear()
        self.assertEqual(project_to_data(project), project_to_data(old))


if __name__ == "__main__":
    unittest.main()
