"""Concert-pitch adjustments shared by score editing and shortcut previews."""

from __future__ import annotations

from bisect import bisect_left, bisect_right

from .model import Event, LETTERS, NATURALS, Project, SCALES, _split_name, note_name, parse_pitch


def held_position(tracks: dict[str, list[Event]], voice: str, tick: int) -> int | None:
    """Return the slot covering a tick, even if that slot is a rest or a tie."""
    if tick < 0:
        return None
    end = 0
    for index, event in enumerate(tracks.get(voice, ())):
        end += event.duration
        if tick < end:
            return index
    return None


def tie_bounds(events: list[Event], index: int) -> tuple[int, int]:
    """Find the attack and exclusive end of the selected note's tie chain."""
    if not 0 <= index < len(events):
        raise ValueError("Select a note on the score first.")
    first = index
    while first and events[first].tie:
        first -= 1
    stop = index + 1
    while stop < len(events) and events[stop].tie:
        stop += 1
    return first, stop


def shifted_pitch(project: Project, pitch: int, unit: str, steps: int,
                  spelling: str = "") -> tuple[int, str]:
    """Shift by a fixed interval or by successive pitches of the current scale."""
    if not steps:
        return pitch, spelling or note_name(pitch, project.tonic, project.mode)
    if unit == "scale":
        # A chromatic starting pitch first moves to the nearest scale tone
        # in the requested direction. Minor follows the natural minor scale.
        root = parse_pitch(project.tonic + "4") % 12
        scale = SCALES[project.mode]
        tones = [n for n in range(128) if (n - root) % 12 in scale]
        if steps > 0:
            index = bisect_right(tones, pitch) + steps - 1
        else:
            index = bisect_left(tones, pitch) + steps
        if not 0 <= index < len(tones):
            raise ValueError("That change would exceed the MIDI pitch range (0–127).")
        target = tones[index]
    else:
        interval = {"half": 1, "whole": 2, "octave": 12}.get(unit)
        if interval is None:
            raise ValueError("Unknown pitch adjustment.")
        target = pitch + steps * interval
        if not 0 <= target <= 127:
            raise ValueError("That change would exceed the MIDI pitch range (0–127).")

    if spelling and (target - pitch) % 12 == 0:
        # Preserve the written pitch class at octave boundaries such as B#3/C4.
        letter, adjustment, _ = _split_name(spelling)
        natural = NATURALS[LETTERS.index(letter)]
        octave = (target - natural - adjustment) // 12 - 1
        signs = "#" * adjustment if adjustment >= 0 else "b" * -adjustment
        return target, f"{letter}{signs}{octave}"
    return target, note_name(target, project.tonic, project.mode)


def adjust_pitch(project: Project, tracks: dict[str, list[Event]], voice: str, index: int,
                 unit: str, steps: int) -> bool:
    """Change one sounding note in place, preserving its rhythm and tied slots."""
    if not steps:
        return False
    events = tracks.get(voice, [])
    first, stop = tie_bounds(events, index)
    attack = events[first]
    if attack.rest or attack.pitch is None:
        raise ValueError("Select a pitched note. Rests and empty slots cannot be transposed.")
    target, name = shifted_pitch(project, attack.pitch, unit, steps, attack.spelling)
    for event in events[first:stop]:
        event.pitch = target
        event.spelling = name
    return True
