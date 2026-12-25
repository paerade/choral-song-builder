"""The score: one melody with harmonizations layered over it, and its file format.

The melody is stored once. A harmonization (a Setting) holds only what it adds:
the three other voices, a chord for each change point, which of those chords
the user pinned, and which notes the user locked by hand. Editing the melody
therefore reaches every harmonization at once.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field, replace
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
import tempfile

PPQ = 96
VOICES = ("S", "A", "T", "B")
SCHEMA_VERSION = 2
FORMAT = "choral-builder"
LETTERS = "CDEFGAB"
NATURALS = (0, 2, 4, 5, 7, 9, 11)
SCALES = {"major": NATURALS, "minor": (0, 2, 3, 5, 7, 8, 10)}
FLAT_KEYS = {"F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb"}
PITCH_PATTERN = re.compile(r"^([A-Ga-g])([#b]*)(-?\d+)?$")
# A fermata holds its note for this many times the written value.
FERMATA_DEFAULT = 1.5
FERMATA_RANGE = (1.1, 4.0)
FIRST_SETTING = "Setting 1"
# The clef a staff is drawn in. It changes the picture only, never a pitch.
# treble8 is the treble clef that sounds an octave lower, as tenors often read it.
CLEFS = ("treble", "treble8", "bass")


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
    # A harmony note the user set by hand. The harmonizer works around it.
    locked: bool = False


@dataclass
class Setting:
    """A harmonization: what is layered over the melody."""
    name: str
    # The three voices that do not carry the melody. An empty voice follows
    # the melody's rhythm when the harmonizer writes it.
    voices: dict[str, list[Event]] = field(default_factory=dict)
    # The chord at each change point. No points at all means the suggested
    # grid; a point with an empty label has no chord yet.
    chords: dict[int, str] = field(default_factory=dict)
    # Change points whose chord the user chose. The harmonizer keeps them.
    pinned: list[int] = field(default_factory=list)


def _first_settings() -> dict[str, Setting]:
    return {FIRST_SETTING: Setting(FIRST_SETTING)}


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
    melody: str = "S"  # The voice that carries the tune.
    tune: list[Event] = field(default_factory=list)
    phrases: list[int] = field(default_factory=lambda: [0])
    refrain: int | None = None
    # A written introduction occupies the ticks before intro_end; 0 means there is none.
    intro_end: int = 0
    # Hold factor of each fermata, keyed by the tick at which its melody note starts.
    fermatas: dict[int, float] = field(default_factory=dict)
    settings: dict[str, Setting] = field(default_factory=_first_settings)
    active: str = FIRST_SETTING
    arrangement: dict = field(default_factory=dict)
    # Clefs the user chose, by voice. A voice not listed has its usual clef.
    clefs: dict[str, str] = field(default_factory=dict)

    def clef(self, voice: str) -> str:
        """The clef a voice is shown in: treble for soprano and alto, bass for tenor and bass, unless chosen."""
        return self.clefs.get(voice, "bass" if voice in ("T", "B") else "treble")

    @property
    def bar_ticks(self) -> int:
        return self.numerator * 4 * PPQ // self.denominator

    @property
    def length(self) -> int:
        return sum(e.duration for e in self.tune)

    @property
    def others(self) -> tuple[str, ...]:
        """The voices a harmonization writes."""
        return tuple(voice for voice in VOICES if voice != self.melody)

    @property
    def setting(self) -> Setting:
        """The harmonization being shown and edited."""
        return self.settings[self.active]

    def tracks(self, setting: Setting | None = None) -> dict[str, list[Event]]:
        """All four voices of one harmonization; the active one unless another is given.

        The lists are the stored ones, so changing them in place changes the score.
        """
        setting = self.setting if setting is None else setting
        return {voice: self.tune if voice == self.melody else setting.voices.setdefault(voice, [])
                for voice in VOICES}

    def melody_only(self) -> dict[str, list[Event]]:
        return {voice: self.tune if voice == self.melody else [] for voice in VOICES}


def step_in_key(pitch: int, tonic: str, mode: str, direction: int) -> int:
    """The next pitch of the key's scale above (direction 1) or below (-1) a pitch."""
    root = parse_pitch(tonic + "4") % 12
    scale = {(root + step) % 12 for step in SCALES[mode]}
    pitch += direction
    while pitch % 12 not in scale:
        pitch += direction
    return pitch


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


def event_starts(events: list[Event]) -> list[int]:
    """The tick at which each event begins."""
    ticks, tick = [], 0
    for event in events:
        ticks.append(tick)
        tick += event.duration
    return ticks


def span_of(events: list[Event], index: int) -> tuple[int, int]:
    """Start and end tick of events[index]."""
    start = sum(event.duration for event in events[:index])
    return start, start + events[index].duration


def _governing_track(tracks: dict[str, list[Event]], melody: str) -> list[Event]:
    """The rhythm that decides where the harmony may change.

    A sounding bass holds the root, so its attacks govern. An empty bass takes
    the melody's rhythm during generation, so the melody stands in for it.
    """
    return tracks.get("B") or tracks.get(melody) or []


def default_chords(project, tracks: dict[str, list[Event]]) -> dict[int, str]:
    """Offer beat-level changes in common meters; sustained bass notes remain intact.

    A beat inside a sustained note passes its change point to the next attack,
    so a dotted quarter followed by an eighth may change chord on the eighth.
    """
    length = max((sum(e.duration for e in events) for events in tracks.values()), default=0)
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
    bass = _governing_track(tracks, project.melody)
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


# ----------------------------------------------------------------- editing helpers

def mend_ties(events: list[Event]) -> None:
    """Drop a tie that no longer continues a sounding note, and give the rest its pitch."""
    for index, event in enumerate(events):
        if not event.tie:
            continue
        previous = events[index - 1] if index else None
        if event.rest or previous is None or previous.rest:
            event.tie = False
        else:
            event.pitch, event.spelling, event.locked = previous.pitch, previous.spelling, previous.locked


def open_time(track: list[Event], tick: int, duration: int, rest: bool = False) -> None:
    """Make room in an accompanying voice for time inserted into the melody.

    A voice holding a note or a rest across the place holds it for longer. A
    voice that starts something there gets a new slot first: a rest if the
    melody rests, otherwise a note without a pitch.
    """
    starts = event_starts(track)
    if not track or tick >= starts[-1] + track[-1].duration:
        return
    if tick in starts:
        at = starts.index(tick)
        track[at].tie = False  # A note tied across this point starts afresh after the new slot.
        track.insert(at, Event(duration, rest=rest))
    else:
        track[max(i for i, start in enumerate(starts) if start < tick)].duration += duration


def cut_time(track: list[Event], tick: int, duration: int) -> list[Event]:
    """The track without the time from tick to tick + duration."""
    kept, start, end = [], 0, tick + duration
    orphaned = False  # The note a following tie continued has just been cut away.
    for event in track:
        stop = start + event.duration
        remaining = event.duration - max(0, min(stop, end) - max(start, tick))
        if remaining > 0:
            if remaining < event.duration or (orphaned and event.tie):
                event = replace(event, duration=remaining, tie=event.tie and not orphaned)
            kept.append(event)
            orphaned = False
        else:
            orphaned = True
        start = stop
    return kept


def moved(mark: int, tick: int, delta: int) -> int:
    """Where a mark lands when time is inserted (delta > 0) or cut (delta < 0) at tick.

    Marks at the very start stay there. A mark inside a cut moves to its start.
    """
    if mark < tick or (delta > 0 and mark == 0):
        return mark
    return mark + delta if delta > 0 else max(tick, mark + delta)


def shift_chords(setting: Setting, tick: int, delta: int) -> None:
    pinned = set(setting.pinned)
    chords: dict[int, str] = {}
    keep: set[int] = set()
    for mark, label in sorted(setting.chords.items()):
        target = moved(mark, tick, delta)
        if target in keep:
            continue  # A pinned chord wins when two points meet.
        if target not in chords or mark in pinned:
            chords[target] = label
        if mark in pinned:
            keep.add(target)
    setting.chords = dict(sorted(chords.items()))
    setting.pinned = sorted(keep)


def shift_marks(project: Project, tick: int, delta: int) -> None:
    """Move phrase and section marks, fermatas and every harmonization's chords."""
    project.phrases = sorted({moved(mark, tick, delta) for mark in project.phrases})
    if project.refrain is not None:
        project.refrain = moved(project.refrain, tick, delta)
    if project.intro_end:
        project.intro_end = moved(project.intro_end, tick, delta)
    # A fermata belongs to its note: it travels with the note and goes when the note goes.
    project.fermatas = {
        mark + delta if mark >= tick else mark: factor
        for mark, factor in project.fermatas.items()
        if delta > 0 or not tick <= mark < tick - delta
    }
    for setting in project.settings.values():
        shift_chords(setting, tick, delta)


def fit_voices(project: Project) -> None:
    """Keep every written harmony voice exactly as long as the melody."""
    length = project.length
    others = project.others
    for setting in project.settings.values():
        setting.voices = {voice: setting.voices.get(voice, []) for voice in others}
        for voice in others:
            track = setting.voices[voice]
            have = sum(event.duration for event in track)
            if not track or have == length:
                continue
            if have > length:
                setting.voices[voice] = cut_time(track, length, have - length)
                continue
            for start, event in zip(event_starts(project.tune), project.tune):
                end = start + event.duration
                if end > have:  # Follow the melody's rhythm over the part that was missing.
                    track.append(Event(end - max(start, have), rest=event.rest))


def trim_marks(project: Project) -> None:
    """Remove marks, fermatas and chord points the score no longer reaches."""
    length = max(1, project.length)
    project.phrases = sorted({0, *(tick for tick in project.phrases if tick < length)})
    if project.intro_end >= length:
        project.intro_end = 0
    if project.refrain is not None and (project.refrain >= length or project.refrain <= project.intro_end):
        project.refrain = None
    attacks = set(event_starts(project.tune))
    project.fermatas = {tick: factor for tick, factor in sorted(project.fermatas.items()) if tick in attacks}
    for setting in project.settings.values():
        setting.chords = {tick: label for tick, label in sorted(setting.chords.items()) if tick < length}
        setting.pinned = sorted(tick for tick in set(setting.pinned) if setting.chords.get(tick))


def extend_chords(project: Project, setting: Setting, covered: int) -> bool:
    """Give a written-out grid suggested points for rhythm entered from `covered` on.

    Once a harmonization has chord points, notes entered afterwards would
    otherwise have none, and the last chord would be stretched across them.
    """
    if not setting.chords:
        return False
    fresh = {tick: label for tick, label in default_chords(project, project.tracks(setting)).items()
             if tick >= covered and tick not in setting.chords}
    if fresh:
        setting.chords = dict(sorted({**setting.chords, **fresh}.items()))
    return bool(fresh)


def unused_name(project: Project, wanted: str) -> str:
    """A harmonization name the project does not have yet."""
    name, number = wanted, 2
    while name in project.settings:
        name, number = f"{wanted} {number}", number + 1
    return name


# ----------------------------------------------------------------- validation

def _integer(value, name: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be a whole number of at least {minimum}.")
    return value


def _validate_events(events, where: str, lockable: bool) -> int:
    if not isinstance(events, list):
        raise ValueError(f"{where} must be a list of events.")
    previous = None
    for e in events:
        if not isinstance(e, Event):
            raise ValueError(f"Invalid event in {where}.")
        _integer(e.duration, "Duration", 1)
        if type(e.rest) is not bool or type(e.tie) is not bool or type(e.locked) is not bool \
                or not isinstance(e.spelling, str):
            raise ValueError(f"Invalid event flags in {where}.")
        if e.pitch is not None and (type(e.pitch) is not int or not 0 <= e.pitch <= 127):
            raise ValueError("MIDI pitches must be whole numbers between 0 and 127.")
        if e.rest and (e.pitch is not None or e.tie or e.spelling or e.locked):
            raise ValueError("A rest cannot carry a pitch, a tie or a lock.")
        if e.spelling and e.pitch is not None:
            degree(e.pitch, "C", "major", e.spelling)
        if e.locked and (not lockable or e.pitch is None):
            raise ValueError("Only a pitched harmony note can be locked.")
        if e.tie and (previous is None or previous.rest or (
            e.pitch is not None and previous.pitch is not None and e.pitch != previous.pitch
        )):
            raise ValueError("Invalid tie.")
        previous = e
    return sum(e.duration for e in events)


def validate_project(project: Project) -> None:
    if not isinstance(project.name, str) or not project.name.strip():
        raise ValueError("Enter a score title.")
    if not isinstance(project.mode, str):
        raise ValueError("Invalid mode.")
    _spelled_scale(project.tonic, project.mode)
    _integer(project.numerator, "Meter numerator", 1)
    if project.denominator not in (1, 2, 4, 8, 16, 32):
        raise ValueError("Unsupported meter denominator.")
    _integer(project.pickup, "Pickup")
    if project.pickup >= project.bar_ticks:
        raise ValueError("The pickup must be shorter than one bar.")
    if type(project.tempo) not in (int, float) or not math.isfinite(project.tempo) or project.tempo <= 0:
        raise ValueError("Tempo must be positive.")
    _integer(project.beat_ticks, "Tempo beat", 1)
    if project.melody not in VOICES:
        raise ValueError("Choose which voice carries the melody.")
    length = _validate_events(project.tune, "the melody", lockable=False)
    limit = max(1, length)
    if not isinstance(project.phrases, list):
        raise ValueError("Phrase starts must be a list.")
    for tick in project.phrases:
        _integer(tick, "Phrase start")
    if not project.phrases or project.phrases[0] != 0 or project.phrases != sorted(set(project.phrases)):
        raise ValueError("Phrase starts must be sorted, unique, and begin at tick 0.")
    if project.phrases[-1] >= limit:
        raise ValueError("A phrase starts beyond the score.")
    if project.refrain is not None:
        _integer(project.refrain, "Refrain start")
        if project.refrain >= limit:
            raise ValueError("The refrain starts beyond the score.")
    _integer(project.intro_end, "Introduction end")
    if project.intro_end >= limit:
        raise ValueError("The introduction must end inside the score.")
    if project.refrain is not None and project.intro_end and project.refrain <= project.intro_end:
        raise ValueError("The refrain must start after the stanza does.")
    if not isinstance(project.fermatas, dict):
        raise ValueError("Fermatas must be an object.")
    for tick, factor in project.fermatas.items():
        _integer(tick, "Fermata position")
        if tick >= limit or type(factor) not in (int, float) or not (
            FERMATA_RANGE[0] - 1e-9 <= factor <= FERMATA_RANGE[1] + 1e-9
        ):
            raise ValueError(f"A fermata must lie inside the score and hold between "
                             f"{FERMATA_RANGE[0]} and {FERMATA_RANGE[1]} times the note.")
    if not isinstance(project.settings, dict) or not project.settings:
        raise ValueError("A score needs at least one harmonization.")
    for name, setting in project.settings.items():
        if not isinstance(setting, Setting) or not isinstance(name, str) or not name.strip() or setting.name != name:
            raise ValueError("Invalid harmonization.")
        if not isinstance(setting.voices, dict) or not set(setting.voices) <= set(project.others):
            raise ValueError(f"{name!r} may only write the voices that do not carry the melody.")
        for voice, events in setting.voices.items():
            if _validate_events(events, f"{name!r}, voice {voice}", lockable=True) not in (0, length):
                raise ValueError(f"{name!r}: voice {voice} is not as long as the melody.")
        if not isinstance(setting.chords, dict) or not isinstance(setting.pinned, list):
            raise ValueError(f"{name!r}: invalid chords.")
        for tick, label in setting.chords.items():
            _integer(tick, "Chord position")
            if tick >= limit or not isinstance(label, str):
                raise ValueError(f"{name!r}: a chord lies beyond the score or has no text.")
        for tick in setting.pinned:
            if type(tick) is not int or not setting.chords.get(tick):
                raise ValueError(f"{name!r}: a pinned chord has no label.")
        if setting.pinned != sorted(set(setting.pinned)):
            raise ValueError(f"{name!r}: pinned chords must be sorted and unique.")
    if project.active not in project.settings:
        raise ValueError("The displayed harmonization does not exist.")
    if not isinstance(project.arrangement, dict):
        raise ValueError("Invalid arrangement settings.")
    if not isinstance(project.clefs, dict) or any(
            voice not in VOICES or clef not in CLEFS for voice, clef in project.clefs.items()):
        raise ValueError("Invalid clef choice.")


# ----------------------------------------------------------------- files

_EVENT_DEFAULTS = (("pitch", None), ("rest", False), ("tie", False), ("spelling", ""), ("locked", False))


def _event_out(event: Event) -> dict:
    data: dict = {"duration": event.duration}
    data.update((key, getattr(event, key)) for key, default in _EVENT_DEFAULTS if getattr(event, key) != default)
    return data


def _ticks(values) -> dict:
    result = {}
    for tick, value in values.items():
        if not isinstance(tick, str) or not re.fullmatch(r"0|[1-9]\d*", tick):
            raise ValueError("Positions must be non-negative tick numbers.")
        result[int(tick)] = value
    return result


def project_to_data(project: Project) -> dict:
    """The project as plain data for the version-2 file."""
    return {
        "name": project.name, "tonic": project.tonic, "mode": project.mode,
        "numerator": project.numerator, "denominator": project.denominator,
        "tempo": project.tempo, "beat_ticks": project.beat_ticks, "pickup": project.pickup,
        "melody": {"voice": project.melody, "events": [_event_out(e) for e in project.tune]},
        "phrases": project.phrases, "refrain": project.refrain, "intro_end": project.intro_end,
        "fermatas": {str(tick): factor for tick, factor in project.fermatas.items()},
        "settings": [{
            "name": setting.name,
            "voices": {voice: [_event_out(e) for e in events] for voice, events in setting.voices.items() if events},
            "chords": {str(tick): label for tick, label in setting.chords.items()},
            "pinned": setting.pinned,
        } for setting in project.settings.values()],
        "active": project.active,
        "arrangement": project.arrangement,
        **({"clefs": project.clefs} if project.clefs else {}),
    }


def _from_v2(data: dict) -> Project:
    melody = data.pop("melody")
    settings = {}
    for item in data.pop("settings"):
        setting = Setting(item["name"],
                          {voice: [Event(**e) for e in events] for voice, events in item["voices"].items()},
                          _ticks(item["chords"]), list(item["pinned"]))
        if setting.name in settings:
            raise ValueError("Two harmonizations share a name.")
        settings[setting.name] = setting
    data["fermatas"] = _ticks(data["fermatas"])
    return Project(melody=melody["voice"], tune=[Event(**e) for e in melody["events"]], settings=settings, **data)


def _upgrade_v1(data: dict) -> tuple[Project, list[str]]:
    """Turn a version-1 project, with its full-copy versions, into layers over one melody."""
    melody = data["melody"]
    entered = {voice: [Event(**e) for e in events] for voice, events in data["tracks"].items()}
    tune = entered[melody]
    others = [voice for voice in VOICES if voice != melody]
    pins = _ticks(data["chords"])

    def rhythm(events):
        return [(e.duration, e.rest, e.tie) for e in events]

    def sound(events):
        return [(e.duration, e.pitch, e.rest, e.tie) for e in events]

    # V1 let users enter any of the four lines first. Preserve the whole
    # source timeline, including partially entered scores with no tune yet.
    def duration(events):
        return sum(e.duration for e in events)

    length = max(duration(track) for track in entered.values())
    padding = length - duration(tune)
    if padding:
        tune.append(Event(padding))

    def layer(name, tracks, chords):
        voices = {}
        for voice in others:
            events = [replace(e) for e in tracks.get(voice, [])]
            given = entered.get(voice, [])
            same_rhythm = rhythm(events) == rhythm(given)
            for i, event in enumerate(events):
                # V1 generated pitches had no spelling. An explicit spelling
                # also identifies a manual edit made directly in a saved copy.
                entered_pitch = same_rhythm and given[i].pitch == event.pitch
                event.locked = event.pitch is not None and (entered_pitch or bool(event.spelling))
            voices[voice] = events
        return Setting(name, voices, dict(chords),
                       sorted(tick for tick, label in chords.items() if label and pins.get(tick) == label))

    def represents(setting):
        for voice in others:
            given = entered.get(voice, [])
            if given and (rhythm(setting.voices[voice]) != rhythm(given) or any(
                    source.pitch is not None and source.pitch != event.pitch
                    for event, source in zip(setting.voices[voice], given))):
                return False
        return all(setting.chords.get(tick) == label for tick, label in pins.items() if label)

    settings: dict[str, Setting] = {}
    outdated = []
    shortened = []
    for name, variant in data["variants"].items():
        tracks = {voice: [Event(**e) for e in events] for voice, events in variant["tracks"].items()}
        settings[name] = layer(name, tracks, _ticks(variant["chords"]))
        if sound(tracks.get(melody, [])) != sound(tune):
            outdated.append(name)
        if any(duration(tracks.get(voice, [])) > length for voice in others):
            shortened.append(name)
    old = data.get("arrangement") or {}
    # The harmonizations the stored arrangement plays; None stood for the entered parts.
    played = [old["intro_variant"]] if "intro_variant" in old and old.get("intro") != "none" else []
    for item in old["stanzas"] if isinstance(old.get("stanzas"), list) else []:
        if isinstance(item, dict):
            played += [item.get("variant")] + ([item["refrain_variant"]] if "refrain_variant" in item else [])
        else:
            played.append(item)
    sounding = any(e.pitch is not None for voice in others for e in entered.get(voice, []))
    parts = None
    written = any(entered.get(voice) for voice in others) or any(pins.values())
    # The entered parts become a harmonization of their own unless a saved version already
    # holds them. They are also kept when the arrangement plays them as they are.
    if not settings or (written and not any(represents(setting) for setting in settings.values())) \
            or (sounding and None in played):
        parts = FIRST_SETTING if not settings else "Entered parts"
        while parts in settings:
            parts += " (source)"
        settings[parts] = layer(parts, entered, pins)

    def named(choice):
        # None now means the melody alone, unless the entered parts became a harmonization.
        if choice is None:
            return parts
        return choice if choice in settings else None

    arrangement: dict = {key: old[key] for key in ("intro", "channels") if key in old}
    # A v1 refrain was a marker only. Its start neither stopped the
    # full-stanza introduction nor counted as an explicit phrase start.
    if data["refrain"] is not None and 0 < data["refrain"] < length:
        if arrangement.get("intro") == "stanza":
            arrangement["intro"] = "stanza_refrain"
        elif arrangement.get("intro") == "last_phrase":
            arrangement["intro"] = "last_score_phrase"
    if "intro_variant" in old:
        arrangement["intro_setting"] = named(old["intro_variant"])
    if isinstance(old.get("stanzas"), list):
        rows = []
        for item in old["stanzas"]:
            if isinstance(item, dict):
                row = {"setting": named(item.get("variant")), "refrains": item.get("refrains", 1)}
                if "refrain_variant" in item:
                    row["refrain_setting"] = named(item["refrain_variant"])
            else:
                row = {"setting": named(item), "refrains": 1}
            rows.append(row)
        arrangement["stanzas"] = rows
    project = Project(
        name=data["name"], tonic=data["tonic"], mode=data["mode"], numerator=data["numerator"],
        denominator=data["denominator"], tempo=data["tempo"], beat_ticks=data["beat_ticks"],
        pickup=data["pickup"], melody=melody, tune=tune, phrases=data["phrases"], refrain=data["refrain"],
        intro_end=data.get("intro_end", 0), fermatas=_ticks(data.get("fermatas", {})),
        settings=settings, active=next(iter(settings)), arrangement=arrangement,
        clefs={"T": "treble8"},  # V1 always displayed tenor in octave treble.
    )
    notes = ["This score was saved by an earlier version. Its harmonizations now share one melody."]
    if padding:
        notes[0] += " The melody ends with an unpitched slot to keep the full length of the other parts."
    if outdated:
        notes.append("The following versions use the current melody in place of their earlier tune. "
                     "Please review " + ", ".join(outdated) + " before exporting.")
    if shortened:
        notes.append("Accompaniment beyond the current score end was trimmed in "
                     + ", ".join(shortened) + ". The original file contains the longer versions.")
    return project, notes


def read_project(path: str | Path) -> tuple[Project, list[str]]:
    """Load a project. The notes say what an upgrade from an older file changed."""
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            obj = json.load(stream)
        if obj.get("format") != FORMAT or obj.get("ppq") != PPQ or obj.get("version") not in (1, SCHEMA_VERSION):
            raise ValueError("Unsupported project format or version.")
        data = obj["project"]
        if not isinstance(data, dict):
            raise ValueError("Invalid project file.")
        if obj["version"] == 1:
            project, notes = _upgrade_v1(data)
        else:
            project, notes = _from_v2(dict(data)), []
        fit_voices(project)
        trim_marks(project)
        validate_project(project)
        return project, notes
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Invalid project file.") from exc


def load_project(path: str | Path) -> Project:
    return read_project(path)[0]


def file_version(path: str | Path) -> int | None:
    """The format version a file on disk was written in, if it can be read."""
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            version = json.load(stream).get("version")
        return version if type(version) is int else None
    except (OSError, ValueError, AttributeError):
        return None


def save_project(project: Project, path: str | Path) -> None:
    validate_project(project)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {"format": FORMAT, "version": SCHEMA_VERSION, "ppq": PPQ, "project": project_to_data(project)}
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=destination.parent, prefix=f".{destination.name}.",
            suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(payload, temporary, ensure_ascii=False, indent=2, allow_nan=False)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
