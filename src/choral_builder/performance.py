"""Assemble the same tick-accurate performance for audition and MIDI export."""

from __future__ import annotations

import os
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .model import PPQ, VOICES, Project, Setting, phrase_starts, sections


GREAT_PEDAL = "Allen R-230 · SAT Great, B Pedal"
SWELL_GREAT_PEDAL = "Allen R-230 · S Swell, AT Great, B Pedal"
PRESETS = {
    GREAT_PEDAL: {"S": 2, "A": 2, "T": 2, "B": 3},
    SWELL_GREAT_PEDAL: {"S": 1, "A": 2, "T": 2, "B": 3},
}
INTRODUCTIONS = {
    "none": "No introduction",
    "written": "Written introduction",
    "stanza": "Whole stanza",
    "first_last": "First and last phrase",
    "last_phrase": "Last phrase",
}
# With a refrain, the v1 choices can cover more music than their v2
# counterparts. Preserve the distinction when reopening an old arrangement.
REFRAIN_INTRODUCTIONS = {
    "stanza_refrain": "Stanza and refrain",
    "last_score_phrase": "Last phrase of score, incl. refrain",
}
VOICE_NAMES = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}
MAX_REFRAINS = 4
# A 61-note manual runs from C2 to C7 and a 32-note pedalboard from C2 to G4.
MANUAL_COMPASS = (36, 96)
PEDAL_COMPASS = (36, 67)


@dataclass(frozen=True)
class Note:
    start: int
    end: int
    pitch: int
    channel: int  # Human-facing MIDI channel, 1 through 16.


@dataclass(frozen=True)
class Performance:
    notes: tuple[Note, ...]
    duration: int
    markers: tuple[tuple[int, str], ...]
    channels: dict[str, int]
    us_per_quarter: int
    numerator: int
    denominator: int
    key_signature: str
    name: str
    metronome_clocks: int = 24
    # (tick, microseconds per quarter) wherever a fermata slows or releases the tempo.
    tempo_changes: tuple[tuple[int, int], ...] = ()

    def seconds_at(self, tick: int) -> float:
        """Elapsed time at a tick, following every tempo change."""
        micros, last, tempo = 0, 0, self.us_per_quarter
        for change, new_tempo in self.tempo_changes:
            if change >= tick:
                break
            micros += (change - last) * tempo
            last, tempo = change, new_tempo
        return (micros + (tick - last) * tempo) / (1_000_000 * PPQ)

    @property
    def seconds(self) -> float:
        return self.seconds_at(self.duration)


def _routing(channels):
    result = dict(PRESETS[GREAT_PEDAL] if channels is None else channels)
    if set(result) != set(VOICES) or any(
        type(value) is not int or not 1 <= value <= 16 for value in result.values()
    ):
        raise ValueError("Each voice needs a MIDI channel from 1 to 16.")
    return result


def _source(project, choice):
    """The four voices to play: a harmonization or its name, ready-made tracks, or None for the melody alone."""
    if choice is None:
        return project.melody_only()
    if isinstance(choice, dict):
        return choice
    if isinstance(choice, str):
        if choice not in project.settings:
            raise ValueError(f"The harmonization “{choice}” is unavailable.")
        choice = project.settings[choice]
    # Reading a sparse setting for playback must not create empty voices.
    return {voice: project.tune if voice == project.melody else choice.voices.get(voice, [])
            for voice in VOICES}


def _notes_for_track(events):
    """Resolve written ties before slicing a phrase out of the score."""
    start = 0
    pending = None  # (start, end, pitch) of the most recent sounding attack
    for event in events:
        end = start + event.duration
        if event.tie and not event.rest and pending and event.pitch in (None, pending[2]):
            pending = pending[0], end, pending[2]
        else:
            if pending is not None:
                yield pending
            pending = None
            if not event.rest and event.pitch is not None:
                pending = start, end, event.pitch
        start = end
    if pending is not None:
        yield pending


def _holds(project):
    """The tick span each fermata stretches, with its factor. A tied note is held whole."""
    spans = []
    events = project.tune
    tick = 0
    for index, event in enumerate(events):
        factor = project.fermatas.get(tick)
        end = tick + event.duration
        if factor:
            for later in events[index + 1:]:
                if not later.tie:
                    break
                end += later.duration
            spans.append((tick, end, float(factor)))
        tick += event.duration
    return spans


def _append_section(notes, held, tracks, channels, first, last, offset, holds=()):
    for voice in VOICES:
        for start, end, pitch in _notes_for_track(tracks.get(voice, [])):
            if start >= last:
                break
            if end > first:
                notes.append(Note(max(first, start) - first + offset,
                                  min(last, end) - first + offset, pitch, channels[voice]))
    for start, end, factor in holds:
        if start < last and end > first:
            held.append((max(first, start) - first + offset, min(last, end) - first + offset, factor))


def _shared_unisons(notes):
    """One key stays down while any routed voice is sustaining it."""
    by_key = defaultdict(list)
    for note in notes:
        by_key[note.channel, note.pitch].append(note)
    combined = []
    for intervals in by_key.values():
        intervals.sort(key=lambda n: n.start)
        current = intervals[0]
        for new in intervals[1:]:
            if new.start < current.end:
                current = Note(current.start, max(current.end, new.end), current.pitch, current.channel)
            else:
                combined.append(current)
                current = new
        combined.append(current)
    return tuple(sorted(combined, key=lambda n: (n.start, n.channel, n.pitch)))


def _midi_key(tonic, mode):
    tonic = tonic.replace("♯", "#").replace("♭", "b")
    minor = mode.lower() == "minor"
    standard = ("Ab Eb Bb F C G D A E B F# C# G# D# A#".split() if minor
                else "Cb Gb Db Ab Eb Bb F C G D A E B F# C#".split())
    if tonic not in standard:
        # SMF encodes at most seven sharps or flats. Use an enharmonic spelling in the file.
        pitch = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
        pitch_class = lambda name: (pitch[name[0]] + name.count("#") - name.count("b")) % 12
        tonic = next(name for name in standard if pitch_class(name) == pitch_class(tonic))
    return tonic + ("m" if minor else "")


def _make_performance(project, notes, duration, markers, channels, held=()):
    if not notes:
        raise ValueError("This selection contains no sounding pitches. Enter pitches or select a harmonization.")
    tempo = round(60_000_000 * PPQ / (project.tempo * project.beat_ticks))
    if not 1 <= tempo <= 0xFFFFFF:
        raise ValueError("This tempo falls outside the Standard MIDI File tempo range.")
    # A fermata is written as a slower tempo over its note, so the notes keep
    # their written lengths in the file.
    changes = {}
    for start, end, factor in sorted(held):
        changes[start] = min(0xFFFFFF, round(tempo * factor))
        changes[end] = tempo
    return Performance(_shared_unisons(notes), duration, tuple(markers), channels, tempo,
                       project.numerator, project.denominator, _midi_key(project.tonic, project.mode),
                       project.name, min(255, max(1, round(24 * project.beat_ticks / PPQ))),
                       tuple(sorted(changes.items())))


def compile_excerpt(project: Project, choice: Setting | str | dict | None = None, start: int = 0,
                    end: int | None = None, channels=None) -> Performance:
    channels = _routing(channels)
    tracks = _source(project, choice)
    length = max((sum(event.duration for event in track) for track in tracks.values()), default=0)
    end = length if end is None else end
    if not 0 <= start < end <= length:
        raise ValueError("Select a nonempty excerpt within the score.")
    notes, held = [], []
    _append_section(notes, held, tracks, channels, start, end, 0, _holds(project))
    return _make_performance(project, notes, end - start, [(0, "Excerpt")], channels, held)


def compile_note(project: Project, voice: str, pitch: int, channels=None) -> Performance:
    """One short note in a voice, for hearing a pitch while it is being chosen."""
    channels = _routing(channels)
    return _make_performance(project, [Note(0, PPQ // 2, pitch, channels[voice])], PPQ // 2,
                             [(0, "Note")], channels)


def compile_audition(project: Project, choice: Setting | str | dict | None, voice: str,
                     tick: int, mode: str) -> Performance | None:
    """Take a short snapshot of the sounding pitches, including held and tied parts.

    Like compile_excerpt, accept a named setting, ready-made tracks (including
    suggestions), or None to hear the melody alone.
    """
    if mode == "off":
        return None
    if mode not in ("note", "chord") or voice not in VOICES:
        raise ValueError("Choose a voice and a note or chord preview.")
    tracks = _source(project, choice)
    channels = _routing(None)
    notes = []
    parts = (voice,) if mode == "note" else VOICES
    for part in parts:
        for start, end, pitch in _notes_for_track(tracks.get(part, ())):
            if start > tick:
                break
            if start <= tick < end:
                notes.append(Note(0, PPQ, pitch, channels[part]))
                break
    if not notes:
        return None
    # Keep feedback short even over a fermata or at a very slow tempo.
    return Performance(_shared_unisons(notes), PPQ, (), channels, 380_000,
                       project.numerator, project.denominator,
                       _midi_key(project.tonic, project.mode), project.name)


def stanza_rows(project: Project, stanzas) -> list[dict]:
    """Each stanza as {'setting', 'refrains', 'refrain_setting'}.

    A bare harmonization name (or None for the melody alone) is the short
    form: that stanza with the refrain, if the score has one, played once.
    """
    has_refrain = sections(project)["refrain"] is not None
    rows = []
    for item in stanzas:
        if isinstance(item, dict):
            setting = item.get("setting")
            refrains = item.get("refrains", 1)
            refrain_setting = item.get("refrain_setting", setting)
        else:
            setting, refrains, refrain_setting = item, 1, item
        if type(refrains) is not int or not 0 <= refrains <= MAX_REFRAINS:
            raise ValueError(f"Play the refrain between 0 and {MAX_REFRAINS} times after a stanza.")
        rows.append({"setting": setting, "refrains": refrains if has_refrain else 0,
                     "refrain_setting": refrain_setting})
    return rows


def introduction_ranges(project: Project, kind: str) -> list[tuple[int, int]]:
    """The tick ranges an introduction plays, in order."""
    if kind not in INTRODUCTIONS and kind not in REFRAIN_INTRODUCTIONS:
        raise ValueError("Choose an introduction from the list.")
    parts = sections(project)
    end = project.length
    stanza = parts["stanza"]
    if kind == "none":
        return []
    if kind == "written":
        if parts["introduction"] is None:
            raise ValueError("This score has no written introduction. Mark where the stanza starts, "
                             "or choose another introduction.")
        return [parts["introduction"]]
    if kind == "stanza":
        return [stanza]
    if kind == "stanza_refrain":
        return [(stanza[0], end)]
    if kind == "last_score_phrase":
        # A section boundary on its own did not start a phrase in v1.
        start = max((tick for tick in project.phrases if stanza[0] <= tick < end), default=stanza[0])
        return [(start, end)]
    starts = phrase_starts(project)
    last = (max(starts), end)
    if kind == "last_phrase":
        return [last]
    later = [tick for tick in starts if tick > stanza[0]]
    first = (stanza[0], later[0] if later else end)
    # With one or two phrases the first and last meet, so play straight through.
    return [(first[0], end)] if first[1] >= last[0] else [first, last]


def compile_arrangement(project: Project, *, intro="none", intro_setting=None,
                        stanzas=(None,), channels=None) -> Performance:
    channels = _routing(channels)
    if not stanzas or len(stanzas) > 99:
        raise ValueError("Choose between 1 and 99 stanzas.")
    if project.length <= 0:
        raise ValueError("Enter a rhythm and pitches before arranging the song.")
    parts = sections(project)
    plan = []  # (marker or None, tick range, harmonization)
    for index, span in enumerate(introduction_ranges(project, intro)):
        plan.append((None if index else "Introduction", span, intro_setting))
    for number, row in enumerate(stanza_rows(project, stanzas), 1):
        plan.append((f"Stanza {number}", parts["stanza"], row["setting"]))
        for time in range(row["refrains"]):
            again = f" {time + 1}" if row["refrains"] > 1 else ""
            plan.append((f"Stanza {number} - Refrain{again}", parts["refrain"], row["refrain_setting"]))
    # A section marker alone must not reattack a held note. In particular, a
    # v1 stanza included its refrain. Keep adjacent spans in the same setting
    # together for note slicing, while retaining each marker in the file.
    spans, markers = [], []
    offset = 0
    for label, (first, last), choice in plan:
        if label:
            markers.append((offset, label))
        if spans and spans[-1][1] == first and spans[-1][2] == choice:
            start, _, _, position = spans[-1]
            spans[-1] = (start, last, choice, position)
        else:
            spans.append((first, last, choice, offset))
        offset += last - first
    notes, held = [], []
    holds = _holds(project)
    for first, last, choice, position in spans:
        _append_section(notes, held, _source(project, choice), channels, first, last, position, holds)
    return _make_performance(project, notes, offset, markers, channels, held)


def compass_misses(performance: Performance) -> int:
    """How many notes the organ has no key for.

    The bass counts as a pedal part when no other voice shares its channel.
    """
    routed = list(performance.channels.values())
    pedal = performance.channels["B"] if routed.count(performance.channels["B"]) == 1 else None
    misses = 0
    for note in performance.notes:
        low, high = PEDAL_COMPASS if note.channel == pedal else MANUAL_COMPASS
        misses += not low <= note.pitch <= high
    return misses


def write_midi(performance: Performance, path: str | Path):
    """Write Type 1 MIDI, preserving final silence and all section boundaries."""
    import mido

    destination = Path(path)
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ, charset="utf-8")
    conductor = midi.add_track("Conductor")
    conductor.append(mido.MetaMessage("time_signature", numerator=performance.numerator,
                                      denominator=performance.denominator,
                                      clocks_per_click=performance.metronome_clocks))
    conductor.append(mido.MetaMessage("key_signature", key=performance.key_signature))
    changes = dict(performance.tempo_changes)
    changes.setdefault(0, performance.us_per_quarter)
    timeline = [(tick, 0, mido.MetaMessage("set_tempo", tempo=tempo)) for tick, tempo in changes.items()
                if tick < performance.duration or tick == 0]
    timeline += [(tick, 1, mido.MetaMessage("marker", text=label)) for tick, label in performance.markers]
    previous = 0
    for tick, _, message in sorted(timeline, key=lambda item: item[:2]):
        message.time = tick - previous
        conductor.append(message)
        previous = tick
    conductor.append(mido.MetaMessage("end_of_track", time=performance.duration - previous))
    per_channel = defaultdict(list)
    for note in performance.notes:
        per_channel[note.channel].extend(((note.start, 1, note.pitch), (note.end, 0, note.pitch)))
    for channel in sorted(set(performance.channels.values())):
        voices = [VOICE_NAMES[v] for v in VOICES if performance.channels[v] == channel]
        track = midi.add_track(" / ".join(voices))
        previous = 0
        for tick, attack, pitch in sorted(per_channel[channel]):
            track.append(mido.Message("note_on" if attack else "note_off", channel=channel - 1,
                                      note=pitch, velocity=78 if attack else 0, time=tick - previous))
            previous = tick
        track.append(mido.MetaMessage("end_of_track", time=performance.duration - previous))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".mid", delete=False) as stream:
            temporary = Path(stream.name)
            midi.save(file=stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
