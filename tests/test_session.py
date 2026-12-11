"""Editing through the session: undo, the ripple of melody edits, labels and suggestions."""
import random
import unittest
from copy import deepcopy

from choral_builder.audit import audit
from choral_builder.labels import settle
from choral_builder.model import (
    FIRST_SETTING, PPQ, VOICES, Event, Setting, project_to_data, validate_project,
)
from choral_builder.session import Refused, Session, solve

from helpers import beats, harmonized, pitches, score, suggest

TUNE = [72, 72, 71, 72, 74, 76, 74, 72]


def voices_of(session):
    return {voice: pitches(session.project.tracks(), voice) for voice in VOICES}


class EditingTests(unittest.TestCase):
    def layered(self):
        """A melody over a held bass, with a second harmonization that has an alto."""
        project = score([60, 61, 62, 63], voices={"B": [Event(2 * PPQ, 48), Event(2 * PPQ, 43)]},
                        chords={0: "I", 2 * PPQ: "V"}, pinned=[0, 2 * PPQ], phrases=[0, 2 * PPQ],
                        refrain=3 * PPQ, fermatas={PPQ: 1.5, 3 * PPQ: 2.0})
        project.settings["Other"] = Setting("Other", {"A": beats([55, 56, 57, 58])}, {0: "I", PPQ: "IV"}, [PPQ])
        return Session(project)

    def shape(self, session, voice, setting=None):
        project = session.project
        tracks = project.tracks(project.settings[setting] if setting else None)
        return [(e.duration, e.pitch, e.rest) for e in tracks[voice]]

    def test_melody_entry_can_be_undone_and_redone_with_the_cursor(self):
        session = Session(score())
        session.selection = ("S", 0)
        self.assertEqual(session.append(PPQ), 0)
        session.selection = ("S", 0)
        session.set_pitch("S", 0, 72, "C5")
        session.selection = ("S", 1)
        self.assertEqual((session.project.tune, session.can_undo, session.can_redo),
                         ([Event(PPQ, 72, spelling="C5")], True, False))
        self.assertTrue(session.undo())
        self.assertEqual((session.project.tune, session.selection), ([Event(PPQ)], ("S", 0)))
        self.assertTrue(session.redo())
        self.assertEqual((session.project.tune[0].pitch, session.selection), (72, ("S", 1)))
        session.undo(), session.undo()
        self.assertEqual((session.project.tune, session.undo()), ([], False))
        session.append(PPQ // 2)          # A new edit forgets what was undone.
        self.assertFalse(session.can_redo)
        with self.assertRaises(Refused):  # A refused edit changes nothing and is not a step.
            session.set_pitch("S", 5, 60)
        self.assertEqual(len(session._past), 1)

    def test_insert_makes_the_same_room_in_every_voice_of_every_harmonization(self):
        session = self.layered()
        project = session.project
        session.insert("S", 1, PPQ // 2)  # Inside the bass's first half note.
        self.assertEqual(self.shape(session, "S"),
                         [(96, 60, False), (48, None, False), (96, 61, False), (96, 62, False), (96, 63, False)])
        self.assertEqual(self.shape(session, "B"), [(240, 48, False), (192, 43, False)])
        self.assertEqual(self.shape(session, "A", "Other"),
                         [(96, 55, False), (48, None, False), (96, 56, False), (96, 57, False), (96, 58, False)])
        self.assertEqual((project.setting.chords, project.setting.pinned), ({0: "I", 240: "V"}, [0, 240]))
        self.assertEqual((project.settings["Other"].chords, project.settings["Other"].pinned),
                         ({0: "I", 144: "IV"}, [144]))
        self.assertEqual((project.phrases, project.refrain), ([0, 240], 336))
        self.assertEqual(project.fermatas, {144: 1.5, 336: 2.0})  # Each stays with its note.

        session = self.layered()
        session.insert("S", 2, PPQ, rest=True)  # Where the bass starts its second note.
        self.assertEqual(self.shape(session, "S")[2], (96, None, True))
        self.assertEqual(self.shape(session, "B"), [(192, 48, False), (96, None, True), (192, 43, False)])
        self.assertEqual((session.project.setting.chords, session.project.phrases, session.project.refrain),
                         ({0: "I", 288: "V"}, [0, 288], 384))

    def test_insert_in_a_harmony_voice_moves_the_melody_too(self):
        session = self.layered()
        session.insert("B", 1, PPQ)       # In front of the bass's second note.
        self.assertEqual(self.shape(session, "B"), [(192, 48, False), (96, None, False), (192, 43, False)])
        self.assertEqual(self.shape(session, "S"),
                         [(96, 60, False), (96, 61, False), (96, None, False), (96, 62, False), (96, 63, False)])
        self.assertEqual(session.project.length, 5 * PPQ)

    def test_insert_before_the_first_note_leaves_the_opening_marks_in_place(self):
        session = self.layered()
        session.insert("S", 0, PPQ)
        project = session.project
        self.assertEqual(self.shape(session, "B")[0], (96, None, False))
        self.assertEqual((project.setting.chords, project.phrases), ({0: "I", 288: "V"}, [0, 288]))
        self.assertEqual(project.fermatas, {192: 1.5, 384: 2.0})

    def test_delete_removes_the_time_from_every_voice(self):
        session = self.layered()
        project = session.project
        session.delete("S", 1)
        self.assertEqual(self.shape(session, "S"), [(96, 60, False), (96, 62, False), (96, 63, False)])
        self.assertEqual(self.shape(session, "B"), [(96, 48, False), (192, 43, False)])
        self.assertEqual(self.shape(session, "A", "Other"), [(96, 55, False), (96, 57, False), (96, 58, False)])
        self.assertEqual((project.setting.chords, project.phrases, project.refrain),
                         ({0: "I", 96: "V"}, [0, 96], 192))
        self.assertEqual(project.settings["Other"].chords, {0: "I", 96: "IV"})
        self.assertEqual(project.fermatas, {192: 2.0})  # The deleted note takes its fermata along.
        for _ in range(3):
            session.delete("S", 0)
        self.assertEqual((project.tune, project.setting.voices["B"], project.length), ([], [], 0))
        self.assertEqual((project.setting.chords, project.setting.pinned, project.phrases, project.refrain,
                          project.fermatas), ({0: "I"}, [0], [0], None, {}))
        for _ in range(4):
            session.undo()
        self.assertEqual(project_to_data(project), project_to_data(self.layered().project))

    def test_ties_survive_inserting_and_deleting(self):
        session = Session(score([Event(PPQ, 60), Event(PPQ, 60, tie=True), Event(PPQ, 62)],
                                voices={"B": [Event(PPQ, 48), Event(PPQ, 48, tie=True), Event(PPQ, 50)]}))
        session.insert("S", 1, PPQ)   # Inside the tie: what follows starts afresh with its pitch.
        for voice, pitch in (("S", 60), ("B", 48)):
            self.assertEqual([(e.pitch, e.tie) for e in session.track(voice)][:3],
                             [(pitch, False), (None, False), (pitch, False)])
        session.undo()
        session.delete("S", 0)        # The note the tie continued is gone.
        self.assertEqual([(e.pitch, e.tie) for e in session.track("S")], [(60, False), (62, False)])
        self.assertEqual([(e.pitch, e.tie) for e in session.track("B")], [(48, False), (50, False)])

    def test_appending_to_the_melody_reaches_written_voices_and_written_grids(self):
        session = Session(score([67, 67, 69, 71], tonic="G"))
        project = session.project
        self.assertIsNone(session.set_chord(0, "I"))   # The first pin writes the grid out.
        self.assertEqual((list(project.setting.chords), project.setting.pinned), ([0, 96, 192, 288], [0]))
        project.settings["Blank"] = Setting("Blank")
        for pitch in (72, 69):
            session.set_pitch("S", session.append(PPQ), pitch)
        self.assertEqual(list(project.setting.chords), [i * PPQ for i in range(6)])
        self.assertEqual(project.setting.chords[0], "I")
        self.assertEqual(project.settings["Blank"].chords, {})        # An unwritten grid stays implicit.
        self.assertIsNone(session.remove_chord(PPQ))
        session.toggle_phrase(4 * PPQ)                                 # A removed point stays removed.
        self.assertNotIn(PPQ, project.setting.chords)
        suggest(session, "generate")
        session.accept()
        session.set_pitch("S", session.append(2 * PPQ), 67)
        self.assertEqual([(e.duration, e.pitch) for e in project.setting.voices["B"]][-1], (2 * PPQ, None))
        self.assertEqual(project.setting.chords[6 * PPQ], "")
        self.assertTrue(session.has_gaps())
        self.assertEqual(project.settings["Blank"].voices, {"A": [], "T": [], "B": []})

    def test_rhythm_edits_within_a_voice(self):
        session = Session(score([Event(2 * PPQ, 72), 74], voices={"A": [Event(2 * PPQ, 64, locked=True), 65]},
                                fermatas={2 * PPQ: 2.0}))
        session.split("A", 0, PPQ)
        self.assertEqual([(e.duration, e.pitch, e.locked) for e in session.track("A")],
                         [(96, 64, True), (96, 64, True), (96, 65, False)])
        session.tie("A", 1)
        self.assertTrue(session.track("A")[1].tie)
        session.tie("A", 1)
        self.assertFalse(session.merge_conflict("A", 0))
        self.assertTrue(session.merge_conflict("A", 1))
        session.merge("A", 1, "second")
        self.assertEqual([(e.duration, e.pitch) for e in session.track("A")], [(96, 64), (192, 65)])
        session.toggle_rest("A", 0)
        self.assertEqual(session.track("A")[0], Event(PPQ, rest=True))
        session.merge("S", 0)             # The melody note with the fermata is absorbed.
        self.assertEqual((session.project.length, session.project.fermatas), (3 * PPQ, {}))
        self.assertEqual(sum(e.duration for e in session.track("A")), 3 * PPQ)
        for refused in (lambda: session.split("S", 0, 0), lambda: session.tie("A", 0),
                        lambda: session.merge("S", 0), lambda: session.split("T", 0, 48)):
            with self.assertRaises(Refused):
                refused()
        validate_project(session.project)

    def test_copying_a_rhythm_keeps_pitches_at_matching_attacks(self):
        session = Session(score([Event(2 * PPQ, 72), 74, 76],
                                voices={"A": [64, Event(PPQ, 65, locked=True), 67, 69]}))
        session.copy_rhythm("S", ["A", "T", "S"])
        self.assertEqual([(e.duration, e.pitch, e.locked) for e in session.track("A")],
                         [(192, 64, False), (96, 67, False), (96, 69, False)])
        self.assertEqual([(e.duration, e.pitch) for e in session.track("T")], [(192, None), (96, None), (96, None)])
        self.assertEqual(session.track("B"), [])
        with self.assertRaises(Refused):
            session.copy_rhythm("B", ["A"])

    def test_marks(self):
        session = Session(score([60, 61, 62, 63]))
        project = session.project
        session.toggle_phrase(2 * PPQ)
        session.toggle_stanza_start(PPQ)
        session.toggle_refrain(3 * PPQ)
        session.toggle_fermata(PPQ, 1.52)
        self.assertEqual((project.phrases, project.intro_end, project.refrain, project.fermatas),
                         ([0, 2 * PPQ], PPQ, 3 * PPQ, {PPQ: 1.5}))
        session.toggle_fermata(PPQ, 2.0)   # Another length replaces the hold; the same one removes it.
        session.toggle_fermata(PPQ, 2.0)
        session.toggle_phrase(2 * PPQ)
        self.assertEqual((project.phrases, project.fermatas), ([0], {}))
        for refused in (lambda: session.toggle_phrase(0), lambda: session.toggle_refrain(PPQ),
                        lambda: session.toggle_stanza_start(3 * PPQ), lambda: session.toggle_stanza_start(0),
                        lambda: session.toggle_fermata(PPQ + 1, 1.5), lambda: session.toggle_fermata(PPQ, 9),
                        lambda: session.toggle_phrase(99 * PPQ)):
            with self.assertRaises(Refused):
                refused()
        with self.assertRaises(Refused):
            Session(score()).toggle_phrase(0)


class HarmonizationTests(unittest.TestCase):
    def test_melody_edits_reach_every_harmonization(self):
        session = harmonized(TUNE)
        project = session.project
        session.add_setting("Second")
        self.assertEqual((project.active, list(project.settings)), ("Second", [FIRST_SETTING, "Second"]))
        self.assertEqual(project.settings["Second"].voices, project.settings[FIRST_SETTING].voices)
        self.assertIsNot(project.settings["Second"].voices["A"], project.settings[FIRST_SETTING].voices["A"])
        session.set_pitch("A", 0, 60)                      # Only the displayed one takes a harmony edit.
        self.assertNotEqual(project.settings["Second"].voices, project.settings[FIRST_SETTING].voices)
        session.set_pitch("S", 3, 67, "G4")                # The melody is the same object in both.
        for setting in project.settings.values():
            self.assertEqual(project.tracks(setting)["S"][3].pitch, 67)
        session.add_setting("Bare", copy=False)
        self.assertEqual((project.setting.chords, project.tracks()["A"], session.harmonized()), ({}, [], 2))
        for refused in (lambda: session.add_setting("Second"), lambda: session.add_setting("  "),
                        lambda: session.rename_setting(FIRST_SETTING), lambda: session.select("Nowhere")):
            with self.assertRaises(Refused):
                refused()

    def test_renaming_follows_into_the_arrangement_and_deleting_keeps_one(self):
        session = harmonized(TUNE)
        project = session.project
        session.add_setting("Festive")
        project.arrangement = {"intro_setting": "Festive", "stanzas": [
            {"setting": FIRST_SETTING, "refrains": 1, "refrain_setting": "Festive"}, {"setting": "Festive"}]}
        session.rename_setting("Last verse")
        self.assertEqual((list(project.settings), project.active, project.setting.name),
                         ([FIRST_SETTING, "Last verse"], "Last verse", "Last verse"))
        self.assertEqual(project.arrangement, {"intro_setting": "Last verse", "stanzas": [
            {"setting": FIRST_SETTING, "refrains": 1, "refrain_setting": "Last verse"}, {"setting": "Last verse"}]})
        session.undo()
        self.assertEqual((list(project.settings), project.arrangement["intro_setting"]),
                         ([FIRST_SETTING, "Festive"], "Festive"))
        session.delete_setting()
        self.assertEqual((list(project.settings), project.active), ([FIRST_SETTING], FIRST_SETTING))
        with self.assertRaises(Refused):
            session.delete_setting()
        session.undo()
        session.select(FIRST_SETTING)
        self.assertEqual((project.active, len(project.settings)), (FIRST_SETTING, 2))

    def test_moving_the_melody_clears_what_was_written_around_it(self):
        session = harmonized(TUNE[:4])
        self.assertIsNone(session.set_chord(0, "I"))
        project = session.project
        session.move_melody("T")
        self.assertEqual((project.melody, pitches(project.tracks(), "T"), project.others),
                         ("T", TUNE[:4], ("S", "A", "B")))
        self.assertEqual(project.setting.voices, {"S": [], "A": [], "B": []})
        self.assertEqual((project.setting.chords, project.setting.pinned),
                         ({0: "I", 96: "", 192: "", 288: ""}, [0]))
        session.undo()
        self.assertEqual((project.melody, session.harmonized()), ("S", 1))


class PitchAndLabelTests(unittest.TestCase):
    def test_a_note_set_by_hand_is_locked_and_survives_the_harmonizer(self):
        session = harmonized(TUNE)
        project = session.project
        before = voices_of(session)
        session.set_pitch("T", 4, 62, "D4")     # D under the dominant at beat 5.
        self.assertEqual((session.track("T")[4].pitch, session.track("T")[4].locked), (62, True))
        with self.assertRaises(Refused):
            session.toggle_lock("S", 0)
        self.assertFalse(project.tune[0].locked)
        for kind in ("generate", "progression", "voicing"):
            proposal = suggest(session, kind)
            self.assertEqual((proposal.voices["T"][4].pitch, proposal.voices["T"][4].locked), (62, True), kind)
            session.reject()
        self.assertFalse(session.toggle_lock("T", 4))  # Released, the harmonizer may move it again.
        self.assertTrue(session.toggle_lock("A", 0))
        session.clear_pitch("A", 0)
        self.assertEqual((session.track("A")[0].pitch, session.track("A")[0].locked), (None, False))
        with self.assertRaises(Refused):
            session.toggle_lock("A", 0)
        self.assertEqual(before["B"], voices_of(session)["B"])

    def test_labels_follow_the_notes_except_where_the_user_chose(self):
        session = harmonized(TUNE)
        project = session.project
        chords = dict(project.setting.chords)
        self.assertEqual((chords[PPQ], chords[2 * PPQ]), ("I", "V"))
        session.set_pitch("B", 1, 52)                 # The third in the bass: a first inversion.
        self.assertEqual(project.setting.chords[PPQ], "I6")
        session.set_pitch("A", 2, 66)                 # F sharp belongs to no chord of C major.
        self.assertEqual(project.setting.chords[2 * PPQ], "N/A")
        session.set_pitch("A", 2, 65)                 # F natural completes a dominant seventh.
        self.assertEqual(project.setting.chords[2 * PPQ], "V7")
        self.assertEqual(project.setting.pinned, [])
        session.undo(), session.undo(), session.undo()
        self.assertEqual(project.setting.chords, chords)
        # A chord the user chose is not renamed; the checker reports the note instead.
        task = session.set_chord(2 * PPQ, "V")
        self.assertIsNone(task)
        session.set_pitch("A", 2, 66)
        self.assertEqual((project.setting.chords[2 * PPQ], project.setting.pinned), ("V", [2 * PPQ]))
        found = {f.rule for f in audit(project, project.tracks(), project.setting.chords) if f.tick == 2 * PPQ}
        self.assertIn("non-chord", found)

    def test_a_passing_note_or_a_held_note_does_not_rename_a_chord(self):
        tune = [Event(PPQ, 76), Event(PPQ // 2, 74), Event(PPQ // 2, 72)]
        voices = {"A": [Event(PPQ, 67), Event(PPQ, 67)], "T": [Event(PPQ, 60), Event(PPQ, 64)],
                  "B": [Event(PPQ, 48), Event(PPQ, 48)]}
        project = score(tune, voices=voices, chords={0: "I", PPQ: "I"})
        # D on beat 2 passes between E and C over C-E-G.
        self.assertEqual(settle(project, project.tracks(), project.setting.chords), {0: "I", PPQ: "I"})
        project.tune[2].pitch = 67                    # Now D is left by leap: no longer a passing note.
        self.assertEqual(settle(project, project.tracks(), project.setting.chords)[PPQ], "N/A")
        project.tune[2].pitch = 72
        # A suspension: the alto holds C over the change to the dominant.
        held = score([72, 74], voices={"A": [Event(2 * PPQ, 60)], "T": [55, 59], "B": [48, 43]},
                     chords={0: "I", PPQ: "V"})
        self.assertEqual(settle(held, held.tracks(), held.setting.chords), {0: "I", PPQ: "V"})
        # Fewer than three voices, or a note still without its pitch, are not judged.
        thin = score([72, 65], voices={"B": [48, 50]}, chords={0: "I", PPQ: "I"})
        self.assertEqual(settle(thin, thin.tracks(), thin.setting.chords), {0: "I", PPQ: "I"})
        gap = score([72, 77], voices={"A": [64, 69], "T": [55, None], "B": [48, 53]}, chords={0: "", PPQ: "I"})
        self.assertEqual(settle(gap, gap.tracks(), gap.setting.chords), {0: "I", PPQ: "I"})
        gap.setting.voices["T"][1].pitch = 60         # Complete, the notes on beat 2 spell IV.
        self.assertEqual(settle(gap, gap.tracks(), gap.setting.chords, pinned=[]), {0: "I", PPQ: "IV"})
        self.assertEqual(settle(gap, gap.tracks(), gap.setting.chords, pinned=[PPQ]), {0: "I", PPQ: "I"})

    def test_generated_harmonizations_keep_their_labels_when_settled(self):
        random.seed(5)
        scale = [60, 62, 64, 65, 67, 69, 71, 72, 74, 76, 77, 79]
        checked = 0
        for _ in range(60):
            at, tune = 5, []
            for _ in range(8):
                at = max(0, min(len(scale) - 1, at + random.choice((-2, -1, -1, 0, 1, 1, 2))))
                tune.append(Event(random.choice((PPQ, PPQ, PPQ // 2, 2 * PPQ)), scale[at]))
            session = Session(score(tune))
            try:
                task = session.task("generate")
                result = solve(task)
            except ValueError:
                continue
            proposal = session.offer(task, result)
            self.assertEqual(proposal.chords, result.chords)   # Nothing the search wrote needed renaming.
            checked += 1
        self.assertGreater(checked, 20)

    def test_an_edit_between_change_points_gets_its_own_label_when_it_leaves_the_chord(self):
        tune = [Event(2 * PPQ, 72), Event(2 * PPQ, 72)]
        voices = {"A": beats([64, 64, 64, 64]), "T": beats([55, 55, 55, 55]), "B": beats([48, 48, 48, 48])}
        session = Session(score(tune, voices=voices, chords={0: "I", 2 * PPQ: "I"}))
        project = session.project
        session.set_pitch("T", 1, 60)                 # Still C-E-G: no new point.
        self.assertEqual(list(project.setting.chords), [0, 2 * PPQ])
        session.set_pitch("A", 1, 65)                 # C-F-C over C on beat 2: the subdominant.
        session.set_pitch("B", 1, 53)
        self.assertEqual(project.setting.chords, {0: "I", PPQ: "IV", 2 * PPQ: "I"})
        self.assertEqual(project.setting.pinned, [])
        session.set_pitch("A", 1, 66)                 # F sharp between two Es is a neighbour note.
        self.assertEqual(project.setting.chords[PPQ], "IV")
        session.set_pitch("A", 1, 61)                 # C sharp, reached and left by leap, is not.
        self.assertEqual(project.setting.chords[PPQ], "N/A")


class SuggestionTests(unittest.TestCase):
    def test_nothing_changes_until_a_suggestion_is_accepted(self):
        session = Session(score(TUNE))
        project = session.project
        stored = project_to_data(project)
        proposal = suggest(session, "generate")
        self.assertEqual(project_to_data(project), stored)
        self.assertEqual((proposal.kind, proposal.title, proposal.rank), ("generate", "Harmonization 1", 0))
        self.assertEqual((proposal.notes_changed, proposal.chords_changed), (24, 8))
        self.assertEqual(session.proposed_tracks()["S"], project.tune)
        self.assertTrue(all(e.pitch is not None for v in "ATB" for e in session.proposed_tracks()[v]))
        self.assertFalse(session.can_undo)
        for refused in (lambda: session.append(PPQ), lambda: session.set_pitch("S", 0, 60),
                        lambda: session.task("voicing"), lambda: session.select(FIRST_SETTING),
                        lambda: session.set_chord(0, "I"), session.undo):
            with self.assertRaises(Refused):
                refused()
        session.reject()
        self.assertEqual((project_to_data(project), session.proposal, len(session._past)), (stored, None, 0))
        suggest(session, "generate")
        accepted = session.accept()
        self.assertEqual(project.setting.voices, accepted.voices)
        self.assertEqual((project.setting.chords, len(session._past)), (accepted.chords, 1))
        self.assertEqual(audit(project, project.tracks(), project.setting.chords), [])
        session.undo()                     # One step takes the whole suggestion back.
        self.assertEqual(project_to_data(project), stored)
        with self.assertRaises(Refused):
            session.accept()

    def test_next_and_previous_walk_the_ranking(self):
        session = harmonized(TUNE)
        standing = voices_of(session)
        first = suggest(session, "voicing")
        self.assertEqual((first.title, first.rank, first.chords_changed), ("Voicing 2", 1, 0))
        self.assertGreater(first.notes_changed, 0)
        seen = [deepcopy(first.voices)]
        task = session.step(1)
        self.assertTrue(task.stepped)
        proposal = session.offer(task, solve(task))
        self.assertEqual((proposal.title, proposal.rank), ("Voicing 3", 2))
        self.assertNotIn(proposal.voices, seen)
        for _ in range(2):
            task = session.step(-1)
            proposal = session.offer(task, solve(task))
        self.assertEqual((proposal.rank, proposal.changes), (0, 0))   # Back at what the score holds.
        self.assertEqual(voices_of(session), standing)
        plan = suggest_after_reject(session, "progression")
        self.assertEqual((plan.title, plan.rank), ("Harmonization 2", 1))
        self.assertGreater(plan.chords_changed, 0)
        session.accept()
        self.assertNotEqual(voices_of(session), standing)

    def test_a_suggestion_made_for_an_earlier_state_is_refused(self):
        session = harmonized(TUNE)
        task = session.task("voicing")
        result = solve(task)
        session.set_pitch("S", 0, 76)
        with self.assertRaises(Refused):
            session.offer(task, result)
        self.assertIsNone(session.proposal)

    def test_pins_are_kept_by_every_request(self):
        session = Session(score(TUNE))
        self.assertIsNone(session.set_chord(PPQ, "vi"))      # Melody only: nothing to refit.
        self.assertIsNone(session.set_chord(5 * PPQ, "vi"))
        for kind in ("generate", "progression"):
            proposal = suggest(session, kind)
            self.assertEqual((proposal.chords[PPQ], proposal.chords[5 * PPQ], proposal.pinned),
                             ("vi", "vi", [PPQ, 5 * PPQ]), kind)
            free = {label for tick, label in proposal.chords.items() if tick not in proposal.pinned}
            self.assertTrue(free <= {"I", "IV", "V"})
            session.accept()
        with self.assertRaises(Refused):
            session.set_chord(0, "bII")

    def test_filling_gaps_keeps_every_note_that_has_a_pitch(self):
        session = harmonized(TUNE)
        project = session.project
        with self.assertRaises(Refused):
            session.task("gaps")
        session.clear_pitch("A", 3)
        session.clear_pitch("B", 6)
        session.set_pitch("S", session.append(2 * PPQ), 72)
        before = deepcopy(project.setting.voices)
        proposal = suggest(session, "gaps")
        self.assertEqual((proposal.title, proposal.notes_changed), ("Harmonize gaps", 5))
        for voice in "ATB":
            for old, new in zip(before[voice], proposal.voices[voice]):
                self.assertIsNotNone(new.pitch)
                if old.pitch is not None:
                    self.assertEqual((new.pitch, new.locked), (old.pitch, old.locked))
        session.accept()
        self.assertFalse(session.has_gaps())
        self.assertTrue(all(project.setting.chords.values()))
        self.assertEqual([f for f in audit(project, project.tracks(), project.setting.chords)
                          if f.severity == "error"], [])
        # A voice nobody has written yet counts as a gap as well.
        fresh = Session(score(TUNE[:4], voices={"B": [48, 48, 43, 48]}))
        proposal = suggest(fresh, "gaps")
        self.assertEqual(pitches(proposal.voices, "B"), [48, 48, 43, 48])
        self.assertEqual(proposal.notes_changed, 8)

    def test_choosing_a_chord_offers_notes_that_fit_it(self):
        session = harmonized(TUNE)
        project = session.project
        before = deepcopy(project.setting.voices)
        task = session.set_chord(PPQ, "vi")            # C in the melody: A minor fits.
        self.assertEqual((task.kind, task.title), ("chord", "vi at m. 1 · beat 2"))
        self.assertEqual(project.setting.chords[PPQ], "I")   # Nothing stored yet.
        proposal = session.offer(task, solve(task))
        self.assertEqual((proposal.chords[PPQ], proposal.pinned, proposal.chords_changed), ("vi", [PPQ], 1))
        changed = [(voice, i) for voice in "ATB" for i, (old, new)
                   in enumerate(zip(before[voice], proposal.voices[voice])) if old.pitch != new.pitch]
        self.assertTrue(changed)
        self.assertTrue(all(index == 1 for _, index in changed))    # Only the notes under the new chord.
        self.assertEqual(proposal.voices["B"][1].pitch % 12, 9)
        session.accept()
        self.assertEqual((project.setting.chords[PPQ], project.setting.pinned), ("vi", [PPQ]))
        self.assertEqual([f.rule for f in audit(project, project.tracks(), project.setting.chords)
                          if f.severity == "error"], [])
        # Releasing the pin leaves notes and label alone.
        self.assertIsNone(session.set_chord(PPQ, ""))
        self.assertEqual((project.setting.chords[PPQ], project.setting.pinned), ("vi", []))
        # Removing the change point refits the notes to the chord before it.
        task = session.remove_chord(PPQ)
        self.assertEqual(task.title, "No chord change at m. 1 · beat 2")
        proposal = session.offer(task, solve(task))
        self.assertNotIn(PPQ, proposal.chords)
        session.accept()
        self.assertEqual({project.tracks()[v][1].pitch % 12 for v in VOICES} - {0, 4, 7}, set())
        with self.assertRaises(Refused):
            session.remove_chord(0)
        with self.assertRaises(Refused):
            session.remove_chord(PPQ)

    def test_a_chord_the_melody_contradicts_is_voiced_under_it_and_reported(self):
        session = harmonized([72, 76, 67, 72])
        project = session.project
        task = session.set_chord(PPQ, "IV")            # E, reached and left by leap, is not in F-A-C.
        proposal = session.offer(task, solve(task))
        self.assertEqual((proposal.chords[PPQ], proposal.pinned), ("IV", [PPQ]))
        under = {proposal.voices[v][1].pitch % 12 for v in "ATB"}
        self.assertTrue({5, 9} <= under <= {5, 9, 0}, under)     # Root and third at least; nothing foreign.
        self.assertEqual(proposal.voices["B"][1].pitch % 12, 5)
        session.accept()
        found = [(f.rule, f.voices) for f in audit(project, project.tracks(), project.setting.chords)
                 if f.tick == PPQ and f.rule == "non-chord"]
        self.assertEqual(found, [("non-chord", ("S",))])
        for kind in ("generate", "progression", "voicing"):   # The chord is the user's and stays.
            proposal = suggest(session, kind)
            self.assertEqual((proposal.chords[PPQ], proposal.pinned), ("IV", [PPQ]), kind)
            session.reject()

    def test_a_chord_can_be_stored_without_notes_when_none_are_found(self):
        session = harmonized(TUNE)
        project = session.project
        before = deepcopy(project.setting.voices)
        task = session.set_chord(PPQ, "vi")
        self.assertEqual(project.setting.chords[PPQ], "I")      # Nothing is stored while the search runs.
        session.store_chords(task.wanted, task.pinned)          # What the window does if the search fails.
        self.assertEqual((project.setting.chords[PPQ], project.setting.pinned), ("vi", [PPQ]))
        self.assertEqual(project.setting.voices, before)
        session.undo()
        self.assertEqual((project.setting.chords[PPQ], project.setting.pinned), ("I", []))

    def test_the_suggested_grid_keeps_pins(self):
        session = Session(score(TUNE))
        session.set_chord(PPQ // 2 * 3, "V")           # Off the beat, where no suggested point lies.
        session.set_chord(2 * PPQ, "")
        session.remove_chord(3 * PPQ)
        self.assertNotIn(3 * PPQ, session.project.setting.chords)
        session.suggest_grid()
        self.assertEqual(sorted(session.project.setting.chords), sorted({*range(0, 8 * PPQ, PPQ), 144}))
        self.assertEqual(session.project.setting.pinned, [144])


def suggest_after_reject(session, kind):
    session.reject()
    return suggest(session, kind)


class InvariantTests(unittest.TestCase):
    def test_random_editing_never_leaves_an_invalid_score_and_undo_restores_each_state(self):
        random.seed(11)
        for trial in range(12):
            session = harmonized(TUNE)
            session.add_setting("Other")
            session.select(FIRST_SETTING)
            session._past.clear()
            project = session.project
            history = [project_to_data(project)]
            for _ in range(60):
                voice = random.choice(VOICES)
                track = session.track(voice)
                index = random.randrange(len(track)) if track else 0
                tick = random.randrange(0, max(1, project.length), PPQ // 2)
                edits = [
                    lambda: session.append(random.choice((48, 96, 144)), random.random() < .1),
                    lambda: session.insert(voice, index, random.choice((48, 96)), random.random() < .2),
                    lambda: session.delete(voice, index),
                    lambda: session.split(voice, index, 48),
                    lambda: session.merge(voice, index, random.choice(("first", "second"))),
                    lambda: session.tie(voice, index),
                    lambda: session.toggle_rest(voice, index),
                    lambda: session.set_pitch(voice, index, random.randrange(45, 80)),
                    lambda: session.clear_pitch(voice, index),
                    lambda: session.toggle_lock(voice, index),
                    lambda: session.toggle_phrase(tick),
                    lambda: session.toggle_refrain(tick),
                    lambda: session.toggle_stanza_start(tick),
                    lambda: session.toggle_fermata(tick, 1.5),
                    lambda: session.store_chords({**project.setting.chords, tick: random.choice(("", "ii", "V"))},
                                                 project.setting.pinned),
                    lambda: session.copy_rhythm(project.melody, [random.choice(VOICES)]),
                    lambda: session.select(random.choice(list(project.settings))),
                ]
                steps = len(session._past)
                try:
                    random.choice(edits)()
                except Refused:
                    self.assertEqual(len(session._past), steps)
                    self.assertEqual(project_to_data(project), history[-1] | {"active": project.active})
                    continue
                validate_project(project)
                for setting in project.settings.values():
                    for line in setting.voices.values():
                        self.assertIn(sum(e.duration for e in line), (0, project.length))
                if len(session._past) > steps:
                    history.append(project_to_data(project))
                else:
                    history[-1] = project_to_data(project)   # Only the view changed.
            while session.undo():
                history.pop()
                self.assertEqual(project_to_data(project) | {"active": history[-1]["active"]}, history[-1])
            self.assertEqual(len(history), 1, trial)


if __name__ == "__main__":
    unittest.main()
