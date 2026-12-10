"""Chord naming, hand-pinned triads and the part-writing checker."""
import unittest
from pathlib import Path

from choral_builder import model
from choral_builder.audit import ERROR, WARNING, audit, describe, range_findings
from choral_builder.harmony import generate
from choral_builder.model import Event, PPQ, Project, VOICES, load_project
from choral_builder.theory import PRIMARY, chord_tones, display, parse_label, recognise, symbol, triads


def chords_of(*columns, key=("C", "major"), labels=None, lengths=None):
    """A project and four tracks from columns of (S, A, T, B) pitches, one per beat."""
    project = Project(name="Check", tonic=key[0], mode=key[1])
    lengths = lengths or [PPQ] * len(columns)
    tracks = {voice: [Event(length, column[i]) if column[i] is not None else Event(length, rest=True)
                      for column, length in zip(columns, lengths)]
              for i, voice in enumerate(VOICES)}
    grid = {sum(lengths[:i]): label for i, label in enumerate(labels or []) if label is not None}
    return project, tracks, grid


def rules(project, tracks, grid=None, severity=None):
    return {f.rule for f in audit(project, tracks, grid) if severity in (None, f.severity)}


class NamingTests(unittest.TestCase):
    def test_triads_inversions_and_dominant_seventh_are_named(self):
        c_major = Project(name="C")
        cases = {
            (48, 64, 67, 72): "I", (52, 60, 67, 72): "I6", (55, 60, 64, 72): "I64",
            (50, 65, 69, 74): "ii", (53, 62, 69, 74): "ii6", (59, 62, 65, 74): "vii°",
            (55, 62, 65, 71): "V7", (59, 62, 65, 67): "V65", (53, 55, 62, 71): "V42",
            (48, 55, 60, 67): "I",        # An open fifth still belongs to its root.
            (48, 64, 67, 69): None,       # C-E-G-A is no triad or V7 of the key.
            (48, 60, 60, 72): None,       # A bare octave is not a chord.
        }
        for pitches, label in cases.items():
            self.assertEqual(recognise(c_major, pitches), label, pitches)
        a_minor = Project(name="A", tonic="A", mode="minor")
        self.assertEqual(recognise(a_minor, (52, 56, 59, 64)), "V")
        self.assertEqual(recognise(a_minor, (52, 55, 59, 64)), "v")
        self.assertEqual(recognise(a_minor, (55, 59, 62, 67)), "VII")
        self.assertEqual(recognise(a_minor, (52, 59, 64, 71)), "V")  # No third: the dominant is assumed.

    def test_symbols_follow_the_key(self):
        a_minor = Project(name="A", tonic="A", mode="minor")
        e_flat = Project(name="Eb", tonic="Eb")
        self.assertEqual(parse_label("vii°6"), ("vii°", "6"))
        self.assertEqual(symbol(a_minor, "V65"), "E7/G♯")
        self.assertEqual(symbol(a_minor, "ii°6"), "B°/D")
        self.assertEqual(display(e_flat, "IV64"), "A♭/E♭ · IV64")
        self.assertEqual(display(e_flat, "N/A"), "N/A")
        self.assertEqual(chord_tones(e_flat, "V7"), (10, 2, 5, 8))
        self.assertIsNone(chord_tones(e_flat, "ii7"))  # Only the dominant takes a seventh here.

    def test_any_triad_can_be_pinned_and_is_voiced_in_root_position(self):
        project = Project(name="Pins")
        project.tracks["S"] = [Event(PPQ, pitch) for pitch in (72, 72, 74, 79, 77, 76, 74, 72)]
        pins = ["I", "vi", "ii", "iii", "IV", "vi", "vii°", "I"]
        project.chords = {i * PPQ: name for i, name in enumerate(pins)}
        result = generate(project)
        self.assertEqual(list(result.chords.values()), pins)
        table = triads(project)
        for i, name in enumerate(pins):
            column = [result.tracks[voice][i].pitch for voice in VOICES]
            self.assertEqual(column[3] % 12, table[name][0], name)
            self.assertTrue({pitch % 12 for pitch in column} <= set(table[name]), name)
            self.assertEqual(recognise(project, column), name)
        self.assertEqual(rules(project, result.tracks, result.chords, ERROR), set())

    def test_unpinned_points_keep_to_the_primary_triads(self):
        for tonic, mode, tune in (("C", "major", (72, 74, 76, 77, 79, 77, 74, 72)),
                                  ("A", "minor", (69, 71, 72, 74, 76, 74, 71, 69))):
            project = Project(name="Auto", tonic=tonic, mode=mode)
            project.tracks["S"] = [Event(PPQ, pitch) for pitch in tune]
            self.assertTrue(set(generate(project).chords.values()) <= set(PRIMARY[mode]))

    def test_minor_keys_offer_natural_and_raised_seventh_chords(self):
        project = Project(name="Modal", tonic="A", mode="minor")
        project.tracks["S"] = [Event(PPQ, pitch) for pitch in (72, 74, 72, 71, 69)]
        project.chords = dict(zip(range(0, 5 * PPQ, PPQ), ["i", "VII", "III", "V", "i"]))
        result = generate(project)
        self.assertEqual(result.tracks["B"][1].pitch % 12, 7)   # G natural under VII.
        self.assertIn(8, {result.tracks[v][3].pitch % 12 for v in VOICES})  # G sharp in V.


class RangeTests(unittest.TestCase):
    def test_low_melody_note_is_a_warning_and_no_longer_blocks_generation(self):
        project = Project(name="Low")
        project.tracks["S"] = [Event(PPQ, pitch) for pitch in (60, 59, 60, 62)]
        found = range_findings(project, project.tracks)
        self.assertEqual([(f.rule, f.severity, f.tick, f.voices) for f in found],
                         [("range", WARNING, PPQ, ("S",))])
        self.assertIn("Soprano B3 lies below the recommended range C4–A5", describe(project, found[0]))
        self.assertTrue(describe(project, found[0]).startswith("m. 1 · beat 2"))
        result = generate(project)
        self.assertEqual(result.tracks["S"], project.tracks["S"])
        # Generated voices still keep to their own ranges.
        self.assertEqual({f.voices for f in range_findings(project, result.tracks)}, {("S",)})

    def test_far_outside_the_range_is_an_error_and_off_the_keyboard_will_not_sound(self):
        project, tracks, _ = chords_of((72, 64, 55, 48), (72, 64, 55, 30), (98, 64, 55, 48))
        found = {(f.rule, f.severity, f.tick) for f in range_findings(project, tracks)}
        self.assertEqual(found, {("compass", ERROR, PPQ), ("compass", ERROR, 2 * PPQ)})
        project, tracks, _ = chords_of((72, 64, 55, 48), (89, 64, 55, 48))
        self.assertEqual([(f.rule, f.severity) for f in range_findings(project, tracks)], [("range", ERROR)])


class PartWritingTests(unittest.TestCase):
    def test_textbook_cadence_is_clean(self):
        # I - IV - V - I in C with the common tones held and the leading tone rising.
        project, tracks, grid = chords_of((76, 67, 60, 48), (77, 69, 60, 53), (74, 67, 59, 55), (72, 64, 60, 48),
                                          labels=["I", "IV", "V", "I"])
        self.assertEqual(audit(project, tracks, grid), [])

    def test_bundled_example_has_no_errors(self):
        example = load_project(Path(model.__file__).with_name("data") / "morning_response.choral.json")
        for variant in example.variants.values():
            self.assertEqual(rules(example, variant.tracks, variant.chords, ERROR), set(), variant.name)

    def test_parallel_and_contrary_perfect_intervals(self):
        project, tracks, _ = chords_of((72, 69, 60, 53), (74, 71, 62, 55))
        found = audit(project, tracks)
        self.assertIn(("parallel", ERROR, PPQ, ("S", "B")), {(f.rule, f.severity, f.tick, f.voices) for f in found})
        self.assertIn("parallel fifths", " ".join(f.message for f in found))
        project, tracks, _ = chords_of((72, 67, 64, 60), (74, 67, 65, 62))
        self.assertIn("octaves", " ".join(f.message for f in audit(project, tracks) if f.rule == "parallel"))
        # A fifth answered by a twelfth, the two voices moving apart.
        project, tracks, _ = chords_of((67, 64, 60, 48), (74, 67, 62, 43))
        self.assertIn("contrary", rules(project, tracks, severity=WARNING))
        self.assertNotIn("parallel", rules(project, tracks))
        # A held or repeated note is not motion.
        project, tracks, _ = chords_of((67, 64, 60, 48), (67, 65, 60, 48))
        self.assertNotIn("parallel", rules(project, tracks))

    def test_crossing_overlap_spacing_and_direct_motion(self):
        project, tracks, _ = chords_of((72, 60, 64, 48))
        self.assertIn("crossing", rules(project, tracks, severity=ERROR))
        project, tracks, _ = chords_of((79, 64, 60, 48))
        self.assertIn("spacing", rules(project, tracks))
        project, tracks, _ = chords_of((72, 64, 60, 40))   # Tenor and bass may be far apart.
        self.assertNotIn("spacing", rules(project, tracks))
        project, tracks, _ = chords_of((72, 64, 55, 48), (72, 64, 60, 57))  # Bass passes the tenor's G.
        self.assertIn("overlap", rules(project, tracks))
        project, tracks, _ = chords_of((67, 64, 59, 52), (72, 64, 60, 60))  # Soprano leaps into an octave.
        self.assertIn("direct", rules(project, tracks))
        project, tracks, _ = chords_of((71, 64, 59, 52), (72, 64, 60, 60))  # Stepwise soprano is fine.
        self.assertNotIn("direct", rules(project, tracks))

    def test_chord_membership_and_tendency_tones(self):
        project, tracks, grid = chords_of((71, 67, 62, 59), labels=["V"])
        self.assertIn("doubled-leading-tone", rules(project, tracks, grid, ERROR))
        project, tracks, grid = chords_of((72, 67, 60, 48), labels=["I"])
        self.assertEqual(rules(project, tracks, grid), {"missing-third"})
        project, tracks, grid = chords_of((72, 64, 57, 48), labels=["I"])  # A is not in C-E-G.
        self.assertEqual(rules(project, tracks, grid), {"non-chord"})
        project, tracks, _ = chords_of((72, 64, 57, 50))                    # Unlabelled: no such chord.
        self.assertEqual(rules(project, tracks), {"no-chord"})
        # A passing note between chord tones is accepted without comment.
        project, tracks, grid = chords_of((72, 67, 64, 48), (74, 67, 64, 48), (76, 67, 64, 48),
                                          labels=["I", None, None])
        self.assertEqual(audit(project, tracks, grid), [])
        project, tracks, grid = chords_of((72, 67, 60, 52), labels=["I"])  # E in the bass: really I6.
        self.assertEqual(rules(project, tracks, grid), {"inversion"})
        # V to I with the soprano's leading tone falling.
        project, tracks, grid = chords_of((71, 67, 62, 55), (67, 67, 64, 48), labels=["V", "I"])
        self.assertIn("leading-tone", rules(project, tracks, grid))
        project, tracks, grid = chords_of((65, 62, 59, 55), (67, 64, 60, 48), labels=["V7", "I"])
        self.assertIn("seventh", rules(project, tracks, grid))
        project, tracks, grid = chords_of((65, 62, 59, 55), (64, 60, 60, 48), labels=["V7", "I"])
        self.assertNotIn("seventh", rules(project, tracks, grid))

    def test_progression_cadence_and_inversion_guidelines(self):
        project, tracks, grid = chords_of((74, 67, 59, 55), (72, 69, 60, 53), (72, 67, 64, 48),
                                          labels=["V", "IV", "I"])
        self.assertIn("retrogression", rules(project, tracks, grid))
        project, tracks, grid = chords_of((72, 67, 64, 48), (72, 69, 65, 53), labels=["I", "IV"])
        found = [f for f in audit(project, tracks, grid) if f.rule == "cadence"]
        self.assertEqual(len(found), 1)
        self.assertIn("ends on IV", found[0].message)
        project, tracks, grid = chords_of((74, 65, 62, 59), (72, 67, 64, 48), labels=["vii°", "I"])
        self.assertIn("diminished", rules(project, tracks, grid))
        project, tracks, grid = chords_of((72, 64, 60, 55), (69, 65, 60, 53), (72, 67, 64, 48),
                                          labels=["I64", "IV", "I"])
        self.assertIn("six-four", rules(project, tracks, grid))
        project, tracks, grid = chords_of((72, 64, 60, 55), (71, 62, 59, 55), (72, 64, 60, 48),
                                          labels=["I64", "V", "I"])
        self.assertNotIn("six-four", rules(project, tracks, grid))   # The cadential use.

    def test_leaps_and_unpitched_notes_in_the_harmony_voices(self):
        project, tracks, _ = chords_of((72, 64, 60, 53), (72, 65, 59, 43))
        messages = [f.message for f in audit(project, tracks) if f.rule == "leap"]
        self.assertEqual(messages, ["Bass leaps a seventh (F3 to G2)."])
        project, tracks, _ = chords_of((60, 64, 60, 48), (77, 64, 60, 48))   # The tune itself may leap.
        self.assertNotIn("leap", rules(project, tracks))
        project = Project(name="Open")
        project.tracks["S"] = [Event(PPQ, 72)]
        project.tracks["A"] = [Event(PPQ)]
        found = [f for f in audit(project, project.tracks) if f.rule == "unpitched"]
        self.assertEqual([f.message for f in found], ["Alto has 1 note without a pitch."])

    def test_findings_come_in_score_order_with_errors_first(self):
        project, tracks, _ = chords_of((72, 64, 55, 48), (72, 69, 60, 53), (74, 71, 62, 55), (79, 64, 60, 48))
        found = audit(project, tracks)
        self.assertEqual([f.tick for f in found], sorted(f.tick for f in found))
        at_third_beat = [f.severity for f in found if f.tick == 2 * PPQ]
        self.assertEqual(at_third_beat, sorted(at_third_beat, key=[ERROR, WARNING].index))


if __name__ == "__main__":
    unittest.main()
