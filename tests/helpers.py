"""Builders the test modules share."""
from pathlib import Path

from choral_builder.harmony import Problem
from choral_builder.model import PPQ, VOICES, Event, Project
from choral_builder.session import Session, solve

FIXTURES = Path(__file__).with_name("fixtures")
V1_EXAMPLE = FIXTURES / "morning_response_v1.choral.json"


def beats(pitches, length=PPQ):
    """One event per entry: a pitch, None for a note without one, or "r" for a rest."""
    return [Event(length, rest=True) if pitch == "r" else Event(length, pitch) for pitch in pitches]


def as_events(line):
    return [event if isinstance(event, Event) else beats([event])[0] for event in line]


def score(tune=(), *, melody="S", voices=None, chords=None, pinned=(), name="Test", **fields):
    """A project with one harmonization called Setting 1."""
    project = Project(name=name, melody=melody, tune=as_events(tune), **fields)
    setting = project.setting
    setting.voices = {voice: as_events(line) for voice, line in (voices or {}).items()}
    setting.chords = dict(chords or {})
    setting.pinned = sorted(pinned)
    return project


def problem(tune, chords=None, *, melody="S", voices=None, tonic="C", mode="major",
            numerator=4, denominator=4, pickup=0, phrases=(0,), written=()):
    """A harmonization problem. `chords` is a list of labels, one per beat, or a dict by tick."""
    tracks = {voice: [] for voice in VOICES}
    tracks[melody] = as_events(tune)
    for voice, line in (voices or {}).items():
        tracks[voice] = as_events(line)
    if chords is not None and not isinstance(chords, dict):
        chords = {index * PPQ: label for index, label in enumerate(chords)}
    return Problem(tonic, mode, numerator, denominator, pickup, melody, tracks, dict(chords or {}),
                   list(phrases), frozenset(written))


def pitches(tracks, voice):
    return [event.pitch for event in tracks[voice]]


def suggest(session, kind):
    """Run one of the harmonizer's requests and hold the answer as the pending suggestion."""
    task = session.task(kind)
    return session.offer(task, solve(task))


def harmonized(tune, **fields):
    """A session whose first harmonization has been generated and accepted."""
    session = Session(score(tune, **fields))
    suggest(session, "generate")
    session.accept()
    return session
