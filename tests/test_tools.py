"""Ratings for chord and note choices, stepwise moves, clefs and the single-note preview."""
import tempfile
import unittest
from pathlib import Path

from choral_builder.audit import audit
from choral_builder.model import PPQ, Event, load_project, save_project, step_in_key, validate_project
from choral_builder.performance import compile_note
from choral_builder.ratings import FAIR, GOOD, POOR, chord_at, rate_chords, rate_notes
from choral_builder.session import Refused, Session

from helpers import harmonized, score

TUNE = [72, 72, 71, 72, 74, 76, 74, 72]


class RatingTests(unittest.TestCase):
    def test_chords_are_rated_by_the_melody_and_the_progression(self):
        session = harmonized(TUNE)
        project = session.project
        second = {label: (rating, reason) for label, rating, reason in rate_chords(project, PPQ)}
        self.assertEqual(list(second), ["I", "ii", "iii", "IV", "V", "vi", "vii°"])   # Every triad is offered.
        self.assertEqual({label: rating for label, (rating, _) in second.items()},
                         {"I": GOOD, "IV": GOOD, "vi": GOOD, "ii": POOR, "iii": POOR, "V": POOR, "vii°": POOR})
        self.assertIn("Soprano C5 is not in V", second["V"][1])
        # B on beat 3 moves by step, so no chord is ruled out, but one that lacks it is not the first choice.
        third = {label: (rating, reason) for label, rating, reason in rate_chords(project, 2 * PPQ)}
        self.assertEqual((third["V"][0], third["I"][0], third["iii"][0], third["vii°"][0]), (GOOD, FAIR, FAIR, FAIR))
        self.assertIn("only passes by step", third["I"][1])
        self.assertIn("diminished", third["vii°"][1])
        # The last chord of the tune: anything but the tonic breaks the cadence guideline or the melody.
        last = {label: rating for label, rating, _ in rate_chords(project, 7 * PPQ)}
        self.assertEqual((last["I"], last["IV"], last["vi"], last["V"]), (GOOD, FAIR, FAIR, POOR))
        # A dominant before a subdominant is the checker's retrogression.
        after = {label: (rating, reason) for label, rating, reason in rate_chords(project, 3 * PPQ)}
        self.assertEqual(after["IV"][0], FAIR)
        self.assertIn("dominant normally resolves", after["IV"][1])
        melody_only = score(TUNE)                 # Ratings need no harmonization.
        self.assertEqual([r for _, r, _ in rate_chords(melody_only, PPQ)].count(GOOD), 3)

    def test_notes_of_the_chord_are_rated_by_what_the_checker_would_say(self):
        session = harmonized(TUNE)
        project = session.project
        self.assertEqual(chord_at(project, PPQ), "I")
        offered = rate_notes(project, "A", 1)
        self.assertEqual([pitch for pitch, _, _ in offered], [72, 67, 64, 60, 55])   # C, E, G within G3-D5.
        ratings = {pitch: (rating, reason) for pitch, rating, reason in offered}
        self.assertEqual(ratings[64][0], GOOD)                       # The note it has.
        self.assertEqual(ratings[67][0], POOR)
        self.assertIn("parallel fifths", ratings[67][1])
        self.assertEqual(ratings[60][0], FAIR)
        self.assertIn("no third", ratings[60][1])
        for pitch, (rating, _) in ratings.items():                   # The rating is the checker's verdict.
            session.set_pitch("A", 1, pitch)
            found = [f for f in audit(project, project.tracks(), project.setting.chords)
                     if "A" in f.voices and PPQ <= f.tick <= 2 * PPQ]
            worst = POOR if any(f.severity == "error" for f in found) else FAIR if found else GOOD
            self.assertEqual(rating, worst, pitch)
            session.undo()
        bass = {pitch: rating for pitch, rating, _ in rate_notes(project, "B", 2)}
        self.assertEqual((bass[43], bass[50]), (GOOD, FAIR))         # The fifth in the bass is an inversion.
        # Nothing is offered for the melody, for a rest, or where no chord is named.
        self.assertEqual(rate_notes(project, "S", 1), [])
        session.toggle_rest("T", 3)
        self.assertEqual(rate_notes(project, "T", 3), [])
        session.set_pitch("A", 4, 61)             # C sharp under the dominant: the label becomes N/A.
        self.assertEqual((project.setting.chords[4 * PPQ], chord_at(project, 4 * PPQ)), ("N/A", ""))
        self.assertEqual(rate_notes(project, "T", 4), [])
        self.assertEqual(rate_notes(score(TUNE), "A", 0), [])


class MoveAndClefTests(unittest.TestCase):
    def test_a_note_moves_by_steps_of_the_key_or_by_semitones(self):
        self.assertEqual([step_in_key(60, "C", "major", 1), step_in_key(64, "C", "major", 1),
                          step_in_key(61, "C", "major", -1), step_in_key(69, "A", "minor", -1),
                          step_in_key(65, "D", "major", 1)], [62, 65, 60, 67, 66])
        session = harmonized(TUNE)
        project = session.project
        before = project.setting.voices["A"][1].pitch
        self.assertEqual(session.nudge("A", 1, 1), step_in_key(before, "C", "major", 1))
        self.assertTrue(project.setting.voices["A"][1].locked)       # Moved by hand, so kept from now on.
        self.assertEqual(session.nudge("A", 1, -1, chromatic=True), step_in_key(before, "C", "major", 1) - 1)
        self.assertEqual(session.nudge("S", 0, 1), 74)
        self.assertFalse(project.tune[0].locked)
        session.clear_pitch("T", 0)
        with self.assertRaises(Refused):
            session.nudge("T", 0, 1)
        tied = Session(score([Event(PPQ, 60), Event(PPQ, 60, tie=True)]))
        self.assertEqual((tied.head_index("S", 1), tied.nudge("S", 1, 1)), (0, 62))   # A tied note moves whole.
        self.assertEqual([e.pitch for e in tied.project.tune], [62, 62])

    def test_clefs_change_the_picture_only_and_are_saved(self):
        session = harmonized(TUNE)
        project = session.project
        self.assertEqual([project.clef(v) for v in "SATB"], ["treble", "treble", "bass", "bass"])
        notes = [[e.pitch for e in project.tracks()[v]] for v in "SATB"]
        session.set_clef("T", "treble8")
        session.set_clef("A", "bass")
        self.assertEqual((project.clefs, project.clef("T")), ({"T": "treble8", "A": "bass"}, "treble8"))
        self.assertEqual([[e.pitch for e in project.tracks()[v]] for v in "SATB"], notes)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "clefs.choral.json"
            save_project(project, path)
            self.assertEqual(load_project(path).clefs, {"T": "treble8", "A": "bass"})
        session.set_clef("A", "treble")           # Back to the usual clef: nothing left to store.
        self.assertEqual(project.clefs, {"T": "treble8"})
        session.undo(), session.undo(), session.undo()
        self.assertEqual(project.clefs, {})
        with self.assertRaises(Refused):
            session.set_clef("T", "alto")
        project.clefs = {"T": "alto"}
        with self.assertRaises(ValueError):
            validate_project(project)

    def test_one_note_can_be_sounded(self):
        performance = compile_note(score([72]), "B", 48)
        self.assertEqual([(n.pitch, n.channel, n.start, n.end) for n in performance.notes], [(48, 3, 0, PPQ // 2)])


if __name__ == "__main__":
    unittest.main()
