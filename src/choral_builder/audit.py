"""Part-writing checks for a four-voice setting.

The rules are the usual classroom guidelines for SATB writing. An error is a
fault nearly every textbook forbids. A warning is a guideline that good
writing sometimes sets aside, so it asks for a look and not for a change.
SEVERITIES is the one place that decides which is which.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from .model import VOICES, Event, Project, location, note_name
from .theory import (
    RANGES, UNKNOWN, VOICE_NAMES, bass_tone, chord_tones, function, leading_tone,
    parse_label, pc_name, recognise, symbol, tonic_pc,
)

ERROR, WARNING = "error", "warning"
SEVERITIES = {
    "parallel": ERROR,            # parallel perfect fifths, octaves or unisons
    "crossing": ERROR,            # a voice sounds below the voice under it
    "doubled-leading-tone": ERROR,
    "compass": ERROR,             # the organ has no key for the note
    "range": WARNING,             # outside the recommended range of the voice
    "contrary": WARNING,          # the same perfect interval reached by contrary motion
    "direct": WARNING,            # outer voices leap in similar motion to a fifth or octave
    "overlap": WARNING,           # a voice passes the previous note of its neighbour
    "spacing": WARNING,           # more than an octave between adjacent upper voices
    "leap": WARNING,              # an awkward melodic interval in a harmony voice
    "non-chord": WARNING,         # a note outside the chord that is not a passing or neighbour note
    "no-chord": WARNING,          # the notes spell no chord of the key
    "missing-third": WARNING,
    "inversion": WARNING,         # the bass note contradicts the chord label
    "six-four": WARNING,          # a second inversion outside a cadence
    "diminished": WARNING,        # a diminished triad in root position
    "leading-tone": WARNING,      # an outer-voice leading tone that does not rise
    "seventh": WARNING,           # the seventh of V7 does not fall by step
    "retrogression": WARNING,     # dominant followed by subdominant
    "cadence": WARNING,           # an unusual chord at the end of a phrase or of the tune
    "unpitched": WARNING,
}
# A 61-note organ manual runs from C2 to C7. A 32-note pedalboard starts on the same C2.
COMPASS = (36, 96)
# Beyond this many semitones outside its range a note is treated as an error.
FAR_OUTSIDE = 4


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    tick: int
    voices: tuple[str, ...]
    message: str


@dataclass
class _Note:
    """One attack with everything tied to it."""
    voice: int
    start: int
    end: int
    pitch: int | None


def _notes(events: list[Event], voice: int) -> list[_Note]:
    notes: list[_Note] = []
    tick = 0
    for event in events:
        end = tick + event.duration
        if event.rest:
            pass
        elif event.tie and notes and notes[-1].end == tick:
            notes[-1].end = end
        else:
            notes.append(_Note(voice, tick, end, event.pitch))
        tick = end
    return notes


class _Score:
    def __init__(self, project: Project, tracks: dict[str, list[Event]], chords: dict[int, str] | None):
        self.project = project
        self.voices = [_notes(tracks.get(voice, []), i) for i, voice in enumerate(VOICES)]
        self.starts = [[note.start for note in notes] for notes in self.voices]
        self.length = max((sum(e.duration for e in events) for events in tracks.values()), default=0)
        self.chords = {tick: label for tick, label in sorted((chords or {}).items()) if tick < self.length}
        self.points = list(self.chords)
        self.leading = leading_tone(project)
        self.melody = VOICES.index(project.melody) if project.melody in VOICES else 0
        self.findings: list[Finding] = []

    def at(self, voice: int, tick: int) -> _Note | None:
        """The pitched note a voice is sounding at a tick."""
        index = bisect_right(self.starts[voice], tick) - 1
        if index < 0:
            return None
        note = self.voices[voice][index]
        return note if tick < note.end and note.pitch is not None else None

    def neighbour(self, note: _Note, step: int) -> _Note | None:
        """The note directly before or after in the same voice, if nothing separates them."""
        notes = self.voices[note.voice]
        index = bisect_right(self.starts[note.voice], note.start) - 1 + step
        if not 0 <= index < len(notes):
            return None
        other = notes[index]
        joined = other.end == note.start if step < 0 else other.start == note.end
        return other if joined and other.pitch is not None else None

    def label(self, tick: int) -> str:
        index = bisect_right(self.points, tick) - 1
        return self.chords[self.points[index]] if index >= 0 else ""

    def name(self, pitch: int) -> str:
        return note_name(pitch, self.project.tonic, self.project.mode).replace("b", "♭").replace("#", "♯")

    def add(self, rule: str, tick: int, voices, message: str, severity: str | None = None):
        names = tuple(VOICES[v] for v in voices)
        self.findings.append(Finding(rule, severity or SEVERITIES[rule], tick, names, message))

    def passing(self, note: _Note) -> bool:
        """Approached and left by step: a passing or neighbour note."""
        before, after = self.neighbour(note, -1), self.neighbour(note, 1)
        return (before is not None and after is not None
                and 0 < abs(note.pitch - before.pitch) <= 2 and 0 < abs(after.pitch - note.pitch) <= 2)


def _voice(index: int) -> str:
    return VOICE_NAMES[VOICES[index]]


def _range_and_compass(score: _Score):
    for voice, (low, high) in enumerate(RANGES):
        unpitched = [note for note in score.voices[voice] if note.pitch is None]
        if unpitched:
            count = len(unpitched)
            score.add("unpitched", unpitched[0].start, [voice],
                      f"{_voice(voice)} has {count} note{'s' if count != 1 else ''} without a pitch.")
        for note in score.voices[voice]:
            if note.pitch is None:
                continue
            if not COMPASS[0] <= note.pitch <= COMPASS[1]:
                score.add("compass", note.start, [voice],
                          f"{_voice(voice)} {score.name(note.pitch)} is outside the organ's keyboards "
                          f"({score.name(COMPASS[0])}–{score.name(COMPASS[1])}) and will not sound.")
            elif not low <= note.pitch <= high:
                distance = low - note.pitch if note.pitch < low else note.pitch - high
                side = "below" if note.pitch < low else "above"
                score.add("range", note.start, [voice],
                          f"{_voice(voice)} {score.name(note.pitch)} lies {side} the recommended range "
                          f"{score.name(low)}–{score.name(high)}.",
                          ERROR if distance > FAR_OUTSIDE else WARNING)


def _leaps(score: _Score):
    tonic = tonic_pc(score.project)
    augmented_second = {(tonic + 8) % 12, (tonic + 11) % 12} if score.project.mode == "minor" else None
    for voice, notes in enumerate(score.voices):
        if voice == score.melody:
            continue  # The tune is given; its leaps are not the harmonizer's doing.
        for before, after in zip(notes, notes[1:]):
            if before.pitch is None or after.pitch is None:
                continue
            size = abs(after.pitch - before.pitch)
            what = None
            if size > 12:
                what = "more than an octave"
            elif size in (10, 11):
                what = "a seventh"
            elif size == 6:
                what = "a tritone"
            elif size == 3 and {before.pitch % 12, after.pitch % 12} == augmented_second:
                what = "an augmented second"
            if what:
                score.add("leap", after.start, [voice],
                          f"{_voice(voice)} leaps {what} ({score.name(before.pitch)} to {score.name(after.pitch)}).")


def _interval_name(semitones: int) -> str:
    if semitones == 0:
        return "unisons"
    return "octaves" if semitones % 12 == 0 else "fifths"


def _frames(score: _Score):
    ticks = sorted({start for starts in score.starts for start in starts})
    for tick in ticks:
        now = [score.at(voice, tick) for voice in range(4)]
        before = [score.at(voice, tick - 1) if tick else None for voice in range(4)]
        attack = [note is not None and note.start == tick for note in now]
        moved = [attack[v] and before[v] is not None and now[v].pitch != before[v].pitch for v in range(4)]
        _motion(score, tick, before, now, moved)
        _vertical(score, tick, before, now, attack, moved)
        _harmony(score, tick, before, now, attack)


def _motion(score: _Score, tick, before, now, moved):
    for upper in range(4):
        for lower in range(upper + 1, 4):
            if not (moved[upper] and moved[lower]):
                continue
            was = abs(before[upper].pitch - before[lower].pitch)
            is_now = abs(now[upper].pitch - now[lower].pitch)
            if is_now % 12 not in (0, 7):
                continue
            similar = (now[upper].pitch - before[upper].pitch) * (now[lower].pitch - before[lower].pitch) > 0
            pair = f"{_voice(upper)} and {_voice(lower)}"
            if was % 12 == is_now % 12:
                if similar:
                    score.add("parallel", tick, [upper, lower],
                              f"{pair} move in parallel {_interval_name(is_now)}.")
                else:
                    score.add("contrary", tick, [upper, lower],
                              f"{pair} reach consecutive {_interval_name(is_now or 12)} by contrary motion.")
            elif similar and (upper, lower) == (0, 3) and abs(now[0].pitch - before[0].pitch) > 2:
                kind = "an octave" if is_now % 12 == 0 else "a fifth"
                score.add("direct", tick, [upper, lower],
                          f"Soprano and Bass move the same way into {kind} while the soprano leaps.")


def _vertical(score: _Score, tick, before, now, attack, moved):
    sounding = [v for v in range(4) if now[v] is not None]
    for upper, lower in zip(sounding, sounding[1:]):
        if not (attack[upper] or attack[lower]):
            continue
        gap = now[upper].pitch - now[lower].pitch
        if gap < 0:
            score.add("crossing", tick, [upper, lower],
                      f"{_voice(upper)} ({score.name(now[upper].pitch)}) is below "
                      f"{_voice(lower)} ({score.name(now[lower].pitch)}).")
        elif gap > 12 and lower < 3 and lower == upper + 1:
            score.add("spacing", tick, [upper, lower],
                      f"{_voice(upper)} and {_voice(lower)} are more than an octave apart.")
    for upper, lower in zip(range(3), range(1, 4)):
        if before[upper] is None or before[lower] is None or now[upper] is None or now[lower] is None:
            continue
        if moved[lower] and now[lower].pitch > before[upper].pitch:
            score.add("overlap", tick, [lower, upper],
                      f"{_voice(lower)} rises above the note {_voice(upper)} has just left.")
        if moved[upper] and now[upper].pitch < before[lower].pitch:
            score.add("overlap", tick, [upper, lower],
                      f"{_voice(upper)} falls below the note {_voice(lower)} has just left.")
    leading = [v for v in sounding if now[v].pitch % 12 == score.leading]
    if len(leading) > 1 and any(attack[v] for v in leading):
        label = score.label(tick)
        resolves = not label or label == UNKNOWN or function(label) == "dominant"
        score.add("doubled-leading-tone", tick, leading,
                  f"The leading tone {pc_name(score.project, score.leading)} is doubled "
                  f"({' and '.join(_voice(v) for v in leading)}).",
                  ERROR if resolves else WARNING)


def _harmony(score: _Score, tick, before, now, attack):
    sounding = [v for v in range(4) if now[v] is not None]
    if not any(attack):
        return
    label = score.label(tick)
    tones = chord_tones(score.project, label) if label and label != UNKNOWN else None
    if tones is None:
        if len(sounding) < 3 or recognise(score.project, [now[v].pitch for v in sounding]):
            return
        if all(score.passing(now[v]) for v in sounding if attack[v]):
            return
        names = "–".join(score.name(now[v].pitch) for v in reversed(sounding))
        score.add("no-chord", tick, sounding, f"{names} spell no triad or V7 of the key.")
        return
    outside = [v for v in sounding if now[v].pitch % 12 not in tones]
    for v in outside:
        if attack[v] and not score.passing(now[v]):
            score.add("non-chord", tick, [v],
                      f"{_voice(v)} {score.name(now[v].pitch)} is not in {label} "
                      f"({symbol(score.project, label)}) and is not a passing or neighbour note.")
    if outside:
        return
    heard = {now[v].pitch % 12 for v in sounding}
    if len(sounding) >= 3 and tones[1] not in heard:
        score.add("missing-third", tick, sounding,
                  f"{label} has no third ({pc_name(score.project, tones[1])}).")
    lowest = min(sounding, key=lambda v: now[v].pitch)
    if len(sounding) >= 3 and attack[lowest] and now[lowest].pitch % 12 != bass_tone(score.project, label):
        actual = recognise(score.project, [now[v].pitch for v in sounding])
        score.add("inversion", tick, [lowest],
                  f"{_voice(lowest)} has {score.name(now[lowest].pitch)}, so this sounds as "
                  f"{actual or 'an inversion'}, not {label}.")
    _resolution(score, tick, before, now, label)


def _resolution(score: _Score, tick, before, now, label):
    """Tendency tones of the chord just left, checked where the harmony changes."""
    if tick not in score.chords or tick == 0:
        return
    previous = score.label(tick - 1)
    if not previous or previous == UNKNOWN or previous == label:
        return
    base, figure = parse_label(previous)
    resolving = function(label) == "tonic" or parse_label(label)[0] in ("vi", "VI")
    if function(previous) == "dominant" and resolving:
        for v in (0, 3):
            if before[v] is None or now[v] is None or before[v].pitch % 12 != score.leading:
                continue
            if now[v].pitch - before[v].pitch != 1:
                score.add("leading-tone", tick, [v],
                          f"The leading tone in the {_voice(v).lower()} does not rise to the tonic.")
    if base == "V" and figure in ("7", "65", "43", "42"):
        seventh = (tonic_pc(score.project) + 5) % 12
        for v in range(4):
            if before[v] is None or now[v] is None or before[v].pitch % 12 != seventh:
                continue
            if before[v].pitch - now[v].pitch not in (1, 2):
                score.add("seventh", tick, [v],
                          f"The seventh of V7 in the {_voice(v).lower()} does not fall by step.")


def _progression(score: _Score):
    labelled = [(tick, label) for tick, label in score.chords.items()
                if label and chord_tones(score.project, label) is not None]
    for index, (tick, label) in enumerate(labelled):
        base, figure = parse_label(label)
        following = labelled[index + 1][1] if index + 1 < len(labelled) else ""
        if "°" in base and figure == "":
            score.add("diminished", tick, [],
                      f"{label} is a diminished triad in root position; it is normally used as {base}6.")
        if figure == "64" and not (function(label) == "tonic" and parse_label(following)[0] == "V"):
            score.add("six-four", tick, [],
                      f"{label} is a second inversion; it is normally kept for a cadence (I64 to V) "
                      "or a passing bass.")
        if function(label) == "dominant" and following and function(following) == "subdominant":
            score.add("retrogression", labelled[index + 1][0], [],
                      f"{label} moves to {following}; a dominant normally resolves to the tonic or to vi.")
    if not labelled:
        return
    # A section starts a phrase too, so the end of an introduction or a stanza is a cadence.
    marks = {*score.project.phrases, score.project.intro_end}
    if score.project.refrain is not None:
        marks.add(score.project.refrain)
    ends = sorted(tick for tick in marks if 0 < tick < score.length) + [score.length]
    known = dict(labelled)
    for end in ends:
        # The chord in force where the phrase ends. A place without a named chord is not judged.
        index = bisect_right(score.points, end - 1) - 1
        if index < 0 or score.points[index] not in known:
            continue
        tick = score.points[index]
        label = known[tick]
        base = parse_label(label)[0]
        if end == score.length:
            if label not in ("I", "i"):
                score.add("cadence", tick, [], f"The tune ends on {label}; a hymn normally ends on a "
                          "root-position tonic chord.")
        elif function(label) not in ("tonic", "dominant") and base not in ("vi", "VI"):
            score.add("cadence", tick, [], f"The phrase closes on {label}; phrases normally close on "
                      "I, V or vi.")


def audit(project: Project, tracks: dict[str, list[Event]], chords: dict[int, str] | None = None) -> list[Finding]:
    """Every finding for the four tracks, in score order with errors first at each place."""
    score = _Score(project, tracks, chords)
    _range_and_compass(score)
    _leaps(score)
    _frames(score)
    _progression(score)
    order = {ERROR: 0, WARNING: 1}
    return sorted(score.findings, key=lambda f: (f.tick, order[f.severity], f.rule, f.voices))


def range_findings(project: Project, tracks: dict[str, list[Event]]) -> list[Finding]:
    """Entered pitches outside a voice's recommended range or the organ's compass."""
    score = _Score(project, tracks, None)
    _range_and_compass(score)
    return sorted((f for f in score.findings if f.rule in ("range", "compass")), key=lambda f: f.tick)


def describe(project: Project, finding: Finding) -> str:
    return f"{location(project, finding.tick)} — {finding.message}"
