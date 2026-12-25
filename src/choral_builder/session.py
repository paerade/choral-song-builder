"""Editing a score: every change goes through here, and each one can be undone.

The editor and the window ask the session for a change and then show what the
project holds. A change that cannot be made raises Refused with the reason.
A suggestion from the harmonizer waits as a proposal: nothing in the score
changes until it is accepted, and rejecting it leaves no trace.
"""
from __future__ import annotations

from bisect import bisect_right
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace

from .audit import _Score
from .harmony import Problem, Result, next_alternative, nth
from .labels import fits, settle, sounding, stray
from .model import (
    CLEFS, FERMATA_RANGE, VOICES, Event, Project, Setting, chord_reach, cut_time, default_chords,
    event_starts, extend_chords, fit_voices, location, mend_ties, open_time, phrase_starts,
    shift_marks, span_of, trim_marks, validate_project,
)
from .pitch import shifted_pitch
from .theory import UNKNOWN, VOICE_NAMES, chord_tones, triads


UNDO_LIMIT = 120
PENDING = "Accept or reject the suggestion first."
# What an undo step restores. Title, key, meter and tempo are not edited here.
_STATE = ("melody", "tune", "phrases", "refrain", "intro_end", "fermatas", "settings", "active", "arrangement",
          "clefs")
KINDS = {
    "generate": "Generate SATB",
    "progression": "Alternate progression",
    "voicing": "Alternate voicing",
    "gaps": "Harmonize gaps",
}


class Refused(Exception):
    """A change the score cannot take, worded for the user."""


@dataclass
class Task:
    """A search to run. It holds copies, so it can be worked on away from the score."""
    kind: str                      # generate, progression, voicing, gaps or chord
    title: str
    problem: Problem
    progressions: bool             # whether alternatives differ in their chords or only in their notes
    setting: str                   # the harmonization it was made for
    revision: int                  # the state of the score it was made from
    tracks: dict                   # the four voices as the score holds them
    chords: dict                   # the labels as the score holds them
    rank: int | None = None        # None asks for the setting ranked after the one in the score
    fallback: Problem | None = None  # a wider problem to try if the first has no answer
    pinned: list | None = None     # the pins to store with the answer, when the task changes them
    wanted: dict | None = None     # the chord points to store if no notes can be found for them
    stepped: bool = False          # asked for with Next or Previous


@dataclass
class Proposal:
    """A suggested state of the displayed harmonization."""
    kind: str
    title: str
    voices: dict[str, list[Event]]
    chords: dict[int, str]
    pinned: list[int]
    rank: int
    task: Task
    notes_changed: int
    chords_changed: int

    @property
    def changes(self) -> int:
        return self.notes_changed + self.chords_changed


def solve(task: Task) -> Result:
    """Run the search a task describes. It can take a while, so the window runs it off the main thread."""
    def run(problem):
        if task.rank is None:
            return next_alternative(problem, task.tracks, task.chords, progressions=task.progressions)
        return nth(problem, task.rank, progressions=task.progressions)

    try:
        return run(task.problem)
    except ValueError:
        if task.fallback is None:
            raise
        task.problem, task.fallback = task.fallback, None
        return run(task.problem)


def _head(track: list[Event], index: int) -> Event:
    """The note that starts the tied group events[index] belongs to."""
    while index > 0 and track[index].tie:
        index -= 1
    return track[index]


def _rename_in_arrangement(arrangement: dict, old: str, new: str) -> None:
    if arrangement.get("intro_setting") == old:
        arrangement["intro_setting"] = new
    rows = arrangement.get("stanzas")
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict):
            for key in ("setting", "refrain_setting"):
                if row.get(key) == old:
                    row[key] = new


class Session:
    def __init__(self, project: Project):
        self.project = project
        self.proposal: Proposal | None = None
        # Where the editor's cursor is. It travels with undo, so an undone edit is shown.
        self.selection: tuple[str, int] = (project.melody, 0)
        self.revision = 0
        self._past: list = []
        self._future: list = []
        self._last_group = None
        fit_voices(project)

    # ------------------------------------------------------------- undo

    def _capture(self) -> dict:
        return {name: deepcopy(getattr(self.project, name)) for name in _STATE}

    def _restore(self, state: dict) -> None:
        for name, value in state.items():
            setattr(self.project, name, deepcopy(value))

    @contextmanager
    def _edit(self, group=None):
        """Validate each change, retaining one undo snapshot per continuous gesture."""
        if self.proposal is not None:
            raise Refused(PENDING)
        project = self.project
        before, selection = self._capture(), self.selection
        reach = {name: chord_reach(project.tracks(setting), project.melody)
                 for name, setting in project.settings.items()}
        try:
            yield
            self._tidy(reach)
            validate_project(project)
        except Refused:
            self._restore(before)
            raise
        except ValueError as error:
            self._restore(before)
            raise Refused(str(error)) from error
        except Exception:
            self._restore(before)
            raise
        if self._capture() != before:
            if group is None or group != self._last_group or not self._past:
                self._past.append((before, selection))
                del self._past[:-UNDO_LIMIT]
            self._last_group = group
            self._future.clear()
            self.revision += 1

    def _tidy(self, reach: dict) -> None:
        """Restore what every edit must leave true: lengths, ties, marks and labels."""
        project = self.project
        mend_ties(project.tune)
        fit_voices(project)
        for setting in project.settings.values():
            for track in setting.voices.values():
                mend_ties(track)
        trim_marks(project)
        for name, setting in project.settings.items():
            # A harmonization made or renamed by this edit has nothing new to cover.
            covered = reach.get(name, chord_reach(project.tracks(setting), project.melody))
            extend_chords(project, setting, covered)
            setting.chords = settle(project, project.tracks(setting), setting.chords, setting.pinned)

    @property
    def can_undo(self) -> bool:
        return bool(self._past) and self.proposal is None

    @property
    def can_redo(self) -> bool:
        return bool(self._future) and self.proposal is None

    def _step(self, source: list, target: list) -> bool:
        if self.proposal is not None:
            raise Refused(PENDING)
        if not source:
            return False
        state, selection = source.pop()
        self._last_group = None
        target.append((self._capture(), self.selection))
        self._restore(state)
        self.selection = selection
        self.revision += 1
        return True

    def undo(self) -> bool:
        return self._step(self._past, self._future)

    def redo(self) -> bool:
        return self._step(self._future, self._past)

    # ------------------------------------------------------------- reading

    def track(self, voice: str) -> list[Event]:
        return self.project.tracks()[voice]

    def _written(self, voice: str) -> list[Event]:
        track = self.track(voice)
        if not track:
            if voice == self.project.melody:
                raise Refused("Enter the melody's rhythm first.")
            raise Refused(f"{VOICE_NAMES[voice]} has no notes in this harmonization yet. "
                          "Generate SATB writes them, or copy a rhythm to this voice.")
        return track

    def _event(self, voice: str, index: int) -> tuple[list[Event], Event]:
        track = self._written(voice)
        if not 0 <= index < len(track):
            raise Refused("Select a slot first.")
        return track, track[index]

    def _all_tracks(self):
        yield self.project.tune
        for setting in self.project.settings.values():
            yield from (track for track in setting.voices.values() if track)

    def harmonized(self) -> int:
        """How many harmonizations hold notes of their own."""
        return sum(any(event.pitch is not None for track in setting.voices.values() for event in track)
                   for setting in self.project.settings.values())

    def has_gaps(self) -> bool:
        """Whether the displayed harmonization has a voice or a note still to be written."""
        voices = self.project.setting.voices
        return any(not voices.get(voice) or any(not event.rest and event.pitch is None for event in voices[voice])
                   for voice in self.project.others)

    # ------------------------------------------------------------- rhythm

    def append(self, duration: int, rest: bool = False) -> int:
        """Add a slot to the end of the melody. Written harmony voices grow with it."""
        with self._edit():
            self.project.tune.append(Event(duration, rest=rest))
        return len(self.project.tune) - 1

    def insert(self, voice: str, index: int, duration: int, rest: bool = False) -> None:
        """Put a new slot in front of a slot. Every voice of every harmonization makes the same room."""
        with self._edit():
            track, event = self._event(voice, index)
            tick = span_of(track, index)[0]
            for other in self._all_tracks():
                if other is not track:
                    open_time(other, tick, duration, rest)
            event.tie = False  # A note tied across this point starts afresh after the new slot.
            track.insert(index, Event(duration, rest=rest))
            shift_marks(self.project, tick, duration)

    def delete(self, voice: str, index: int) -> None:
        """Remove a slot and the time it takes, in every voice of every harmonization."""
        with self._edit():
            track, event = self._event(voice, index)
            tick, duration = span_of(track, index)[0], event.duration
            project = self.project
            project.tune = cut_time(project.tune, tick, duration)
            for setting in project.settings.values():
                setting.voices = {name: cut_time(other, tick, duration) for name, other in setting.voices.items()}
            shift_marks(project, tick, -duration)

    def split(self, voice: str, index: int, first: int) -> None:
        with self._edit():
            track, event = self._event(voice, index)
            if not 0 < first < event.duration:
                raise Refused("Choose a split inside the slot.")
            track.insert(index + 1, replace(event, duration=event.duration - first, tie=False))
            event.duration = first

    def merge_conflict(self, voice: str, index: int) -> bool:
        """Whether two slots hold different material, so that merging has to pick one."""
        track = self.track(voice)
        if not 0 <= index < len(track) - 1:
            return False
        event, following = track[index], track[index + 1]
        return event.rest != following.rest or (
            event.pitch is not None and following.pitch is not None and event.pitch != following.pitch)

    def merge(self, voice: str, index: int, keep: str | None = None) -> None:
        """Join a slot with the next. `keep` is "first" or "second" when they differ."""
        with self._edit():
            track, event = self._event(voice, index)
            if index + 1 >= len(track):
                raise Refused("Select the first of two adjacent slots to merge.")
            following = track[index + 1]
            if keep is None:
                keep = "second" if event.pitch is None and following.pitch is not None and not event.rest else "first"
            kept = following if keep == "second" else event
            merged = replace(kept, duration=event.duration + following.duration)
            merged.tie = event.tie and not merged.rest and (event.pitch is None or merged.pitch == event.pitch)
            track[index:index + 2] = [merged]

    def tie(self, voice: str, index: int) -> None:
        """Tie a slot to the one before it, or untie it. A tied slot takes the earlier pitch."""
        with self._edit():
            track, event = self._event(voice, index)
            if index == 0 or event.rest or track[index - 1].rest:
                raise Refused("To tie, select the later of two adjacent sounding slots.")
            event.tie = not event.tie

    def toggle_rest(self, voice: str, index: int) -> None:
        with self._edit():
            _, event = self._event(voice, index)
            event.rest = not event.rest
            event.tie = False
            event.pitch, event.spelling, event.locked = None, "", False

    def copy_rhythm(self, source: str, targets) -> None:
        """Give other voices the rhythm of one voice. Pitches at matching attacks are kept."""
        with self._edit():
            pattern = self._written(source)
            project = self.project
            for voice in targets:
                if voice == source or voice not in VOICES:
                    continue
                old = project.tracks()[voice]
                attacks = {start: event for start, event in zip(event_starts(old), old)
                           if not event.rest and not event.tie}
                fresh = []
                for start, event in zip(event_starts(pattern), pattern):
                    kept = attacks.get(start) if not event.rest and not event.tie else None
                    fresh.append(Event(event.duration, kept.pitch if kept else None, event.rest, event.tie,
                                       kept.spelling if kept else "", bool(kept and kept.locked)))
                mend_ties(fresh)
                if voice == project.melody:
                    project.tune = fresh
                else:
                    project.setting.voices[voice] = fresh

    def move_melody(self, voice: str) -> None:
        """Have another voice carry the melody. The notes written around it no longer apply and go."""
        with self._edit():
            project = self.project
            if voice not in VOICES:
                raise Refused("Choose soprano, alto, tenor or bass.")
            if voice == project.melody:
                return
            project.melody = voice
            for setting in project.settings.values():
                setting.voices = {}
                setting.chords = {tick: (label if tick in setting.pinned else "")
                                  for tick, label in setting.chords.items()}

    # ------------------------------------------------------------- pitches

    def set_pitch(self, voice: str, index: int, pitch: int, spelling: str = "", *, group=None) -> None:
        """Give a slot its pitch. In a harmony voice the note is then locked: the harmonizer keeps it."""
        with self._edit(None if group is None else (group, self.project.active, voice, index)):
            track, event = self._event(voice, index)
            if event.rest or event.tie:
                raise Refused("Select a new attack. Rests remain silent and ties take the preceding pitch.")
            project = self.project
            event.pitch, event.spelling = pitch, spelling
            event.locked = voice != project.melody
            if event.locked:
                mend_ties(track)
                setting = project.setting
                tick = span_of(track, index)[0]
                label = stray(project, project.tracks(setting), setting.chords, tick)
                if label:
                    setting.chords = dict(sorted({**setting.chords, tick: label}.items()))

    def head_index(self, voice: str, index: int) -> int:
        """The slot that starts the tied group a slot belongs to."""
        track = self.track(voice)
        while 0 < index < len(track) and track[index].tie:
            index -= 1
        return index

    def nudge(self, voice: str, index: int, direction: int, chromatic: bool = False) -> int:
        """Move a note one step of the key up or down, or one semitone. Returns the new pitch."""
        return self.transpose(voice, index, "half" if chromatic else "scale", direction)

    def transpose(self, voice: str, index: int, unit: str, steps: int, *, group=None) -> int:
        """Adjust the attack of a sounding note using the same rules as direct entry."""
        if self.proposal is not None:
            raise Refused(PENDING)
        track, _ = self._event(voice, index)
        index = self.head_index(voice, index)
        head = track[index]
        if head.rest or head.pitch is None:
            raise Refused("Select a pitched note. Rests and empty slots stay silent.")
        if not steps:
            return head.pitch
        try:
            pitch, spelling = shifted_pitch(self.project, head.pitch, unit, steps, head.spelling)
        except ValueError as error:
            raise Refused(str(error)) from error
        self.set_pitch(voice, index, pitch, spelling, group=group)
        return pitch

    def set_clef(self, voice: str, clef: str) -> None:
        """Choose the clef a voice is shown in. The pitches stay as they are."""
        with self._edit():
            if voice not in VOICES or clef not in CLEFS:
                raise Refused("Choose a treble or bass clef for one of the four voices.")
            project = self.project
            clefs = {**project.clefs, voice: clef}
            if project.clef(voice) == clef and voice not in project.clefs:
                return
            if clef == ("bass" if voice in ("T", "B") else "treble"):
                del clefs[voice]   # The usual clef needs no entry.
            project.clefs = clefs

    def clear_pitch(self, voice: str, index: int) -> None:
        """Take the pitch off a note, leaving a gap for the harmonizer or the user to fill."""
        with self._edit():
            track, _ = self._event(voice, index)
            head = _head(track, index)
            if head.rest:
                raise Refused("A rest has no pitch to clear.")
            head.pitch, head.spelling, head.locked = None, "", False

    def toggle_lock(self, voice: str, index: int) -> bool:
        """Lock a harmony note so the harmonizer keeps it, or release it. Returns the new state."""
        with self._edit():
            if voice == self.project.melody:
                raise Refused("The melody is always kept as written. Locks are for the notes of a harmonization.")
            track, _ = self._event(voice, index)
            head = _head(track, index)
            if head.rest or head.pitch is None:
                raise Refused("Only a note with a pitch can be locked.")
            head.locked = not head.locked
        return head.locked

    # ------------------------------------------------------------- marks

    def _inside(self, tick: int) -> None:
        if not self.project.length:
            raise Refused("Enter a rhythm before adding markers.")
        if not 0 <= tick < self.project.length:
            raise Refused("Choose a position inside the score.")

    def toggle_phrase(self, tick: int) -> None:
        with self._edit():
            self._inside(tick)
            if tick == 0:
                raise Refused("The first phrase always begins at the start of the score.")
            self.project.phrases = sorted(set(self.project.phrases) ^ {tick})

    def toggle_refrain(self, tick: int) -> None:
        with self._edit():
            self._inside(tick)
            project = self.project
            if project.refrain != tick and tick <= project.intro_end:
                raise Refused("The refrain has to start after the stanza does.")
            project.refrain = None if project.refrain == tick else tick

    def toggle_stanza_start(self, tick: int) -> None:
        with self._edit():
            self._inside(tick)
            project = self.project
            if tick == 0:
                raise Refused("Select the first note of the stanza. Everything before it becomes the introduction.")
            if project.intro_end != tick and project.refrain is not None and project.refrain <= tick:
                raise Refused("The stanza has to start before the refrain does.")
            project.intro_end = 0 if project.intro_end == tick else tick

    def toggle_fermata(self, tick: int, factor: float) -> None:
        with self._edit():
            self._inside(tick)
            project = self.project
            if tick not in event_starts(project.tune):
                raise Refused("A fermata sits on a melody note or rest. Select the position where one starts.")
            factor = round(float(factor), 1)
            if not FERMATA_RANGE[0] <= factor <= FERMATA_RANGE[1]:
                raise Refused(f"A fermata holds between {FERMATA_RANGE[0]} and {FERMATA_RANGE[1]} times the note.")
            if project.fermatas.get(tick) == factor:
                del project.fermatas[tick]
            else:
                project.fermatas[tick] = factor

    # ------------------------------------------------------------- chords

    def _grid(self, setting: Setting) -> dict[int, str]:
        """The harmonization's change points, written out."""
        if setting.chords:
            return dict(setting.chords)
        return default_chords(self.project, self.project.tracks(setting))

    def _table(self) -> dict:
        try:
            return triads(self.project)
        except ValueError as error:
            raise Refused(str(error)) from error

    def store_chords(self, chords: dict[int, str], pinned) -> None:
        """Set the displayed harmonization's change points and pins, leaving its notes alone."""
        with self._edit():
            setting = self.project.setting
            setting.chords = dict(sorted(chords.items()))
            setting.pinned = sorted(tick for tick in set(pinned) if setting.chords.get(tick))

    def set_chord(self, tick: int, label: str) -> Task | None:
        """Pin a chord at a position, or release the pin there with an empty label.

        If notes of the harmonization would then disagree with the chord, nothing
        is changed yet: the returned task finds notes that fit, to be offered as
        a suggestion together with the chord. Otherwise the chord is stored and
        the answer is None.
        """
        if self.proposal is not None:
            raise Refused(PENDING)
        self._inside(tick)
        project, setting = self.project, self.project.setting
        if label and label not in self._table():
            raise Refused(f"{label} is not a triad of this key.")
        chords, pinned = self._grid(setting), set(setting.pinned)
        if label:
            chords[tick] = label
            pinned.add(tick)
        else:
            chords.setdefault(tick, "")
            pinned.discard(tick)
        chords = dict(sorted(chords.items()))
        task = self._revoice(chords, sorted(pinned), tick,
                             f"{label} at {location(project, tick)}", chords) if label else None
        if task is None:
            self.store_chords(chords, pinned)
        return task

    def remove_chord(self, tick: int) -> Task | None:
        """Take a change point away, so the chord before it carries on. Answers as set_chord does."""
        if self.proposal is not None:
            raise Refused(PENDING)
        self._inside(tick)
        project, setting = self.project, self.project.setting
        if tick == 0:
            raise Refused("The first chord starts at the beginning. Choose Auto chord to release its pin.")
        chords = self._grid(setting)
        if tick not in chords:
            raise Refused("There is no chord change at this position.")
        del chords[tick]
        pinned = [point for point in setting.pinned if point != tick]
        task = self._revoice(chords, pinned, tick, f"No chord change at {location(project, tick)}", None)
        if task is None:
            self.store_chords(chords, pinned)
        return task

    def suggest_grid(self) -> None:
        """Return to the suggested change points, keeping every pinned chord."""
        with self._edit():
            self._inside(0)
            project, setting = self.project, self.project.setting
            grid = default_chords(project, project.tracks(setting))
            chords = {tick: setting.chords.get(tick, "") for tick in grid}
            chords.update({tick: setting.chords[tick] for tick in setting.pinned})
            setting.chords = dict(sorted(chords.items()))

    def _revoice(self, chords: dict, pinned: list, tick: int, title: str, wanted: dict | None) -> Task | None:
        """The task that fits the notes from `tick` to the next change point to new labels, if they need it."""
        project, setting = self.project, self.project.setting
        tracks = project.tracks(setting)
        points = sorted(chords)
        at = bisect_right(points, tick)
        end = points[at] if at < len(points) else project.length
        score = _Score(project, tracks, chords)
        label = score.label(tick)
        tones = chord_tones(project, label) if label and label != UNKNOWN else None
        if tones is None:
            return None
        movable = []
        for voice in project.others:
            track = setting.voices.get(voice) or []
            for start, event in zip(event_starts(track), track):
                if tick <= start < end and not event.rest and not event.tie \
                        and event.pitch is not None and not event.locked:
                    movable.append(score.at(VOICES.index(voice), start))
        movable = [note for note in movable if note is not None]
        if not movable:
            return None
        misfit = any(note.pitch % 12 not in tones and not score.passing(note) for note in movable)
        notes = sounding(score, tick)
        if not misfit and notes and len(notes) >= 3:
            misfit = not fits(score, label, tick, notes, at_point=tick in chords)
        if not misfit:
            return None
        before = points[max(0, at - 2)] if tick in chords else points[max(0, at - 1)]
        wider = (min(before, tick), points[at + 1] if at + 1 < len(points) else project.length)
        fallback = self._problem("chord", chords, wider) if wider != (tick, end) else None
        return Task("chord", title, self._problem("chord", chords, (tick, end)), False, project.active,
                    self.revision, deepcopy(tracks), dict(setting.chords), 0, fallback, list(pinned), wanted)

    # ------------------------------------------------------------- harmonizations

    def _name(self, name: str) -> str:
        name = (name or "").strip()
        if not name:
            raise Refused("Give the harmonization a name.")
        return name

    def select(self, name: str) -> None:
        """Show another harmonization. This is a change of view, not of the score."""
        if self.proposal is not None:
            raise Refused(PENDING)
        if name not in self.project.settings:
            raise Refused(f"There is no harmonization called “{name}”.")
        self._last_group = None
        self.project.active = name

    def add_setting(self, name: str, copy: bool = True) -> None:
        """Start a new harmonization, from a copy of the displayed one or from the melody alone."""
        with self._edit():
            project = self.project
            name = self._name(name)
            if name in project.settings:
                raise Refused("Another harmonization already has that name.")
            fresh = deepcopy(project.setting) if copy else Setting(name)
            fresh.name = name
            project.settings[name] = fresh
            project.active = name

    def rename_setting(self, name: str) -> None:
        with self._edit():
            project = self.project
            name, old = self._name(name), project.active
            if name == old:
                return
            if name in project.settings:
                raise Refused("Another harmonization already has that name.")
            project.settings = {(name if key == old else key): setting for key, setting in project.settings.items()}
            project.settings[name].name = name
            project.active = name
            _rename_in_arrangement(project.arrangement, old, name)

    def delete_setting(self) -> None:
        with self._edit():
            project = self.project
            names = list(project.settings)
            if len(names) == 1:
                raise Refused("A score keeps at least one harmonization.")
            at = names.index(project.active)
            del project.settings[project.active]
            project.active = names[at - 1] if at else names[1]

    # ------------------------------------------------------------- suggestions

    def _problem(self, kind: str, chords: dict | None = None, window: tuple[int, int] | None = None) -> Problem:
        """What the search is given: which notes it must keep and which chords are settled."""
        project, setting = self.project, self.project.setting
        table = self._table()
        tracks = {project.melody: deepcopy(project.tune)}
        for voice in project.others:
            events = deepcopy(setting.voices.get(voice) or [])
            keep = True
            for start, event in zip(event_starts(events), events):
                if event.rest:
                    continue
                if not event.tie:  # A tied note goes the way of the note it continues.
                    if kind == "gaps":
                        keep = True
                    elif kind == "chord":
                        keep = event.locked or window is None or not window[0] <= start < window[1]
                    else:
                        keep = event.locked
                if event.pitch is None:
                    continue
                if keep:
                    event.locked = True
                else:
                    event.pitch, event.spelling, event.locked = None, "", False
            tracks[voice] = events

        def complete(start: int, end: int) -> bool:
            """Every voice is written from start to end, with a pitch on every note."""
            for voice in VOICES:
                if not tracks[voice]:
                    return False
                for begin, event in zip(event_starts(tracks[voice]), tracks[voice]):
                    if begin < end and begin + event.duration > start and not event.rest and event.pitch is None:
                        return False
            return True

        source = setting.chords if chords is None else chords
        points = sorted(source)
        pins = set(setting.pinned)
        free = kind in ("generate", "progression")
        labels, written = {}, set()
        for index, tick in enumerate(points):
            label = source[tick]
            end = points[index + 1] if index + 1 < len(points) else project.length
            if free and tick not in pins:
                labels[tick] = ""       # Chosen afresh.
            elif not label or label == UNKNOWN:
                labels[tick] = ""
            elif label in table:
                labels[tick] = label
            elif complete(tick, end):
                labels[tick] = label    # An inversion or a seventh chord written by hand stays as it is.
                written.add(tick)
            else:
                # A pin that cannot be voiced is reported by the search; any other label is chosen afresh.
                labels[tick] = label if tick in pins and chords is None else ""
        return Problem(project.tonic, project.mode, project.numerator, project.denominator, project.pickup,
                       project.melody, tracks, labels, phrase_starts(project), frozenset(written))

    def task(self, kind: str) -> Task:
        """The search behind one of the harmonizer's buttons, for the displayed harmonization."""
        if self.proposal is not None:
            raise Refused(PENDING)
        if kind not in KINDS:
            raise Refused("Unknown request.")
        project, setting = self.project, self.project.setting
        if not project.tune:
            raise Refused("Enter the melody rhythm and pitches before generating a harmonization.")
        if kind == "voicing" and not any(setting.chords.values()):
            raise Refused("An alternate voicing keeps the chords of a harmonization. Generate SATB first.")
        if kind == "gaps" and not self.has_gaps():
            raise Refused("Every note of this harmonization has a pitch. There are no gaps to fill.")
        problem = self._problem(kind)
        progressions = kind in ("generate", "progression") or (
            kind == "gaps" and (not problem.chords or not all(problem.chords.values())))
        rank = None if kind in ("progression", "voicing") else 0
        return Task(kind, KINDS[kind], problem, progressions, project.active, self.revision,
                    deepcopy(project.tracks()), dict(setting.chords), rank)

    def offer(self, task: Task, result: Result) -> Proposal:
        """Hold a search result as the pending suggestion."""
        project = self.project
        if task.revision != self.revision or task.setting != project.active:
            raise Refused("The score changed while this suggestion was worked out. Ask for it again.")
        setting = project.setting
        voices, notes_changed = {}, 0
        for voice in project.others:
            standing = setting.voices.get(voice) or []
            events = [replace(event, locked=False) for event in result.tracks[voice]]
            matched = len(standing) == len(events)
            for index, event in enumerate(events):
                old = standing[index] if matched else None
                if old is not None:
                    event.locked = old.locked
                    if event.pitch == old.pitch:
                        event.spelling = old.spelling
                if not event.rest and not event.tie and (old is None or old.pitch != event.pitch):
                    notes_changed += 1
            voices[voice] = events
        pinned = sorted(setting.pinned if task.pinned is None else task.pinned)
        chords = settle(project, {project.melody: project.tune, **voices}, dict(result.chords), pinned)
        pinned = [tick for tick in pinned if chords.get(tick)]
        chords_changed = sum(chords.get(tick) != setting.chords.get(tick)
                             for tick in set(chords) | set(setting.chords))
        chords_changed += pinned != setting.pinned and chords == setting.chords
        title = task.title if task.kind in ("chord", "gaps") else result.name
        self.proposal = Proposal(task.kind, title, voices, chords, pinned, result.rank, task,
                                 notes_changed, chords_changed)
        return self.proposal

    def proposed_tracks(self) -> dict[str, list[Event]]:
        """The four voices as they would stand if the suggestion were accepted."""
        if self.proposal is None:
            return self.project.tracks()
        return {voice: self.project.tune if voice == self.project.melody else self.proposal.voices[voice]
                for voice in VOICES}

    def step(self, direction: int) -> Task:
        """The task for the suggestion ranked after (+1) or before (-1) the pending one."""
        if self.proposal is None:
            raise Refused("There is no suggestion to step from.")
        return replace(self.proposal.task, rank=self.proposal.rank + direction, stepped=True, fallback=None)

    def accept(self) -> Proposal:
        """Make the pending suggestion part of the score, as one undoable change."""
        proposal = self.proposal
        if proposal is None:
            raise Refused("There is no suggestion to accept.")
        self.proposal = None
        with self._edit():
            setting = self.project.setting
            setting.voices = deepcopy(proposal.voices)
            setting.chords = dict(proposal.chords)
            setting.pinned = list(proposal.pinned)
        return proposal

    def reject(self) -> None:
        self.proposal = None
