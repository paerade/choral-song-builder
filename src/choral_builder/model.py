"""Editable score, musical coordinates, and versioned project persistence."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

PPQ = 96
VOICES = ("S", "A", "T", "B")
SCHEMA_VERSION = 1
FORMAT = "choral-builder"
LETTERS = "CDEFGAB"
NATURALS = (0, 2, 4, 5, 7, 9, 11)
SCALES = {"major": NATURALS, "minor": (0, 2, 3, 5, 7, 8, 10)}
FLAT_KEYS = {"F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb"}
PITCH_PATTERN = re.compile(r"^([A-Ga-g])([#b]*)(-?\d+)?$")
# A fermata holds its note for this many times the written value.
FERMATA_DEFAULT = 1.5
FERMATA_RANGE = (1.1, 4.0)


def _split_name(value: str) -> tuple[str, int, int | None]:
    normal = value.strip().replace("♯", "#").replace("♭", "b").replace("♮", "")
    match = PITCH_PATTERN.fullmatch(normal)
    if not match or ("#" in match[2] and "b" in match[2]):
        raise ValueError(f"Invalid pitch spelling {value!r}. Try C4, F#4, or Bb3.")
    return match[1].upper(), match[2].count("#") - match[2].count("b"), (
        int(match[3]) if match[3] is not None else None
    )


def _pitch_class(letter: str, alteration: int) -> int:
    return (NATURALS[LETTERS.index(letter)] + alteration) % 12


def parse_pitch(value: str) -> int:
    """Read scientific pitch notation, where middle C is C4 (MIDI note 60)."""
    letter, alteration, octave = _split_name(value)
    if octave is None:
        raise ValueError("Enter an octave, for example C4.")
    pitch = 12 * (octave + 1) + NATURALS[LETTERS.index(letter)] + alteration
    if not 0 <= pitch <= 127:
        raise ValueError("Pitch falls outside MIDI's 0–127 range.")
    return pitch


def _spelled_scale(tonic: str, mode: str) -> list[tuple[str, int, int]]:
    letter, alteration, octave = _split_name(tonic)
    if octave is not None or mode not in SCALES:
        raise ValueError("A key needs a tonic pitch class and major or minor mode.")
    root = _pitch_class(letter, alteration)
    result = []
    for i, offset in enumerate(SCALES[mode]):
        index = (LETTERS.index(letter) + i) % 7
        pc = (root + offset) % 12
        delta = (pc - NATURALS[index] + 6) % 12 - 6
        result.append((LETTERS[index], delta, pc))
    return result


def _choose_spelling(pitch: int, tonic: str, mode: str) -> tuple[str, int]:
    scale = _spelled_scale(tonic, mode)
    pc = pitch % 12
    for letter, alteration, scale_pc in scale:
        if scale_pc == pc:
            return letter, alteration
    if mode == "minor" and pc == (scale[0][2] - 1) % 12:
        return scale[6][0], scale[6][1] + 1
    # For an unspelled chromatic pitch, prefer the key signature's direction.
    prefer_flats = sum(a for _, a, _ in scale) < 0
    if not any(a for _, a, _ in scale):
        prefer_flats = tonic in FLAT_KEYS
    preferred_sign = -1 if prefer_flats else 1
    candidates = [
        (abs(alteration + sign), sign != preferred_sign, letter, alteration + sign)
        for letter, alteration, scale_pc in scale
        for sign in (-1, 1)
        if (scale_pc + sign) % 12 == pc
    ]
    _, _, letter, alteration = min(candidates)
    return letter, alteration


def note_name(pitch: int, tonic: str = "C", mode: str = "major") -> str:
    """Return a key-aware note name at concert pitch, including octave."""
    letter, alteration = _choose_spelling(pitch, tonic, mode)
    octave = (pitch - NATURALS[LETTERS.index(letter)] - alteration) // 12 - 1
    accidental = "#" * max(0, alteration) + "b" * max(0, -alteration)
    return f"{letter}{accidental}{octave}"


def degree(pitch: int, tonic: str, mode: str, spelling: str = "") -> str:
    """Return the spelled degree; minor alterations use natural minor as baseline."""
    if spelling:
        letter, alteration, octave = _split_name(spelling)
        if _pitch_class(letter, alteration) != pitch % 12 or (
            octave is not None and parse_pitch(spelling) != pitch
        ):
            raise ValueError(f"{spelling!r} does not match MIDI pitch {pitch}.")
    else:
        letter, alteration = _choose_spelling(pitch, tonic, mode)
    scale = _spelled_scale(tonic, mode)
    i = next(i for i, item in enumerate(scale) if item[0] == letter)
    delta = alteration - scale[i][1]
    return "♯" * max(0, delta) + "♭" * max(0, -delta) + str(i + 1)


@dataclass
class Event:
    duration: int
    pitch: int | None = None
    rest: bool = False
    tie: bool = False
    spelling: str = ""


def _new_tracks() -> dict[str, list[Event]]:
    return {v: [] for v in VOICES}


@dataclass
class Variant:
    name: str
    tracks: dict[str, list[Event]]
    chords: dict[int, str]
    source: str
    score: float = 0


@dataclass
class Project:
    name: str
    tonic: str = "C"
    mode: str = "major"
    numerator: int = 4
    denominator: int = 4
    tempo: float = 90
    beat_ticks: int = PPQ
    pickup: int = 0
    melody: str = "S"
    tracks: dict[str, list[Event]] = field(default_factory=_new_tracks)
    chords: dict[int, str] = field(default_factory=dict)
    phrases: list[int] = field(default_factory=lambda: [0])
    refrain: int | None = None
    variants: dict[str, Variant] = field(default_factory=dict)
    arrangement: dict = field(default_factory=dict)
    # A written introduction occupies the ticks before intro_end; 0 means there is none.
    intro_end: int = 0
    # Hold factor of each fermata, keyed by the tick at which its melody note starts.
    fermatas: dict[int, float] = field(default_factory=dict)

    @property
    def length(self) -> int:
        return max((sum(e.duration for e in events) for events in self.tracks.values()), default=0)

    @property
    def bar_ticks(self) -> int:
        return self.numerator * 4 * PPQ // self.denominator

    def _harmonic_inputs(self) -> dict:
        return {
            "tonic": self.tonic, "mode": self.mode, "meter": [self.numerator, self.denominator],
            "pickup": self.pickup, "melody": self.melody, "chords": self.chords,
            "phrases": self.phrases,
        }

    def fingerprint(self) -> str:
        """Identify the score revision a harmonization was made from.

        Only what the harmonizer reads belongs here. The refrain marker and
        the spelling of a pitch change the display and the MIDI markers, so
        editing them leaves saved versions usable.
        """
        inputs = self._harmonic_inputs()
        inputs["tracks"] = {v: [[e.duration, e.pitch, e.rest, e.tie] for e in events]
                            for v, events in self.tracks.items()}
        return _digest(inputs)

    def legacy_fingerprints(self) -> set[str]:
        """Revision hashes an earlier release would have written for this score.

        They also covered the refrain marker and the spellings. A version made
        before the refrain was marked hashed it as absent, so that is accepted too.
        """
        inputs = self._harmonic_inputs()
        inputs["tracks"] = {v: [asdict(e) for e in events] for v, events in self.tracks.items()}
        return {_digest({**inputs, "refrain": refrain}) for refrain in {self.refrain, None}}


def _digest(inputs: dict) -> str:
    encoded = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def location(project: Project, tick: int) -> str:
    """Display a written measure and beat; pickup counts backwards from the downbeat."""
    if tick < 0:
        raise ValueError("A score position cannot be negative.")
    if tick < project.pickup:
        measure = "Pickup"
        offset = project.bar_ticks - project.pickup + tick
    else:
        index, offset = divmod(tick - project.pickup, project.bar_ticks)
        measure = f"m. {index + 1}"
    beat = Fraction(offset * project.denominator, PPQ * 4) + 1
    whole, remainder = divmod(beat.numerator, beat.denominator)
    label = str(whole) if not remainder else f"{whole}+{remainder}/{beat.denominator}"
    return f"{measure} · beat {label}"


def _governing_track(tracks: dict[str, list[Event]], melody: str) -> list[Event]:
    """The rhythm that decides where the harmony may change.

    A sounding bass holds the root, so its attacks govern. An empty bass takes
    the melody's rhythm during generation, so the melody stands in for it.
    """
    return tracks.get("B") or tracks.get(melody) or []


def default_chords(project: Project) -> dict[int, str]:
    """Offer beat-level changes in common meters; sustained bass notes remain intact.

    A beat inside a sustained note passes its change point to the next attack,
    so a dotted quarter followed by an eighth may change chord on the eighth.
    """
    length = project.length
    if length == 0:
        return {}
    meter_unit = 4 * PPQ // project.denominator
    compound = project.numerator >= 6 and project.numerator % 3 == 0
    beat = meter_unit * (3 if compound else 1)
    starts = {0}
    bar = project.pickup - project.bar_ticks if project.pickup else 0
    while bar < length:
        starts.update(t for t in range(bar, bar + project.bar_ticks, beat) if 0 <= t < length)
        bar += project.bar_ticks
    bass = _governing_track(project.tracks, project.melody)
    if bass:
        attacks: list[int] = []
        rests: list[tuple[int, int]] = []
        t = 0
        for e in bass:
            if e.rest:
                rests.append((t, t + e.duration))
            elif not e.tie:
                attacks.append(t)
            t += e.duration
        placed = {0}
        for tick in starts:
            # A grid boundary in a bass rest is permissible; there is no held
            # sounding root that would conflict with a new chord.
            if any(first <= tick < last for first, last in rests):
                placed.add(tick)
                continue
            following = bisect_left(attacks, tick)
            if following < len(attacks):
                placed.add(attacks[following])
        starts = placed
    return {tick: "" for tick in sorted(starts)}


def chord_reach(tracks: dict[str, list[Event]], melody: str) -> int:
    """How far the rhythm that governs chord changes has been entered."""
    track = _governing_track(tracks, melody)
    if not track:
        return max((sum(e.duration for e in events) for events in tracks.values()), default=0)
    return sum(e.duration for e in track)


def extend_chords(project: Project, covered: int) -> bool:
    """Give an explicit grid suggested points for rhythm entered from `covered` on.

    The grid becomes explicit when its first point is pinned. Notes entered
    after that would otherwise have no change points, and the last chord would
    be stretched across them. Points before `covered` belong to the user and
    stay as they are.
    """
    if not project.chords:
        return False
    fresh = {tick: label for tick, label in default_chords(project).items()
             if tick >= covered and tick not in project.chords}
    if fresh:
        project.chords = dict(sorted({**project.chords, **fresh}.items()))
    return bool(fresh)


def sections(project: Project) -> dict[str, tuple[int, int] | None]:
    """Tick ranges of the written introduction, the stanza and the refrain."""
    end = project.length
    start = project.intro_end if 0 < project.intro_end < end else 0
    refrain = project.refrain if project.refrain is not None and start < project.refrain < end else None
    return {
        "introduction": (0, start) if start else None,
        "stanza": (start, end if refrain is None else refrain),
        "refrain": None if refrain is None else (refrain, end),
    }


def phrase_starts(project: Project) -> list[int]:
    """Marked phrase starts together with those the sections imply, in order."""
    marks = {0, *project.phrases}
    marks.update(span[0] for span in sections(project).values() if span)
    return sorted(tick for tick in marks if 0 <= tick < max(1, project.length))


def event_starts(events: list[Event]) -> list[int]:
    """The tick at which each event begins."""
    ticks, tick = [], 0
    for event in events:
        ticks.append(tick)
        tick += event.duration
    return ticks


def _mend_ties(events: list[Event]) -> None:
    """Drop a tie that no longer continues the same sounding pitch."""
    for index, event in enumerate(events):
        if not event.tie:
            continue
        previous = events[index - 1] if index else None
        if event.rest or previous is None or previous.rest or (
            event.pitch is not None and previous.pitch is not None and event.pitch != previous.pitch
        ):
            event.tie = False


def trim_marks(project: Project) -> None:
    """Remove chord points, phrase and section marks and fermatas the score no longer reaches."""
    length = max(1, project.length)
    project.chords = {tick: label for tick, label in project.chords.items() if tick < length}
    project.phrases = sorted({0, *(tick for tick in project.phrases if tick < length)})
    if project.intro_end >= length:
        project.intro_end = 0
    if project.refrain is not None and (project.refrain >= length or project.refrain <= project.intro_end):
        project.refrain = None
    attacks = set(event_starts(project.tracks.get(project.melody, [])))
    project.fermatas = {tick: factor for tick, factor in sorted(project.fermatas.items()) if tick in attacks}


def _shift_marks(project: Project, tick: int, delta: int) -> None:
    """Move every mark at or after tick by delta. A cut clamps the marks inside it to its start."""
    def moved(mark: int) -> int:
        if mark < tick or (delta > 0 and mark == 0):
            return mark
        return mark + delta if delta > 0 else max(tick, mark + delta)

    chords: dict[int, str] = {}
    for mark, label in sorted(project.chords.items()):
        target = moved(mark)
        if not chords.get(target):  # A pinned chord wins when two points meet.
            chords[target] = label
    project.chords = dict(sorted(chords.items()))
    project.phrases = sorted({moved(mark) for mark in project.phrases})
    if project.refrain is not None:
        project.refrain = moved(project.refrain)
    if project.intro_end:
        project.intro_end = moved(project.intro_end)
    # A fermata belongs to its note: it travels with the note and goes when the note goes.
    project.fermatas = {
        mark + delta if mark >= tick else mark: factor
        for mark, factor in project.fermatas.items()
        if delta > 0 or not tick <= mark < tick - delta
    }


def insert_slot(project: Project, voice: str, index: int, duration: int, rest: bool = False) -> None:
    """Put a new slot before events[index] and make the same room in every other voice.

    A voice that is holding a note or a rest across the place holds it for
    longer. A voice that starts a note there gets an unpitched slot first.
    """
    def place(track: list[Event], at: int, slot: Event) -> None:
        # A note that was tied across this point starts afresh after the new slot.
        if at < len(track):
            track[at].tie = False
        track.insert(at, slot)

    events = project.tracks[voice]
    index = max(0, min(index, len(events)))
    tick = sum(event.duration for event in events[:index])
    place(events, index, Event(duration, rest=rest))
    for other, track in project.tracks.items():
        if other == voice or not track:
            continue
        starts = event_starts(track)
        if tick >= starts[-1] + track[-1].duration:
            continue
        if tick in starts:
            place(track, starts.index(tick), Event(duration))
        else:
            track[max(i for i, start in enumerate(starts) if start < tick)].duration += duration
    _shift_marks(project, tick, duration)
    trim_marks(project)


def delete_slot(project: Project, voice: str, index: int) -> None:
    """Remove events[index] and the time it occupied from every voice."""
    events = project.tracks[voice]
    tick = sum(event.duration for event in events[:index])
    duration = events.pop(index).duration
    end = tick + duration
    for other, track in project.tracks.items():
        if other == voice:
            continue
        kept, start = [], 0
        for event in track:
            stop = start + event.duration
            remaining = event.duration - max(0, min(stop, end) - max(start, tick))
            if remaining == event.duration:
                kept.append(event)
            elif remaining > 0:
                kept.append(replace(event, duration=remaining))
            start = stop
        project.tracks[other] = kept
    for track in project.tracks.values():
        _mend_ties(track)
    _shift_marks(project, tick, -duration)
    trim_marks(project)


def _integer(value, name: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}.")
    return value


def _validate_tracks(tracks: dict) -> None:
    if not isinstance(tracks, dict) or set(tracks) != set(VOICES):
        raise ValueError("The score must contain exactly the S, A, T, and B tracks.")
    for voice, events in tracks.items():
        if not isinstance(events, list):
            raise ValueError(f"Invalid event list in {voice}.")
        previous = None
        for e in events:
            if not isinstance(e, Event):
                raise ValueError(f"Invalid event in {voice}.")
            _integer(e.duration, f"{voice} event duration", 1)
            if e.pitch is not None and (type(e.pitch) is not int or not 0 <= e.pitch <= 127):
                raise ValueError(f"Invalid MIDI pitch in {voice}.")
            if type(e.rest) is not bool or type(e.tie) is not bool or not isinstance(e.spelling, str):
                raise ValueError(f"Invalid event flags or spelling in {voice}.")
            if e.rest and (e.pitch is not None or e.tie or e.spelling):
                raise ValueError(f"A rest in {voice} carries pitch or tie information.")
            if e.tie and (previous is None or previous.rest or (
                e.pitch is not None and previous.pitch is not None and e.pitch != previous.pitch
            )):
                raise ValueError(f"Invalid tie in {voice}.")
            if e.spelling and e.pitch is not None:
                degree(e.pitch, "C", "major", e.spelling)
            previous = e


def _validate_chords(chords: dict, length: int) -> None:
    if not isinstance(chords, dict):
        raise ValueError("Chord grid must be an object.")
    for tick, label in chords.items():
        _integer(tick, "Chord position")
        if tick >= max(1, length) or not isinstance(label, str):
            raise ValueError("Invalid chord position or label.")


def validate_project(project: Project) -> None:
    if not isinstance(project.name, str) or not project.name.strip():
        raise ValueError("Enter a project name.")
    _spelled_scale(project.tonic, project.mode)
    _integer(project.numerator, "Meter numerator", 1)
    if type(project.denominator) is not int or project.denominator not in (1, 2, 4, 8, 16, 32):
        raise ValueError("The meter denominator must be 1, 2, 4, 8, 16, or 32.")
    if type(project.tempo) not in (int, float) or not math.isfinite(project.tempo) or project.tempo <= 0:
        raise ValueError("Tempo must be positive and finite.")
    _integer(project.beat_ticks, "Tempo beat duration", 1)
    _integer(project.pickup, "Pickup duration")
    if project.pickup >= project.bar_ticks or project.melody not in VOICES:
        raise ValueError("Invalid pickup duration or melody voice.")
    _validate_tracks(project.tracks)
    length = project.length
    _validate_chords(project.chords, length)
    if not isinstance(project.phrases, list) or not project.phrases or project.phrases[0] != 0:
        raise ValueError("The first phrase must start at the beginning.")
    for t in project.phrases:
        _integer(t, "Phrase position")
    if project.phrases != sorted(set(project.phrases)) or project.phrases[-1] >= max(1, length):
        raise ValueError("Phrase starts must be unique, ordered positions inside the score.")
    if project.refrain is not None:
        _integer(project.refrain, "Refrain position")
        if project.refrain >= max(1, length):
            raise ValueError("Refrain starts outside the score.")
    _integer(project.intro_end, "Introduction end")
    if project.intro_end >= max(1, length):
        raise ValueError("The introduction must end inside the score.")
    if project.refrain is not None and project.intro_end and project.refrain <= project.intro_end:
        raise ValueError("The refrain must start after the stanza does.")
    if not isinstance(project.fermatas, dict):
        raise ValueError("Fermatas must be an object.")
    for tick, factor in project.fermatas.items():
        _integer(tick, "Fermata position")
        if tick >= max(1, length) or type(factor) not in (int, float) or not (
            FERMATA_RANGE[0] - 1e-9 <= factor <= FERMATA_RANGE[1] + 1e-9
        ):
            raise ValueError(f"A fermata must lie inside the score and hold between "
                             f"{FERMATA_RANGE[0]} and {FERMATA_RANGE[1]} times the note.")
    if not isinstance(project.variants, dict) or not isinstance(project.arrangement, dict):
        raise ValueError("Invalid variants or arrangement settings.")
    for name, variant in project.variants.items():
        if not isinstance(variant, Variant) or not name or variant.name != name:
            raise ValueError("Invalid named harmonization.")
        if not isinstance(variant.source, str) or type(variant.score) not in (float, int) or not math.isfinite(variant.score):
            raise ValueError(f"Invalid source revision or ranking in {name}.")
        _validate_tracks(variant.tracks)
        vlength = max(sum(e.duration for e in variant.tracks[v]) for v in VOICES)
        _validate_chords(variant.chords, vlength)


def save_project(project: Project, path: str | Path) -> None:
    """Save atomically. A failed write cannot replace an existing project."""
    validate_project(project)
    document = {"format": FORMAT, "version": SCHEMA_VERSION, "ppq": PPQ, "project": asdict(project)}
    data = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    path = Path(path)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.",
            suffix=".tmp", delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _decode_tracks(tracks: dict) -> dict[str, list[Event]]:
    return {voice: [Event(**e) for e in events] for voice, events in tracks.items()}


def _decode_chords(values: dict) -> dict[int, str]:
    result = {}
    for raw, label in values.items():
        if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or str(int(raw)) != raw:
            raise ValueError("Invalid chord position in project file.")
        result[int(raw)] = label
    return result


def load_project(path: str | Path) -> Project:
    """Open a supported file and reconstruct strongly typed tracks and snapshots."""
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
        if obj.get("format") != FORMAT or type(obj.get("version")) is not int or obj.get("version") != SCHEMA_VERSION:
            raise ValueError("Unrecognized project format or unsupported project version.")
        if obj.get("ppq") != PPQ:
            raise ValueError("Unsupported project time resolution.")
        data = obj["project"]
        data["tracks"] = _decode_tracks(data["tracks"])
        data["chords"] = _decode_chords(data["chords"])
        if "fermatas" in data:  # Absent from files written before fermatas existed.
            data["fermatas"] = _decode_chords(data["fermatas"])
        for name, v in data["variants"].items():
            v["tracks"] = _decode_tracks(v["tracks"])
            v["chords"] = _decode_chords(v["chords"])
            data["variants"][name] = Variant(**v)
        project = Project(**data)
        validate_project(project)
        # Files written before the revision hash changed keep their current versions.
        if project.variants:
            legacy, current = project.legacy_fingerprints(), project.fingerprint()
            for variant in project.variants.values():
                if variant.source in legacy:
                    variant.source = current
        return project
    except (TypeError, AttributeError, KeyError) as exc:
        raise ValueError(f"Invalid project file: {exc}") from exc
