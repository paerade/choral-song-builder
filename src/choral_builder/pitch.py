"""Concert-pitch adjustments shared by score editing and shortcut previews."""

from __future__ import annotations

from .model import Event, LETTERS, NATURALS, Project, _split_name, note_name, step_in_key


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


def shifted_pitch(project: Project, pitch: int, unit: str, steps: int,
                  spelling: str = "") -> tuple[int, str]:
    """Shift by a fixed interval or by successive pitches of the current scale."""
    if not steps:
        return pitch, spelling or note_name(pitch, project.tonic, project.mode)
    if unit == "scale":
        # Follow the same spelling and natural-minor rules as dragging on the staff.
        direction = 1 if steps > 0 else -1
        target = pitch
        for _ in range(abs(steps)):
            target = step_in_key(target, project.tonic, project.mode, direction)
            if not 0 <= target <= 127:
                break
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
