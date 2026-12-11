"""Deterministic chorale harmonization using a bounded voice-leading search.

The search follows the sounding voices at each attack or chord boundary. It
retains a beam of partial solutions across phrase boundaries, so local choices
can take later notes and cadences into account. It is a ranking heuristic,
not an exhaustive classical part-writing solver.
"""
from __future__ import annotations

from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import combinations, product

from .model import PPQ, VOICES, Event, default_chords, location
from .theory import PRIMARY, RANGES, UNKNOWN, leading_tone, triads


PAIRS = tuple(combinations(range(4), 2))
BEAM_WIDTH = 36
ALTERNATIVE_LIMIT = 12
SILENT = -1
# What a harmony note fixed by hand costs when the chord chosen around it does not contain it.
# It outweighs any gain in voice leading, so such a chord is used only where no other will do.
FOREIGN = 12.0
# What a bass note fixed by hand costs when it is the chord's third or fifth and not its root.
INVERTED = 1.0
# What it costs to pass through parallels that two fixed voices make inevitable.
FORCED_PARALLEL = 4.0


@dataclass
class Problem:
    """What the search is asked to set.

    A note with a pitch is taken as written and a note without one is chosen.
    The melody has to fit the chords. A harmony note marked locked is kept even
    where it fits no chord or crosses another fixed voice: the search works
    around it and the checker reports it.
    """
    tonic: str
    mode: str
    numerator: int
    denominator: int
    pickup: int
    melody: str
    tracks: dict[str, list[Event]]
    # Change points and their chords. An empty label is chosen among the
    # primary triads; no points at all means the suggested grid.
    chords: dict[int, str] = field(default_factory=dict)
    phrases: list[int] = field(default_factory=lambda: [0])
    # Change points whose span is kept exactly as written, whatever its label says.
    written: frozenset = frozenset()

    @property
    def bar_ticks(self) -> int:
        return self.numerator * 4 * PPQ // self.denominator

    def key(self):
        """Everything the search depends on, for remembering rankings."""
        tracks = tuple(tuple((e.duration, e.pitch, e.rest, e.tie, e.locked) for e in self.tracks.get(voice, ()))
                       for voice in VOICES)
        return (self.tonic, self.mode, self.numerator, self.denominator, self.pickup, self.melody, tracks,
                tuple(sorted(self.chords.items())), tuple(self.phrases), tuple(sorted(self.written)))


@dataclass
class Result:
    """One ranked answer: all four voices with pitches, and the chord at each change point."""
    name: str
    tracks: dict[str, list[Event]]
    chords: dict[int, str]
    score: float
    rank: int


def _prepare_tracks(project):
    if project.melody not in VOICES or not project.tracks.get(project.melody):
        raise ValueError('Enter the melody rhythm and pitches before generating a harmonization.')
    tracks = deepcopy(project.tracks)
    template = tracks[project.melody]
    length = sum(note.duration for note in template)
    starts = {}
    for part in VOICES:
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
                # An entered pitch outside the voice's range is the user's call;
                # audit.range_findings reports it and the window asks first.
                if not isinstance(note.pitch, int):
                    raise ValueError(f'{where}: the pitch must be a whole MIDI number.')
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


def _span_map(project, length, table):
    spans = dict(project.chords or default_chords(project, project.tracks))
    spans.setdefault(0, '')
    for tick, chord in spans.items():
        if not isinstance(tick, int) or not 0 <= tick < length:
            raise ValueError('A chord change falls outside the melody. Edit the chord grid first.')
        if chord and chord not in table and tick not in project.written:
            raise ValueError(f'{location(project, tick)}: {chord} cannot be voiced automatically. '
                             f'Choose one of {", ".join(table)} here.')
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
    # Per voice: nothing is chosen here, because the note is given or the voice rests.
    fixed: tuple = (False, False, False, False)


def _positions(notes, pcs, ornament, melody_voice, leading, chosen=False):
    """Every way to sound a chord at one moment, with its cost.

    `chosen` says the chord was fixed for this place, by the user or by the
    request. Such a chord stands even where the melody note is foreign to it;
    a chord the search picks itself has to contain the melody note.
    """
    root, third, fifth = pcs
    # A diminished triad doubles its third; the others double the root.
    doubled = third if (fifth - root) % 12 == 6 else root
    possibilities = []
    is_decoration = False
    foreign = inverted = 0
    given = []
    for j, (note, (low, high)) in enumerate(zip(notes, RANGES)):
        given.append(note.rest or note.pitch is not None)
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
            if is_decoration:
                pass
            elif (note.locked and j != melody_voice) or (chosen and j == melody_voice):
                # A note set by hand, or the melody under a chord chosen for it: kept, at a price.
                if note.pitch % 12 in pcs:
                    inverted += 1
                else:
                    foreign += 1
            else:
                return []
        possibilities.append((note.pitch,))
    hand_set = foreign or inverted or any(note.locked for note in notes)
    out, open_chords = [], []
    for pitches in product(*possibilities):
        voices = [j for j, p in enumerate(pitches) if p != SILENT]
        # Voices may not cross, except where both notes were given and nothing can be done.
        if any(pitches[upper] < pitches[lower] and not (given[upper] and given[lower])
               for upper, lower in zip(voices, voices[1:])):
            continue
        sounding = [pitches[j] for j in voices]
        heard = {p % 12 for p in sounding}
        # A complete four-part structural sonority must state its quality. One
        # without its third is used only where notes set by hand leave no other.
        complete = not (len(sounding) == 4 and not is_decoration and not foreign and third not in heard)
        if not complete and not hand_set:
            continue
        cost = FOREIGN * foreign + INVERTED * inverted
        if len(sounding) >= 3:
            cost += 2.2 * (third not in heard) + 2.8 * (fifth not in heard)
        if len(sounding) == 4:
            cost += .7 * (sum(p % 12 == doubled for p in pitches) < 2)
        # The leading tone wants to rise to the tonic, and two cannot both do it.
        cost += 2.4 * max(0, sum(p % 12 == leading for p in sounding) - 1)
        if is_decoration:
            cost += .25
        for p, (low, high) in zip(pitches, RANGES):
            if p != SILENT:
                cost += .007 * abs(2 * p - low - high)
        for upper, lower in zip(pitches[:2], pitches[1:3]):
            if upper != SILENT and lower != SILENT:
                cost += .4 * max(0, upper - lower - 12)
        cost += 1.2 * sum(a == b for a, b in zip(sounding, sounding[1:]))
        (out if complete else open_chords).append((pitches, cost))
    return out or open_chords


def _as_written(project, tick, notes):
    """The single position of a span that is kept exactly as it stands."""
    if any(not note.rest and note.pitch is None for note in notes):
        raise ValueError(f'{location(project, tick)}: a note here has no pitch, so this chord '
                         'cannot be kept as written.')
    return [(tuple(SILENT if note.rest else note.pitch for note in notes), 0.0)]


def _frames(project, tracks, starts, length, table, spans):
    melody_voice = VOICES.index(project.melody)
    leading = leading_tone(project)
    # Unpinned points choose among the primary triads; a pin may name any triad.
    auto = PRIMARY[project.mode]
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
        if span_tick in project.written:
            # The search needs a name for the chord; the label itself is handed back untouched.
            choices = {spans[span_tick] or UNKNOWN: _as_written(project, tick, notes)}
        else:
            labels = (spans[span_tick],) if spans[span_tick] else auto
            choices = {chord: _positions(notes, table[chord], ornament, melody_voice, leading,
                                         bool(spans[span_tick]))
                       for chord in labels}
            if not any(choices.values()):
                raise ValueError(f'{location(project, tick)}: the fixed notes and ranges do not fit '
                                 f'{"/".join(labels)} in root position. Check the melody, locked pitches, '
                                 'or choose another chord here.')
        frames.append(Frame(tick, indices, hold, tick == span_tick, next_span in ends,
                            next_span == length, choices,
                            tuple(note.rest or note.pitch is not None for note in notes)))
    return frames


def _motion(prev, current, leading, resolving, forced=()):
    directions = tuple(0 if SILENT in (a, b) else b - a for a, b in zip(prev, current))
    cost = 0.0
    for a, b in PAIRS:
        if directions[a] * directions[b] <= 0:
            continue
        was = (prev[a] - prev[b]) % 12
        if was in (0, 7) and (current[a] - current[b]) % 12 == was:
            if (a, b) not in forced:
                return None
            cost += FORCED_PARALLEL  # Both voices were given in both chords.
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
        before = frames[step - 1].fixed if step else frame.fixed
        forced = frozenset(pair for pair in PAIRS
                           if all(before[j] and frame.fixed[j] for j in pair))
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
                        previous.chord in ('V', 'vii°') and chord in ('I', 'i'), forced)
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
    """The distinct settings of one problem, found on demand from the preferred one down.

    With progressions the ranks are different chord plans; otherwise they are
    different voicings over whatever chords the problem fixes. Each rank
    excludes the ones before it. A rank is searched for once and kept, so
    asking for the next alternative costs a single further search.
    """

    def __init__(self, project, progressions=True):
        table = triads(project)
        self.project = project
        self.leading = leading_tone(project)
        self.prepared, starts, length = _prepare_tracks(project)
        self.spans = _span_map(project, length, table)
        self.frames = _frames(project, self.prepared, starts, length, table, self.spans)
        self.progressions = progressions
        self.polish = progressions and any(not chord and tick not in project.written
                                           for tick, chord in self.spans.items())
        self.paths = []        # (path, score) of each rank found so far
        self.excluded = []     # what later ranks must differ from
        self.results = {}      # rank -> finished Result
        self.exhausted = None  # the search's report that no further rank exists

    def reaches(self, rank):
        """Search as far as `rank`. False means the problem has fewer settings."""
        while len(self.paths) <= rank and self.exhausted is None:
            try:
                path, score = _search(self.project, self.frames, self.leading,
                                      self.excluded, self.progressions)
            except ValueError as error:
                if not self.paths:
                    raise  # The problem itself cannot be set.
                self.exhausted = error
                break
            self.paths.append((path, score))
            self.excluded.append(tuple(item[0 if self.progressions else 1] for item in path))
        return rank < len(self.paths)

    def chords(self, rank):
        path, _ = self.paths[rank]
        return {frame.tick: (self.spans[frame.tick] if frame.tick in self.project.written else chord)
                for frame, (chord, _) in zip(self.frames, path) if frame.span_start}

    def built(self, rank):
        """The remembered result of a rank that `reaches` has confirmed."""
        if rank not in self.results:
            path, score = self.paths[rank]
            chosen = self.chords(rank)
            if self.polish:
                # Polish this chord plan independently of competition with other ones.
                # Its best voicing then matches rank zero of a voicing search over it.
                fixed_frames = [Frame(f.tick, f.indices, f.hold, f.span_start, f.phrase_end,
                                      f.final, {chord: f.choices[chord]}, f.fixed)
                                for f, (chord, _) in zip(self.frames, path)]
                path, score = _search(self.project, fixed_frames, self.leading, [], False)
            tracks = deepcopy(self.prepared)
            for frame, (_, pitches) in zip(self.frames, path):
                for part, index, pitch in zip(VOICES, frame.indices, pitches):
                    if pitch != SILENT:
                        tracks[part][index].pitch = pitch
            name = ('Harmonization' if self.progressions else 'Voicing') + f' {rank + 1}'
            self.results[rank] = Result(name, tracks, chosen, score, rank)
        return self.results[rank]

    def result(self, rank):
        """A copy the caller may keep and change."""
        return deepcopy(self.built(rank))


def generate(problem, *, progressions=True, alternative=0):
    """Return the ranked root-position setting of a problem.

    With progressions, alternate ranks are distinct chord plans. Without,
    they are different voicings over the chords the problem fixes. Scores
    are penalties; lower values are preferred.
    """
    if not isinstance(alternative, int) or alternative < 0:
        raise ValueError('The alternative rank must be a nonnegative whole number.')
    ranking = _Ranking(problem, progressions)
    if not ranking.reaches(alternative):
        raise ranking.exhausted
    return ranking.result(alternative)


# Recent rankings, newest last. The window runs one search at a time, so this
# needs no lock.
_REMEMBERED: dict[tuple, _Ranking] = {}


def _ranking_for(problem, progressions):
    key = (problem.key(), progressions)
    ranking = _REMEMBERED.get(key)
    if ranking is None:
        ranking = _Ranking(problem, progressions)
        ranking.reaches(0)  # A problem that cannot be set raises here and is not remembered.
        while len(_REMEMBERED) >= 4:
            del _REMEMBERED[next(iter(_REMEMBERED))]
        _REMEMBERED[key] = ranking
    return ranking


def _sounding(tracks):
    """Rhythm and pitch only; a respelled or newly locked note is still the same setting."""
    return {part: [(note.duration, note.pitch, note.rest, note.tie) for note in tracks.get(part, [])]
            for part in VOICES}


def nth(problem, rank, *, progressions=True):
    """The setting at a rank. Past the last one the preferred setting comes round again,
    and before the preferred one comes the last alternative found so far."""
    ranking = _ranking_for(problem, progressions)
    if rank < 0:
        rank = min(len(ranking.paths) - 1, ALTERNATIVE_LIMIT)
    if rank > ALTERNATIVE_LIMIT or not ranking.reaches(rank):
        rank = 0
    return ranking.result(rank)


def next_alternative(problem, tracks, chords, *, progressions=True):
    """Return the setting ranked directly after the one that stands now.

    `tracks` and `chords` are what the score holds. After the last distinct
    setting, or after ALTERNATIVE_LIMIT alternatives, the preferred one comes
    round again. If the search does not reproduce what stands, the answer is
    the preferred setting, or the next one if that would change nothing.
    """
    ranking = _ranking_for(problem, progressions)
    standing = _sounding(tracks)

    def same(rank):
        if progressions:
            return ranking.chords(rank) == chords
        return _sounding(ranking.built(rank).tracks) == standing

    rank = 0
    while rank <= ALTERNATIVE_LIMIT and ranking.reaches(rank):
        if same(rank):
            if rank < ALTERNATIVE_LIMIT and ranking.reaches(rank + 1):
                return ranking.result(rank + 1)
            if rank == 0 and ranking.exhausted is not None:
                # What stands is the only setting there is.
                raise ranking.exhausted
            break
        rank += 1
    return ranking.result(0)
