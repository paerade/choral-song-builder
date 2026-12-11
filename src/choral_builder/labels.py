"""Keep the chord labels of a harmonization in step with its notes.

The rule has three parts. A chord the user pinned is never changed; a note
that disagrees with it is left for the checker to report. Any other label
follows the notes at its change point: it stays while they fit it, takes the
name of the chord they spell once they stop fitting, and reads N/A when they
spell no chord of the key. A note that moves by step between its neighbours
(a passing or neighbour note) does not count against a chord, and neither
does a note held over from the chord before.
"""
from __future__ import annotations

from .audit import _Score
from .model import Event, Project
from .theory import UNKNOWN, bass_tone, chord_tones, recognise


def sounding(score: _Score, tick: int):
    """The pitched notes sounding at a tick, top voice first, or None while a note there lacks its pitch."""
    notes = []
    for voice in range(4):
        for note in score.voices[voice]:
            if note.start <= tick < note.end:
                if note.pitch is None:
                    return None
                notes.append(note)
                break
    return notes


def fits(score: _Score, label: str, tick: int, notes, at_point: bool = True) -> bool:
    """Whether the notes sounding at a tick can be heard as the labelled chord."""
    tones = chord_tones(score.project, label) if label and label != UNKNOWN else None
    if tones is None:
        return False
    for note in notes:
        # A foreign note counts where it is struck, unless it only passes by step.
        if note.pitch % 12 not in tones and note.start == tick and not score.passing(note):
            return False
    if at_point:
        lowest = min(notes, key=lambda note: note.pitch).pitch % 12
        # A chord tone other than the labelled one in the bass is a different inversion.
        if lowest in tones and lowest != bass_tone(score.project, label):
            return False
    return True


def name_at(score: _Score, tick: int) -> str | None:
    """The label the notes at a tick ask for, or None when there are too few to say."""
    notes = sounding(score, tick)
    if notes is None or len(notes) < 3:
        return None
    return recognise(score.project, [note.pitch for note in notes]) or UNKNOWN


def settle(project: Project, tracks: dict[str, list[Event]], chords: dict[int, str],
           pinned=()) -> dict[int, str]:
    """The chord labels after the rule above has been applied at every change point.

    Change points are neither added nor removed. A point is left alone while
    fewer than three voices sound there or one of them still lacks its pitch.
    """
    if not chords:
        return {}
    score = _Score(project, tracks, chords)
    kept = set(pinned)
    result = dict(sorted(chords.items()))
    for tick, label in result.items():
        if tick in kept or tick >= score.length:
            continue
        notes = sounding(score, tick)
        if notes is None or len(notes) < 3 or fits(score, label, tick, notes):
            continue
        result[tick] = recognise(project, [note.pitch for note in notes]) or UNKNOWN
    return result


def stray(project: Project, tracks: dict[str, list[Event]], chords: dict[int, str], tick: int) -> str | None:
    """The label a tick between change points needs, if the notes there left the chord in force.

    Used after a note is set by hand, so that an edit away from a change
    point can still show a new chord, or N/A, at the note that was changed.
    """
    if not chords or tick in chords:
        return None
    score = _Score(project, tracks, chords)
    notes = sounding(score, tick)
    if notes is None or len(notes) < 3:
        return None
    governing = score.label(tick)
    if fits(score, governing, tick, notes, at_point=False):
        return None
    named = recognise(project, [note.pitch for note in notes]) or UNKNOWN
    return None if named == governing else named
