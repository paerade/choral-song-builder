"""Deterministic chorale harmonization using a bounded voice-leading search.

The search follows the sounding voices at each attack or chord boundary. It
retains a beam of partial solutions across phrase boundaries, so local choices
can take later notes and cadences into account. It is a ranking heuristic,
not an exhaustive classical part-writing solver.
"""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass
from itertools import combinations, product

from .model import PPQ, VOICES, Variant, default_chords, location, parse_pitch


# Concert pitch MIDI ranges, soprano through bass. These are design choices
# for a moderately sized choir, not universal vocal limits.
RANGES = ((60, 81), (55, 74), (48, 67), (40, 60))
PAIRS = tuple(combinations(range(4), 2))
BEAM_WIDTH = 36
ALTERNATIVE_LIMIT = 12
SILENT = -1


def _chord_table(project):
    tonic = parse_pitch(project.tonic + '4') % 12
    if project.mode not in ('major', 'minor'):
        raise ValueError('Choose a major or minor key before harmonizing.')
    if project.mode == 'major':
        intervals = {'I': (0, 4, 7), 'IV': (5, 9, 0), 'V': (7, 11, 2)}
    else:
        intervals = {'i': (0, 3, 7), 'iv': (5, 8, 0), 'V': (7, 11, 2)}
    return {name: tuple((tonic + step) % 12 for step in notes)
            for name, notes in intervals.items()}


def _prepare_tracks(project):
    if project.melody not in VOICES or not project.tracks.get(project.melody):
        raise ValueError('Enter the melody rhythm and pitches before generating a harmonization.')
    tracks = deepcopy(project.tracks)
    template = tracks[project.melody]
    length = sum(note.duration for note in template)
    starts = {}
    for part, (low, high) in zip(VOICES, RANGES):
        if not tracks.get(part):
            tracks[part] = deepcopy(template)
            for note in tracks[part]:
                note.pitch, note.spelling = None, ''
        notes = tracks[part]
        tick = 0
        starts[part] = []
        group = []
        group_pitch = None
        for note in notes:
            starts[part].append(tick)
            where = f'{part}, {location(project, tick)}'
            if not isinstance(note.duration, int) or note.duration <= 0:
                raise ValueError(f'{where}: note and rest durations must be positive whole ticks.')
            if note.rest and (note.tie or note.pitch is not None):
                raise ValueError(f'{where}: remove the pitch or tie from this rest.')
            if note.tie and (not group or group[-1].rest):
                raise ValueError(f'{where}: a tie must follow a sounding note.')
            if not note.tie:
                group = []
                group_pitch = None
            if note.pitch is not None:
                if not isinstance(note.pitch, int) or not low <= note.pitch <= high:
                    raise ValueError(f'{where}: the fixed pitch is outside the {part} range '
                                     f'(MIDI {low}–{high}). Edit its octave or choose another voice.')
                if group_pitch is not None and note.pitch != group_pitch:
                    raise ValueError(f'{where}: tied notes have different pitches. '
                                     'Correct the pitch or remove the tie.')
                if group_pitch is None:
                    for previous in group:
                        previous.pitch = note.pitch
                group_pitch = note.pitch
            group.append(note)
            note.pitch = group_pitch
            tick += note.duration
        if tick != length:
            raise ValueError(f'{part} spans {tick} ticks and the melody spans {length}. '
                             'Copy the rhythm or adjust this voice to the same length.')
    if not any(not note.rest for note in template):
        raise ValueError('Enter at least one sounding melody note.')
    for start, note in zip(starts[project.melody], template):
        if not note.rest and note.pitch is None:
            raise ValueError(f'{project.melody}, {location(project, start)}: enter the missing melody pitch.')
    return tracks, starts, length


def _ornaments(project, tracks, starts):
    """For each tied group, record stable stepwise neighbors of a weak tone."""
    notes = tracks[project.melody]
    ticks = starts[project.melody]
    groups = [i for i, note in enumerate(notes) if not note.tie]
    result = {}
    meter_unit = 4 * PPQ // project.denominator
    compound = project.numerator >= 6 and project.numerator % 3 == 0
    beat = meter_unit * (3 if compound else 1)
    offset = (project.bar_ticks - project.pickup) % project.bar_ticks
    for left, middle, right in zip(groups, groups[1:], groups[2:]):
        before, current, after = (notes[i] for i in (left, middle, right))
        if before.rest or current.rest or after.rest:
            continue
        start = ticks[middle]
        bar_pos = (start + offset) % project.bar_ticks
        # Downbeats and the midpoint of quadruple meter are structural.
        if bar_pos == 0 or (project.numerator == 4 and bar_pos * 2 == project.bar_ticks):
            continue
        if ticks[right] - start > beat:
            continue
        a, b, c = before.pitch, current.pitch, after.pitch
        if 0 < abs(a - b) <= 2 and 0 < abs(b - c) <= 2 and (a == c or (b - a) * (c - b) > 0):
            for i in range(middle, right):
                result[i] = (a % 12, c % 12)
    return result


def _span_map(project, fixed, length, table):
    pins = dict(project.chords or default_chords(project))
    pins.setdefault(0, '')
    if fixed is None:
        spans = pins.copy()
    else:
        spans = dict(fixed)
        if 0 not in spans or any(chord not in table for chord in spans.values()):
            raise ValueError('A fixed progression must begin at the start and name a supported chord at every change.')
        # The user may have edited the grid since an old variation was saved.
        if set(spans) != set(pins):
            raise ValueError('The saved chord grid differs from the project. Generate a new harmonization first.')
        if any(value and spans[tick] != value for tick, value in pins.items()):
            raise ValueError('A chosen chord conflicts with the fixed progression. Generate a new harmonization first.')
    for tick, chord in spans.items():
        if not isinstance(tick, int) or not 0 <= tick < length:
            raise ValueError('A chord change falls outside the melody. Edit the chord grid first.')
        if chord and chord not in table:
            raise ValueError(f'{location(project, tick)}: choose one of {", ".join(table)} for this key.')
    return spans


@dataclass
class Frame:
    tick: int
    indices: tuple
    hold: tuple
    span_start: bool
    phrase_end: bool
    final: bool
    choices: dict


def _positions(notes, pcs, ornament, melody_voice, dominant):
    root, third, fifth = pcs
    possibilities = []
    is_decoration = False
    for j, (note, (low, high)) in enumerate(zip(notes, RANGES)):
        if note.rest:
            possibilities.append((SILENT,))
            continue
        legal = (root,) if j == 3 else pcs
        if note.pitch is None:
            possibilities.append(tuple(p for p in range(low, high + 1) if p % 12 in legal))
            continue
        if note.pitch % 12 not in legal:
            is_decoration = (j != 3 and j == melody_voice and ornament is not None
                             and all(pc in pcs for pc in ornament))
            if not is_decoration:
                return []
        possibilities.append((note.pitch,))
    out = []
    for pitches in product(*possibilities):
        sounding = [p for p in pitches if p != SILENT]
        if any(upper < lower for upper, lower in zip(sounding, sounding[1:])):
            continue
        heard = {p % 12 for p in sounding}
        # A complete four-part structural sonority must state its quality.
        if len(sounding) == 4 and not is_decoration and third not in heard:
            continue
        cost = 0.0
        if len(sounding) >= 3:
            cost += 2.2 * (third not in heard) + 2.8 * (fifth not in heard)
        if len(sounding) == 4:
            cost += .7 * (sum(p % 12 == root for p in pitches) < 2)
        if dominant:
            cost += 2.4 * max(0, sum(p % 12 == third for p in sounding) - 1)
        if is_decoration:
            cost += .25
        for p, (low, high) in zip(pitches, RANGES):
            if p != SILENT:
                cost += .007 * abs(2 * p - low - high)
        for upper, lower in zip(pitches[:2], pitches[1:3]):
            if upper != SILENT and lower != SILENT:
                cost += .4 * max(0, upper - lower - 12)
        cost += 1.2 * sum(a == b for a, b in zip(sounding, sounding[1:]))
        out.append((pitches, cost))
    return out


def _frames(project, tracks, starts, length, table, spans):
    melody_voice = VOICES.index(project.melody)
    ornaments = _ornaments(project, tracks, starts)
    change_ticks = sorted(spans)
    ends = set(project.phrases or []) | {length}
    ticks = sorted(set(change_ticks).union(*(starts[part] for part in VOICES)))
    frames = []
    for tick in ticks:
        span_index = bisect_right(change_ticks, tick) - 1
        span_tick = change_ticks[span_index]
        next_span = change_ticks[span_index + 1] if span_index + 1 < len(change_ticks) else length
        indices = tuple(bisect_right(starts[part], tick) - 1 for part in VOICES)
        notes = [tracks[part][i] for part, i in zip(VOICES, indices)]
        hold = tuple(j for j, (part, i) in enumerate(zip(VOICES, indices))
                     if starts[part][i] != tick or notes[j].tie)
        ornament = ornaments.get(indices[melody_voice])
        labels = (spans[span_tick],) if spans[span_tick] else table
        choices = {chord: _positions(notes, table[chord], ornament, melody_voice, chord == 'V')
                   for chord in labels}
        if not any(choices.values()):
            raise ValueError(f'{location(project, tick)}: the fixed notes and ranges do not fit '
                             f'{"/".join(labels)} in root position. Check the melody, locked pitches, '
                             'or choose another chord here.')
        frames.append(Frame(tick, indices, hold, tick == span_tick, next_span in ends,
                            next_span == length, choices))
    return frames


def _motion(prev, current, leading, resolving):
    directions = tuple(0 if SILENT in (a, b) else b - a for a, b in zip(prev, current))
    for a, b in PAIRS:
        if directions[a] * directions[b] <= 0:
            continue
        was = (prev[a] - prev[b]) % 12
        if was in (0, 7) and (current[a] - current[b]) % 12 == was:
            return None
    cost = 0.0
    for j, d in enumerate(directions):
        jump = abs(d)
        cost += .12 * jump
        cost += (.24 if j < 3 else .10) * max(0, jump - (4 if j < 3 else 7))
        if resolving and SILENT not in (prev[j], current[j]) and prev[j] % 12 == leading and d != 1:
            cost += 2.5 if j in (0, 3) else .9
    if directions[0] * directions[3] > 0 and abs(directions[0]) > 2:
        if (current[0] - current[3]) % 12 in (0, 7):
            cost += 1.3
    return cost


def _chord_cost(chord, last, approach, frame):
    if not frame.span_start:
        return 0.0
    tonic = chord in ('I', 'i')
    if last is None:
        cost = 0.0 if tonic else .7
    elif last == chord:
        cost = 0.0
    elif last == 'V' and chord in ('IV', 'iv'):
        cost = 1.5
    else:
        cost = .1
    if frame.final:
        cost += (0.0 if approach == 'V' else 1.6) if tonic else 7.0
    elif frame.phrase_end:
        cost += 0.0 if chord == 'V' or (tonic and approach == 'V') else 1.4
    return cost


@dataclass(slots=True)
class State:
    score: float
    chord: str
    pitches: tuple
    matches: int
    parent: object
    approach: str


def _search(project, frames, leading, excluded, compare_chords):
    # Keep separate beams for paths still matching older results and paths
    # that have diverged; either may supply the next legal alternative.
    beam = [State(0., '', (), (1 << len(excluded)) - 1, None, '')]
    for step, frame in enumerate(frames):
        pool = {}
        for chord, choices in frame.choices.items():
            if not choices:
                continue
            transitions = {}
            for previous in beam:
                if not frame.span_start and previous.chord != chord:
                    continue
                held = tuple(previous.pitches[j] for j in frame.hold)
                if held not in transitions:
                    transitions[held] = [(p, cost) for p, cost in choices
                                         if all(p[j] == want for j, want in zip(frame.hold, held))]
                approach = previous.chord if previous.chord != chord else previous.approach
                chord_cost = _chord_cost(chord, previous.chord or None, approach, frame)
                for pitches, position_cost in transitions[held]:
                    motion = 0. if step == 0 else _motion(
                        previous.pitches, pitches, leading,
                        previous.chord == 'V' and chord in ('I', 'i'))
                    if motion is None:
                        continue
                    score = previous.score + chord_cost + position_cost + motion
                    matches = previous.matches
                    value = chord if compare_chords else pitches
                    for index, signature in enumerate(excluded):
                        if matches & (1 << index) and value != signature[step]:
                            matches &= ~(1 << index)
                    key = (matches, chord, pitches, approach)
                    old = pool.get(key)
                    if old is None or score < old.score:
                        pool[key] = State(score, chord, pitches, matches, previous, approach)
        if not pool:
            raise ValueError(f'{location(project, frame.tick)}: the search found no legal continuation. '
                             'Check held notes and ties, the bass root, and locked chords; '
                             'try moving a chord change or editing a voice.')
        groups = {}
        for state in pool.values():
            groups.setdefault(state.matches, []).append(state)
        beam = []
        for states in groups.values():
            states.sort(key=lambda state: (state.score, state.chord, state.pitches))
            beam.extend(states[:BEAM_WIDTH])
    candidates = [state for state in beam if not state.matches]
    if not candidates:
        kind = 'chord progression' if compare_chords else 'voicing'
        raise ValueError(f'No further distinct {kind} was found within the search limit. '
                         'Edit the chord grid or relax a pitch lock to try another.')
    last = min(candidates, key=lambda state: (state.score, state.chord, state.pitches))
    path = []
    score = last.score
    while last.parent is not None:
        path.append((last.chord, last.pitches))
        last = last.parent
    path.reverse()
    return path, score


class _Ranking:
    """The distinct settings of one score, found on demand from the preferred one down.

    Each rank excludes the ones before it. A rank is searched for once and
    kept, so asking for the next alternative costs a single further search.
    """

    def __init__(self, project, fixed_chords=None):
        table = _chord_table(project)
        self.project = project
        self.leading = table['V'][1]
        self.prepared, starts, length = _prepare_tracks(project)
        spans = _span_map(project, fixed_chords, length, table)
        self.frames = _frames(project, self.prepared, starts, length, table, spans)
        self.progressions = fixed_chords is None
        self.polish = self.progressions and any(not chord for chord in spans.values())
        self.source = project.fingerprint()
        self.paths = []        # (path, score) of each rank found so far
        self.excluded = []     # what later ranks must differ from
        self.settings = {}     # rank -> finished Variant
        self.exhausted = None  # the search's report that no further rank exists

    def reaches(self, rank):
        """Search as far as `rank`. False means the score has fewer settings."""
        while len(self.paths) <= rank and self.exhausted is None:
            try:
                path, score = _search(self.project, self.frames, self.leading,
                                      self.excluded, self.progressions)
            except ValueError as error:
                if not self.paths:
                    raise  # The score itself cannot be set.
                self.exhausted = error
                break
            self.paths.append((path, score))
            self.excluded.append(tuple(item[0 if self.progressions else 1] for item in path))
        return rank < len(self.paths)

    def chords(self, rank):
        path, _ = self.paths[rank]
        return {frame.tick: chord for frame, (chord, _) in zip(self.frames, path) if frame.span_start}

    def built(self, rank):
        """The remembered setting of a rank that `reaches` has confirmed."""
        if rank not in self.settings:
            path, score = self.paths[rank]
            chosen = self.chords(rank)
            if self.polish:
                # Polish this chord plan independently of competition with other ones.
                # Its best voicing then matches rank zero of a later fixed_chords search.
                fixed_frames = [Frame(f.tick, f.indices, f.hold, f.span_start, f.phrase_end,
                                      f.final, {chord: f.choices[chord]})
                                for f, (chord, _) in zip(self.frames, path)]
                path, score = _search(self.project, fixed_frames, self.leading, [], False)
            tracks = deepcopy(self.prepared)
            for frame, (_, pitches) in zip(self.frames, path):
                for part, index, pitch in zip(VOICES, frame.indices, pitches):
                    if pitch != SILENT:
                        tracks[part][index].pitch = pitch
            name = ('Harmonization' if self.progressions else 'Voicing') + f' {rank + 1}'
            self.settings[rank] = Variant(name=name, tracks=tracks, chords=chosen,
                                          source=self.source, score=score)
        return self.settings[rank]

    def setting(self, rank):
        """A copy the caller may rename, edit and save."""
        return deepcopy(self.built(rank))


def generate(project, *, fixed_chords=None, alternative=0):
    """Return ranked root-position SATB, preserving entered events and pitches.

    With fixed_chords, alternate ranks are different voicings over that exact
    grid. Without fixed_chords, alternate ranks are distinct chord plans.
    Scores are penalties; lower values are preferred.
    """
    if not isinstance(alternative, int) or alternative < 0:
        raise ValueError('The alternative rank must be a nonnegative whole number.')
    ranking = _Ranking(project, fixed_chords)
    if not ranking.reaches(alternative):
        raise ranking.exhausted
    return ranking.setting(alternative)


# Recent rankings, newest last. The window runs one search at a time, so this
# needs no lock.
_REMEMBERED: dict[tuple, _Ranking] = {}


def _ranking_for(project, fixed_chords):
    spelled = tuple(note.spelling for part in VOICES for note in project.tracks.get(part, []))
    grid = None if fixed_chords is None else tuple(sorted(fixed_chords.items()))
    key = (project.fingerprint(), spelled, grid)
    ranking = _REMEMBERED.get(key)
    if ranking is None:
        ranking = _Ranking(project, fixed_chords)
        ranking.reaches(0)  # A score that cannot be set raises here and is not remembered.
        while len(_REMEMBERED) >= 4:
            del _REMEMBERED[next(iter(_REMEMBERED))]
        _REMEMBERED[key] = ranking
    return ranking


def _sounding(variant):
    """Rhythm and pitch only; a respelled note is still the same setting."""
    return {part: [(note.duration, note.pitch, note.rest, note.tie) for note in notes]
            for part, notes in variant.tracks.items()}


def next_alternative(project, current, *, voicing):
    """Return the setting ranked directly after `current`.

    With voicing=True the ranks are voicings over current's chords; otherwise
    they are chord plans. After the last distinct setting, or after
    ALTERNATIVE_LIMIT alternatives, the preferred one comes round again. A
    setting the search does not reproduce, such as a hand-edited one, is
    answered with the preferred one.
    """
    ranking = _ranking_for(project, current.chords if voicing else None)
    wanted = _sounding(current) if voicing else current.chords
    rank = 0
    while rank <= ALTERNATIVE_LIMIT and ranking.reaches(rank):
        if (_sounding(ranking.built(rank)) if voicing else ranking.chords(rank)) == wanted:
            if rank < ALTERNATIVE_LIMIT and ranking.reaches(rank + 1):
                return ranking.setting(rank + 1)
            if rank == 0 and ranking.exhausted is not None:
                # The displayed setting is the only one there is.
                raise ranking.exhausted
            break
        rank += 1
    return ranking.setting(0)
