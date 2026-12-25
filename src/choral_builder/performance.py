"""Assemble the same tick-accurate performance for audition and MIDI export."""

from __future__ import annotations

import os
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .model import PPQ, VOICES, Project, Variant


GREAT_PEDAL = "Allen R-230 · SAT Great, B Pedal"
SWELL_GREAT_PEDAL = "Allen R-230 · S Swell, AT Great, B Pedal"
PRESETS = {
    GREAT_PEDAL: {"S": 2, "A": 2, "T": 2, "B": 3},
    SWELL_GREAT_PEDAL: {"S": 1, "A": 2, "T": 2, "B": 3},
}
INTRODUCTIONS = {
    "none": "No introduction",
    "stanza": "Full stanza introduction",
    "last_phrase": "Last phrase introduction",
}
VOICE_NAMES = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}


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

    @property
    def seconds(self) -> float:
        return self.duration * self.us_per_quarter / (1_000_000 * PPQ)


def _routing(channels):
    result = dict(PRESETS[GREAT_PEDAL] if channels is None else channels)
    if set(result) != set(VOICES) or any(
        type(value) is not int or not 1 <= value <= 16 for value in result.values()
    ):
        raise ValueError("Each voice needs a MIDI channel from 1 to 16.")
    return result


def _source(project, variant, required_revision=None):
    if isinstance(variant, str):
        if variant not in project.variants:
            raise ValueError(f"The saved harmonization “{variant}” is unavailable.")
        variant = project.variants[variant]
    if variant is None:
        return project.tracks
    if required_revision is not None and variant.source != required_revision:
        raise ValueError(
            f"“{variant.name}” belongs to an earlier score revision. "
            "Generate or select a harmonization for the current score."
        )
    return variant.tracks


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


def _append_section(notes, tracks, channels, first, last, offset):
    for voice in VOICES:
        for start, end, pitch in _notes_for_track(tracks[voice]):
            if start >= last:
                break
            if end > first:
                notes.append(Note(max(first, start) - first + offset,
                                  min(last, end) - first + offset, pitch, channels[voice]))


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


def _make_performance(project, notes, duration, markers, channels):
    if not notes:
        raise ValueError("This selection contains no sounding pitches. Enter pitches or select a harmonization.")
    tempo = round(60_000_000 * PPQ / (project.tempo * project.beat_ticks))
    if not 1 <= tempo <= 0xFFFFFF:
        raise ValueError("This tempo falls outside the Standard MIDI File tempo range.")
    return Performance(_shared_unisons(notes), duration, tuple(markers), channels, tempo,
                       project.numerator, project.denominator, _midi_key(project.tonic, project.mode),
                       project.name, min(255, max(1, round(24 * project.beat_ticks / PPQ))))


def compile_excerpt(project: Project, variant: Variant | None = None, start: int = 0,
                    end: int | None = None, channels=None) -> Performance:
    channels = _routing(channels)
    tracks = _source(project, variant)
    length = max((sum(event.duration for event in track) for track in tracks.values()), default=0)
    end = length if end is None else end
    if not 0 <= start < end <= length:
        raise ValueError("Select a nonempty excerpt within the score.")
    notes = []
    _append_section(notes, tracks, channels, start, end, 0)
    return _make_performance(project, notes, end - start, [(0, "Excerpt")], channels)


def compile_audition(project: Project, variant: Variant | None, voice: str, tick: int,
                     mode: str) -> Performance | None:
    """Take a short snapshot of the pitches sounding at one score position."""
    if mode == "off":
        return None
    if mode not in ("note", "chord") or voice not in VOICES:
        raise ValueError("Choose a voice and a note or chord preview.")
    tracks = _source(project, variant)
    channels = _routing(None)
    notes = []
    parts = (voice,) if mode == "note" else VOICES
    for part in parts:
        for start, end, pitch in _notes_for_track(tracks[part]):
            if start > tick:
                break
            if start <= tick < end:
                notes.append(Note(0, PPQ, pitch, channels[part]))
                break
    if not notes:
        return None
    # One synthetic beat lasts 380 ms, independent of tempo or written duration.
    return Performance(_shared_unisons(notes), PPQ, (), channels, 380_000,
                       project.numerator, project.denominator,
                       _midi_key(project.tonic, project.mode), project.name)


def compile_arrangement(project: Project, *, intro="none", intro_variant=None,
                        stanzas=(None,), channels=None) -> Performance:
    channels = _routing(channels)
    if not stanzas or len(stanzas) > 99:
        raise ValueError("Choose between 1 and 99 stanzas.")
    if intro not in INTRODUCTIONS:
        raise ValueError("Choose an introduction from the list.")
    end = project.length
    if end <= 0:
        raise ValueError("Enter a rhythm and pitches before arranging the song.")
    sections = []
    if intro != "none":
        start = max((tick for tick in project.phrases if 0 <= tick < end), default=0) if intro == "last_phrase" else 0
        sections.append(("Introduction", start, intro_variant))
    sections.extend((f"Stanza {number}", 0, choice) for number, choice in enumerate(stanzas, 1))
    notes = []
    markers = []
    offset = 0
    fingerprint = project.fingerprint()
    for label, start, choice in sections:
        tracks = _source(project, choice, fingerprint)
        markers.append((offset, label))
        if project.refrain is not None and start <= project.refrain < end:
            markers.append((offset + project.refrain - start, f"{label} - Refrain"))
        _append_section(notes, tracks, channels, start, end, offset)
        offset += end - start
    return _make_performance(project, notes, offset, markers, channels)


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
    conductor.append(mido.MetaMessage("set_tempo", tempo=performance.us_per_quarter))
    previous = 0
    for tick, label in sorted(performance.markers, key=lambda item: item[0]):
        conductor.append(mido.MetaMessage("marker", text=label, time=tick - previous))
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
