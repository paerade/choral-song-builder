"""Chord vocabulary of a key: its triads, their names and symbols, and recognition.

A Roman numeral names a chord by the scale degree of its root. Upper case is a
major triad, lower case a minor one, and a degree sign a diminished one. A
figure after the numeral gives the inversion: 6 has the third in the bass and
64 the fifth. V7 adds a seventh to the dominant; 65, 43 and 42 are its
inversions. The generator writes root-position triads only. The fuller
vocabulary is for naming what the user writes by hand.
"""
from __future__ import annotations

import re

from .model import Project, note_name, parse_pitch

# Concert pitch MIDI ranges, soprano through bass. These are design choices
# for a moderately sized choir, not universal vocal limits.
RANGES = ((60, 81), (55, 74), (48, 67), (40, 60))
VOICE_NAMES = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}
UNKNOWN = "N/A"

_TRIADS = {
    "major": {"I": (0, 4, 7), "ii": (2, 5, 9), "iii": (4, 7, 11), "IV": (5, 9, 0),
              "V": (7, 11, 2), "vi": (9, 0, 4), "vii°": (11, 2, 5)},
    # A minor key takes V and vii° from its raised seventh degree, and v and
    # VII from the natural one.
    "minor": {"i": (0, 3, 7), "ii°": (2, 5, 8), "III": (3, 7, 10), "iv": (5, 8, 0),
              "V": (7, 11, 2), "v": (7, 10, 2), "VI": (8, 0, 3), "VII": (10, 2, 5),
              "vii°": (11, 2, 5)},
}
# The chords the automatic search chooses among. Any triad can be pinned.
PRIMARY = {"major": ("I", "IV", "V"), "minor": ("i", "iv", "V")}
_TRIAD_FIGURES = ("", "6", "64")
_SEVENTH_FIGURES = ("7", "65", "43", "42")
_FIGURE = re.compile(r"^(.+?)(64|65|43|42|6|7)?$")


def tonic_pc(project: Project) -> int:
    return parse_pitch(project.tonic + "4") % 12


def leading_tone(project: Project) -> int:
    """The pitch class a semitone below the tonic, raised in a minor key."""
    return (tonic_pc(project) + 11) % 12


def triads(project: Project) -> dict[str, tuple[int, int, int]]:
    """Root, third and fifth of every triad of the key, as pitch classes."""
    if project.mode not in _TRIADS:
        raise ValueError("Choose a major or minor key before harmonizing.")
    tonic = tonic_pc(project)
    return {name: tuple((tonic + step) % 12 for step in steps)  # type: ignore[misc]
            for name, steps in _TRIADS[project.mode].items()}


def parse_label(label: str) -> tuple[str, str]:
    """Split a label such as vii°6 into the numeral and its figure."""
    match = _FIGURE.match(label or "")
    return (match[1], match[2] or "") if match else (label, "")


def chord_tones(project: Project, label: str) -> tuple[int, ...] | None:
    """Pitch classes of a labelled chord, root first. None if the key has no such chord."""
    base, figure = parse_label(label)
    tones: tuple[int, ...] | None = triads(project).get(base)
    if tones is None:
        return None
    if figure in _SEVENTH_FIGURES:
        return tones + ((tones[0] + 10) % 12,) if base == "V" else None
    return tones


def bass_tone(project: Project, label: str) -> int | None:
    """The pitch class the label puts in the bass."""
    tones = chord_tones(project, label)
    if tones is None:
        return None
    figure = parse_label(label)[1]
    figures = _SEVENTH_FIGURES if figure in _SEVENTH_FIGURES else _TRIAD_FIGURES
    return tones[figures.index(figure)]


def function(label: str) -> str:
    """Tonic, dominant or subdominant function, or 'other' for the remaining triads."""
    base = parse_label(label)[0]
    if base in ("I", "i"):
        return "tonic"
    if base in ("V", "vii°"):
        return "dominant"
    if base in ("IV", "iv", "ii", "ii°"):
        return "subdominant"
    return "other"


def pc_name(project: Project, pc: int) -> str:
    """A pitch class spelled for the key, without an octave."""
    name = re.sub(r"-?\d+$", "", note_name(60 + pc % 12, project.tonic, project.mode))
    return name.replace("b", "♭").replace("#", "♯")


def symbol(project: Project, label: str) -> str:
    """Letter-name symbol of a labelled chord, such as Dm, B° or G7/B."""
    tones = chord_tones(project, label)
    if tones is None:
        return label
    base, figure = parse_label(label)
    text = pc_name(project, tones[0])
    text += "°" if "°" in base else ("m" if base.islower() else "")
    if figure in _SEVENTH_FIGURES:
        text += "7"
    bass = bass_tone(project, label)
    if bass != tones[0]:
        text += "/" + pc_name(project, bass)  # type: ignore[arg-type]
    return text


def display(project: Project, label: str) -> str:
    """What the score shows above a chord point."""
    if chord_tones(project, label) is None:
        return label
    return f"{symbol(project, label)} · {label}"


def recognise(project: Project, pitches) -> str | None:
    """Name the chord a set of sounding pitches spells, or None if the key has none.

    The lowest pitch decides the inversion. A triad may lack its fifth, or its
    third when nothing else in the key fits. V7 needs its root and seventh.
    """
    sounding = sorted(p for p in pitches if p is not None)
    heard = {p % 12 for p in sounding}
    if len(heard) < 2:
        return None
    bass = sounding[0] % 12
    table = triads(project)
    best: tuple[int, str] | None = None
    for name, (root, third, _fifth) in table.items():
        if root not in heard or not heard <= set(table[name]):
            continue
        rank = 0 if len(heard) == 3 else (1 if third in heard else 2)
        if best is None or rank < best[0]:
            best = rank, name
    if best is not None:
        name = best[1]
        return name + _TRIAD_FIGURES[table[name].index(bass)]
    dominant = table["V"] + ((table["V"][0] + 10) % 12,)
    if len(heard) >= 3 and heard <= set(dominant) and {dominant[0], dominant[3]} <= heard:
        return "V" + _SEVENTH_FIGURES[dominant.index(bass)]
    return None
