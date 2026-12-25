"""Rate the chords and notes a user may choose from, with the checker's own rules.

A choice is tried on a copy of the score and the checker is run over it. What
the checker then reports about that choice decides its colour: green when it
reports nothing, yellow for a guideline, red for a rule break. Every choice
stays available; the rating informs and does not forbid.
"""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy

from .audit import ERROR, audit
from .model import VOICES, Project, default_chords, event_starts, mend_ties, note_name
from .theory import PRIMARY, RANGES, UNKNOWN, chord_tones, display, triads

GOOD, FAIR, POOR = "green", "yellow", "red"
SYMBOLS = {GOOD: "✓", FAIR: "!", POOR: "✕"}
# Triads that are usual in hymn harmony beside the three primary ones.
_COMMON = {"major": ("vi", "ii"), "minor": ("VI", "III")}


def _spoken(project: Project, pitch: int) -> str:
    return note_name(pitch, project.tonic, project.mode).replace("b", "♭").replace("#", "♯")


def rate_chords(project: Project, tick: int) -> list[tuple[str, str, str]]:
    """Every triad of the key as (label, rating, reason) for the chord at a position.

    Red: the melody has a note there that is not in the chord and does not
    pass by step. Yellow: the chord breaks a guideline about progressions or
    cadences, or is rare in this style. Green: neither.
    """
    setting = project.setting
    grid = dict(setting.chords) or default_chords(project, project.tracks(setting))
    melody = project.melody_only()

    def reported(chords):
        return {(f.rule, f.tick, f.message) for f in audit(project, melody, chords)}

    without = reported({**grid, tick: ""})
    usual = PRIMARY[project.mode] + _COMMON[project.mode]
    sung = None  # The melody note sounding at the position.
    for start, event in zip(event_starts(project.tune), project.tune):
        if start <= tick < start + event.duration and not event.rest:
            sung = event.pitch
    rated = []
    for label in triads(project):
        found = sorted(reported({**grid, tick: label}) - without, key=lambda item: item[1])
        clash = next((message for rule, _, message in found if rule == "non-chord"), None)
        if clash:
            rated.append((label, POOR, clash))
        elif found:
            rated.append((label, FAIR, found[0][2]))
        elif sung is not None and sung % 12 not in chord_tones(project, label):
            rated.append((label, FAIR, f"The melody's {_spoken(project, sung)} is not in "
                                       f"{display(project, label)}; it only passes by step."))
        elif label not in usual:
            rated.append((label, FAIR, f"{display(project, label)} fits the melody but is rare in hymn harmony."))
        else:
            rated.append((label, GOOD, f"{display(project, label)} fits the melody and the chords around it."))
    return rated


def chord_at(project: Project, tick: int) -> str:
    """The chord in force at a position of the displayed harmonization, or '' if none is named."""
    chords = project.setting.chords
    points = sorted(chords)
    at = bisect_right(points, tick) - 1
    label = chords[points[at]] if at >= 0 else ""
    return label if label and label != UNKNOWN and chord_tones(project, label) is not None else ""


def rate_notes(project: Project, voice: str, index: int) -> list[tuple[int, str, str]]:
    """The notes of the chord in force that lie in a voice's range, highest first, as (pitch, rating, reason).

    Empty when no chord is named there. Each note is tried in place of the
    selected one and judged by what the checker reports for that voice from
    the note's start to the start of the next.
    """
    setting = project.setting
    track = setting.voices.get(voice) or []
    if voice == project.melody or not 0 <= index < len(track) or track[index].rest:
        return []
    while index > 0 and track[index].tie:
        index -= 1
    starts = event_starts(track)
    tick = starts[index]
    label = chord_at(project, tick)
    if not label:
        return []
    tones = chord_tones(project, label)
    following = next((start for start, event in zip(starts[index + 1:], track[index + 1:]) if not event.tie),
                     project.length)
    low, high = RANGES[VOICES.index(voice)]
    rated = []
    for pitch in range(high, low - 1, -1):
        if pitch % 12 not in tones:
            continue
        trial = deepcopy(track)
        trial[index].pitch, trial[index].spelling = pitch, ""
        mend_ties(trial)
        tracks = {**project.tracks(setting), voice: trial}
        found = [f for f in audit(project, tracks, setting.chords)
                 if voice in f.voices and tick <= f.tick <= following]
        found.sort(key=lambda f: f.severity != ERROR)
        if not found:
            rated.append((pitch, GOOD, f"{_spoken(project, pitch)} fits the chord and the voices around it."))
        else:
            rated.append((pitch, POOR if found[0].severity == ERROR else FAIR, found[0].message))
    return rated
