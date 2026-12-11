"""Four aligned concert-pitch voices, displayed with octave-transposing tenor clef.

The view shows the displayed harmonization. A pending suggestion is drawn over
it in a second colour, and only where it differs, so the score itself looks
the same before and after the preview.
"""
from bisect import bisect_right
from dataclasses import dataclass
import re

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen, QRawFont, QTransform
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

from .model import PPQ, VOICES, degree, note_name, sections
from .theory import UNKNOWN, display


INK = QColor("#263735")
GUIDE = QColor("#94a19b")
MUTED = QColor("#5c6d66")
TEAL = QColor("#176856")
ALERT = QColor("#c0504d")
PREVIEW = QColor("#1f5fd0")   # Notes and chords of a suggestion that is not part of the score yet.
PAPER = QColor("#fffefa")
ROW = 107
FIRST_TOP = 105
MIN_TOP = 100
CHORD_ROW = 54                # Baseline of the chord labels; a suggestion's labels sit one row below.
SPACE = 9
LABELS = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}
MAJOR_KEYS = "Cb Gb Db Ab Eb Bb F C G D A E B F# C#".split()
MINOR_KEYS = "Ab Eb Bb F C G D A E B F# C# G# D# A#".split()
LETTERS = "CDEFGAB"
NATURAL = (0, 2, 4, 5, 7, 9, 11)
BASES = (4 * PPQ, 2 * PPQ, PPQ, PPQ // 2, PPQ // 4, PPQ // 8)
VALUES = sorted([(base, base, False) for base in BASES] +
                [(base * 3 // 2, base, True) for base in BASES], reverse=True)


def _font(size, bold=False, underline=False):
    font = QFont()
    font.setPixelSize(size)
    font.setBold(bold)
    font.setUnderline(underline)
    return font


def _line(painter, x1, y1, x2, y2):
    painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _key(tonic, mode):
    tonic = tonic.replace("♭", "b").replace("♯", "#")
    keys = MINOR_KEYS if str(mode).lower() == "minor" else MAJOR_KEYS
    count = keys.index(tonic) - 7 if tonic in keys else 0
    order = "FCGDAEB" if count > 0 else "BEADGCF"
    return count, {letter: (1 if count > 0 else -1) for letter in order[:abs(count)]}


def _spelled(pitch, explicit, tonic, mode):
    """Calculate the written octave from the sounding pitch, including C-flat/B-sharp."""
    name = (explicit or note_name(pitch, tonic, mode)).strip()
    match = re.fullmatch(r"([A-Ga-g])([#bx]*)(?:-?\d+)?", name.replace("♭", "b").replace("♯", "#").replace("♮", ""))
    if match is None:
        raise ValueError(f"Unsupported note spelling {name!r}.")
    letter, signs = match.group(1).upper(), match.group(2)
    alter = signs.count("#") - signs.count("b") + 2 * signs.count("x")
    octave = (pitch - NATURAL[LETTERS.index(letter)] - alter) // 12 - 1
    return letter, alter, octave


def _symbols(ticks):
    """Split into ordinary and single-dotted values when a barline divides a note."""
    while ticks > 0:
        for value, base, dotted in VALUES:
            if value <= ticks:
                yield value, base, dotted
                ticks -= value
                break
        else:
            # A cut through a dotted 32nd can leave a 64th-note fragment.
            base = BASES[-1] // 2
            while base > ticks:
                base //= 2
            yield base, base, False
            ticks -= base


@dataclass
class _Glyph:
    tick: int
    end: int
    index: int
    base: int
    dotted: bool
    rest: bool
    pitch: int | None
    step: int
    sign: str
    tied: bool
    degree: str
    fermata: float = 0.0
    locked: bool = False


class _Paper(QWidget):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setAccessibleName("Four-voice score")
        self.setAutoFillBackground(True)
        self.project = None
        self.gutter = 155
        self.clefs = {}
        self.selection = ("S", -1)
        self.content_width = 760
        self.first_top = FIRST_TOP
        self.row_gap = ROW
        self.setMinimumHeight(MIN_TOP + 3 * 75 + 60)

    def rebuild(self, project, proposal=None):
        self.project = project
        self.glyphs = {v: [] for v in VOICES}
        self.ghosts = {v: [] for v in VOICES}
        self.starts = {v: [] for v in VOICES}
        if project is None:
            self.update()
            return
        setting = project.setting
        tracks = project.tracks()
        self.chords = {int(t): display(project, n) for t, n in setting.chords.items() if n}
        self.pinned = set(setting.pinned)
        # What a pending suggestion would change among the chords: tick -> (label, pinned).
        self.proposed = {}
        if proposal is not None:
            for tick in sorted(set(setting.chords) | set(proposal.chords)):
                new, old = proposal.chords.get(tick) or "", setting.chords.get(tick) or ""
                pin = tick in proposal.pinned
                if new != old or (new and pin != (tick in self.pinned)):
                    self.proposed[tick] = (display(project, new) if new else "–", pin)
        self.markers = {int(t): f"Phrase {i + 1}" for i, t in enumerate(sorted(project.phrases))}
        # A section name replaces the phrase number it coincides with.
        parts = sections(project)
        if parts["introduction"] is not None:
            self.markers[0] = "Introduction"
            self.markers[parts["stanza"][0]] = "Stanza"
        if parts["refrain"] is not None:
            self.markers[parts["refrain"][0]] = "Refrain"
        self.key_count, self.signature = _key(project.tonic, project.mode)
        self.gutter = 140 + 7 * abs(self.key_count)
        actual = max((sum(e.duration for e in seq) for seq in tracks.values()), default=0)
        bar = max(1, project.bar_ticks)
        first = project.pickup or bar
        self.bars = [0, first]
        while self.bars[-1] < actual:
            self.bars.append(self.bars[-1] + bar)
        stop = self.bars[-1]
        points = set(self.bars) | {t for t in self.chords if 0 <= t <= stop}
        points.update(t for t in self.proposed if 0 <= t <= stop)
        points.update(t for t in self.markers if 0 <= t <= stop)
        for voice in VOICES:
            self.glyphs[voice], self.starts[voice] = self._engrave(voice, tracks.get(voice, []), points)
        if proposal is not None:
            for voice, events in proposal.voices.items():
                written = {g.tick: g.pitch for g in self.glyphs[voice]}
                self.ghosts[voice] = [g for g in self._engrave(voice, events, points, plain=True)[0]
                                      if g.pitch is not None and written.get(g.tick) != g.pitch]
        self.ticks = sorted(points)
        self.xs = [float(self.gutter + 23)]
        bars = set(self.bars)
        for left, right in zip(self.ticks, self.ticks[1:]):
            room = 21
            if left in self.markers:
                room = max(room, 7 * len(self.markers[left]) + 12)
            for label in (self.chords.get(left), self.proposed.get(left, ("",))[0]):
                if label:
                    room = max(room, min(100, 7 * len(label) + 9))
            gap = max(room, (right - left) / PPQ * 43)
            self.xs.append(self.xs[-1] + gap + (14 if right in bars else 0))
        self.coords = dict(zip(self.ticks, self.xs))
        self.content_width = int(self.xs[-1] + 12)
        self.setMinimumWidth(self.content_width)
        self.updateGeometry()
        self.update()

    def _engrave(self, voice, events, points, plain=False):
        """The symbols for one voice and the tick each event starts at.

        Notes are cut at barlines. `points` collects every tick that needs a
        horizontal position. A plain voice carries no scale degrees, fermatas
        or lock marks; that is how a suggestion is drawn.
        """
        project = self.project
        melody = voice == project.melody and not plain
        glyphs, starts = [], []
        now = 0
        states = {}
        previous_bar = -1
        for i, event in enumerate(events):
            starts.append(now)
            end = now + event.duration
            at = now
            pitch = event.pitch if not event.rest else None
            if pitch is not None:
                letter, alter, octave = _spelled(pitch, event.spelling, project.tonic, project.mode)
                step = (octave + int(voice == "T")) * 7 + LETTERS.index(letter)
            else:
                step = (2 * 7 + 4 if voice == "B" else 4 * 7 + 2) + 4
            while at < end:
                measure = bisect_right(self.bars, at) - 1
                if measure != previous_bar:
                    states = {}
                    previous_bar = measure
                boundary = min(end, self.bars[measure + 1])
                for value, base, dotted in _symbols(boundary - at):
                    continued = bool((at > now or event.tie) and not event.rest)
                    sign = ""
                    label = ""
                    if pitch is not None and not continued:
                        active = states.get((letter, octave), self.signature.get(letter, 0))
                        if alter != active:
                            sign = {0: "♮", 1: "♯", -1: "♭", 2: "♯♯", -2: "♭♭"}.get(alter, "")
                        states[(letter, octave)] = alter
                        if melody:
                            spelled = letter + ("#" * alter if alter >= 0 else "b" * -alter) + str(octave)
                            label = str(degree(pitch, project.tonic, project.mode, spelled))
                    hold = project.fermatas.get(now, 0.0) if melody and at == now else 0.0
                    glyphs.append(_Glyph(at, at + value, i, base, dotted, event.rest, pitch, step, sign,
                                         continued, label, hold,
                                         event.locked and not plain and not continued))
                    points.add(at)
                    points.add(at + value)
                    at += value
            now = end
        return glyphs, starts

    def sizeHint(self):
        return QSize(self.content_width, FIRST_TOP + 3 * ROW + 65)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.first_top = min(FIRST_TOP, max(MIN_TOP, self.height() - 3 * 75 - 60))
        self.row_gap = min(ROW, max(75, (self.height() - self.first_top - 60) // 3))

    def _step_y(self, voice, step, top):
        bottom = 2 * 7 + 4 if voice == "B" else 4 * 7 + 2
        return top + SPACE * 4 - (step - bottom) * SPACE / 2

    def _clef(self, p, bass, x, top, tenor=False):
        key = "bass" if bass else "treble"
        if key not in self.clefs:
            code = 0x1D122 if bass else 0x1D11E
            fonts = set(QFontDatabase.families())
            path = QPainterPath()
            for family in ("Bravura Text", "Noto Music", "Segoe UI Symbol", "Apple Symbols",
                           "FreeSerif", "Symbola", "Bravura"):
                if family not in fonts:
                    continue
                font = QFont(family)
                font.setPixelSize(72)
                raw = QRawFont.fromFont(font)
                if raw.isValid() and raw.supportsCharacter(code):
                    glyphs = raw.glyphIndexesForString(chr(code))
                    if glyphs and glyphs[0]:
                        path = raw.pathForGlyph(glyphs[0])
                        break
            self.clefs[key] = path
        path = self.clefs[key]
        if not path.isEmpty():
            bounds = path.boundingRect()
            height = SPACE * (3.2 if bass else 7.1)
            scale = height / bounds.height()
            anchor = top + (SPACE if bass else 3 * SPACE)
            y = anchor - height * (0.28 if bass else 0.64)
            transform = QTransform()
            transform.translate(x, y)
            transform.scale(scale, scale)
            transform.translate(-bounds.left(), -bounds.top())
            p.fillPath(transform.map(path), INK)
        else:
            # Portable drawn clefs for systems whose installed fonts lack music glyphs.
            p.save()
            p.translate(x, top)
            p.setPen(QPen(INK, 2.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if bass:
                curve = QPainterPath(QPointF(2, 10))
                curve.cubicTo(0, 2, 14, -4, 16, 6)
                curve.cubicTo(19, 16, 9, 23, 1, 26)
                p.drawPath(curve)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(INK)
                p.drawEllipse(QPointF(4.0, 8.6), 3.1, 3.1)
                for y in (4.5, 13.5):
                    p.drawEllipse(QPointF(22, y), 1.55, 1.55)
            else:
                curve = QPainterPath(QPointF(11, 32))
                curve.cubicTo(2, 26, 10, 16, 17, 22)
                curve.cubicTo(25, 29, 18, 39, 9, 35)
                curve.cubicTo(-4, 29, 0, 19, 9, 11)
                curve.cubicTo(15, 5, 22, -6, 16, -13)
                curve.cubicTo(5, -5, 12, 10, 13, 21)
                curve.lineTo(17, 44)
                curve.cubicTo(20, 55, 5, 56, 7, 47)
                p.drawPath(curve)
                p.setBrush(INK)
                p.drawEllipse(QPointF(8.5, 47), 2.25, 2.25)
            p.restore()
        if tenor:
            p.setFont(_font(9, True))
            p.setPen(INK)
            p.drawText(QPointF(x + 9, top + SPACE * 6.6), "8")

    def _draw_header(self, p, left):
        gutter = left + self.gutter
        p.fillRect(QRectF(left, 0, self.gutter, self.height()), PAPER)
        p.setPen(QPen(QColor("#d7dfd8"), 1))
        _line(p, gutter - 1, 11, gutter - 1, self.first_top + 3 * self.row_gap + 4 * SPACE + 15)
        p.setFont(_font(10, True))
        p.setPen(MUTED)
        p.drawText(QPointF(left + 12, self.first_top - 12), "VOICE")
        for n, voice in enumerate(VOICES):
            top = self.first_top + n * self.row_gap
            p.setPen(QPen(GUIDE, 0.85))
            for line in range(5):
                y = top + line * SPACE
                _line(p, left + 68, y, gutter, y)
            if self.selection[0] == voice:
                p.fillRect(QRectF(left + 1, top + 7, 3, 23), TEAL)
            p.setFont(_font(13, self.selection[0] == voice))
            p.setPen(TEAL if self.selection[0] == voice else INK)
            p.drawText(QPointF(left + 11, top + 24), LABELS.get(voice, voice))
            bass = voice == "B"
            self._clef(p, bass, left + 71, top, voice == "T")
            # Positions measured downward in half-spaces from the top line.
            rows = [0, 3, -1, 2, 5, 1, 4] if self.key_count > 0 else [4, 1, 5, 2, 6, 3, 7]
            for i, row in enumerate(rows[:abs(self.key_count)]):
                cy = top + (row + (2 if bass else 0)) * SPACE / 2
                self._accidental(p, "♯" if self.key_count > 0 else "♭", left + 102 + i * 7, cy, INK)
            p.setPen(INK)
            p.setFont(_font(18, True))
            x = gutter - 25
            p.drawText(QRectF(x, top - 2, 22, 21), Qt.AlignmentFlag.AlignCenter, str(self.project.numerator))
            p.drawText(QRectF(x, top + 16, 22, 21), Qt.AlignmentFlag.AlignCenter, str(self.project.denominator))

    @staticmethod
    def _accidental(p, sign, x, y, color):
        p.save()
        for i, symbol in enumerate(sign):
            px = x + (i - (len(sign) - 1) / 2) * 7
            p.setPen(QPen(color, 1.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if symbol == "♯":
                _line(p, px - 1.7, y - 7, px - 1.7, y + 8)
                _line(p, px + 1.7, y - 8, px + 1.7, y + 7)
                p.setPen(QPen(color, 2))
                for dy in (-2.4, 2.4):
                    _line(p, px - 3.8, y + dy + 1, px + 3.8, y + dy - 1)
            elif symbol == "♭":
                _line(p, px - 1.6, y - 10, px - 1.6, y + 3.7)
                curve = QPainterPath(QPointF(px - 1.6, y - 1.6))
                curve.cubicTo(px + 5.8, y - 7, px + 5.0, y - 0.1, px - 1.6, y + 3.7)
                curve.cubicTo(px + 2.4, y + 0.1, px + 3.7, y - 4.4, px - 1.6, y - 1.6)
                p.fillPath(curve, color)
            else:
                _line(p, px - 2.1, y - 8, px - 2.1, y + 3.5)
                _line(p, px + 2.1, y - 3.5, px + 2.1, y + 8)
                p.setPen(QPen(color, 1.8))
                _line(p, px - 2.1, y - 2, px + 2.1, y - 3.5)
                _line(p, px - 2.1, y + 3.5, px + 2.1, y + 2)
        p.restore()

    @staticmethod
    def _rest(p, x, top, base, ink):
        y = top + 2 * SPACE
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        if base >= 2 * PPQ:
            p.drawRect(QRectF(x - 5, top + SPACE if base >= 4 * PPQ else y - 4, 10, 4))
        elif base == PPQ:
            path = QPainterPath(QPointF(x - 3.5, y - 11))
            path.lineTo(x + 4, y - 4)
            path.lineTo(x + 0.2, y + 1)
            path.lineTo(x + 4, y + 6)
            path.cubicTo(x - 4, y + 2, x - 4, y + 7, x, y + 12)
            path.cubicTo(x - 9, y + 6, x - 6, y + 0.5, x, y + 2)
            path.lineTo(x - 4, y - 3)
            path.lineTo(x, y - 7)
            path.closeSubpath()
            p.drawPath(path)
        else:
            count, value = 0, PPQ
            while value > base:
                count += 1
                value //= 2
            head = y - 5 - (count - 1) * 3
            p.setPen(QPen(ink, 1.45))
            _line(p, x + 4, head, x - 1, head + 14 + (count - 1) * 4)
            for i in range(count):
                yy = head + i * 4
                dx = -i * 0.9
                path = QPainterPath(QPointF(x + 4 + dx, yy))
                path.quadTo(x + dx, yy + 3.7, x - 2.5 + dx, yy + 1)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
                p.setBrush(ink)
                p.drawEllipse(QPointF(x - 3 + dx, yy), 1.6, 1.6)

    def _draw_glyph(self, p, voice, top, glyph, x, ink=None):
        if ink is None:
            ink = INK if glyph.rest or glyph.pitch is not None else QColor("#749089")
        middle = top + 2 * SPACE
        y = self._step_y(voice, glyph.step, top)
        if glyph.rest:
            self._rest(p, x, top, glyph.base, ink)
            y = middle
        else:
            p.setPen(QPen(ink, 1))
            if y <= top - SPACE:
                for ledger in range(1, int((top - y) // SPACE) + 1):
                    _line(p, x - 7, top - ledger * SPACE, x + 7, top - ledger * SPACE)
            if y >= top + 5 * SPACE:
                for ledger in range(5, int((y - top) // SPACE) + 1):
                    _line(p, x - 7, top + ledger * SPACE, x + 7, top + ledger * SPACE)
            if glyph.sign:
                self._accidental(p, glyph.sign, x - (13 if len(glyph.sign) == 1 else 17), y, ink)
            solid = glyph.base < 2 * PPQ
            whole = glyph.base >= 4 * PPQ
            p.save()
            p.translate(x, y)
            p.rotate(-14 if not whole else 4)
            p.setPen(QPen(ink, 1.45 if not whole else 1.9))
            p.setBrush(ink if solid else PAPER)
            if glyph.pitch is None:
                path = QPainterPath(QPointF(-5, 0))
                path.lineTo(0, -3.7)
                path.lineTo(5, 0)
                path.lineTo(0, 3.7)
                path.closeSubpath()
                p.drawPath(path)
            else:
                p.drawEllipse(QRectF(-5.6 if whole else -4.8, -3.25, 11.2 if whole else 9.6, 6.5))
            p.restore()
            if not whole:
                up = y > middle
                orient = -1 if up else 1
                sx = x + (4.55 if up else -4.55)
                tip = y + orient * (27 + (4 if glyph.base <= PPQ // 8 else 0))
                p.setPen(QPen(ink, 1.35))
                _line(p, sx, y, sx, tip)
                base = PPQ
                while base > glyph.base and base > 1:
                    path = QPainterPath(QPointF(sx, tip))
                    path.cubicTo(sx + 1, tip - orient * 6, sx + 11, tip - orient * 9, sx + 6, tip - orient * 16)
                    path.cubicTo(sx + 9, tip - orient * 8, sx + 2, tip - orient * 8, sx, tip - orient * 4)
                    path.closeSubpath()
                    p.fillPath(path, ink)
                    tip -= orient * 4.5
                    base //= 2
        if glyph.dotted:
            dot_y = y - SPACE / 2 if abs((y - top) / SPACE - round((y - top) / SPACE)) < 0.1 else y
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            p.drawEllipse(QPointF(x + 9.5, dot_y), 1.55, 1.55)
        if glyph.locked:
            # A small padlock under the note: set by hand, kept by the harmonizer.
            shackle = QPainterPath(QPointF(x + 7.6, y + 8))
            shackle.cubicTo(x + 7.6, y + 4.2, x + 11.4, y + 4.2, x + 11.4, y + 8)
            p.setPen(QPen(TEAL, 1.1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(shackle)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(TEAL)
            p.drawRect(QRectF(x + 6.5, y + 7.5, 6, 4.5))
        label_top = min(top - 27, y - (21 if y <= middle else 47))
        if glyph.degree:
            p.setFont(_font(12, True))
            p.setPen(TEAL)
            p.drawText(QRectF(x - 18, label_top, 36, 17), Qt.AlignmentFlag.AlignCenter, glyph.degree)
        if glyph.fermata:
            # An arc with a dot under it, just above the scale degree (or the staff, for a rest).
            base = (label_top if glyph.degree else top - 12) + 2.5
            arc = QPainterPath(QPointF(x - 7.5, base))
            arc.cubicTo(x - 7.5, base - 8.5, x + 7.5, base - 8.5, x + 7.5, base)
            arc.cubicTo(x + 5.8, base - 6.3, x - 5.8, base - 6.3, x - 7.5, base)
            p.fillPath(arc, INK)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(INK)
            p.drawEllipse(QPointF(x, base - 1.5), 1.4, 1.4)
        return y

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = event.rect()
        p.fillRect(area, PAPER)
        if self.project is None:
            return
        left = self.view.horizontalScrollBar().value()
        visible_left = left + self.gutter
        right = left + self.view.viewport().width()
        staff_end = self.xs[-1] - 14
        p.setPen(QPen(QColor("#c4cec7"), 0.8))
        for n, voice in enumerate(VOICES):
            top = self.first_top + n * self.row_gap
            if self.selection[0] == voice:
                p.fillRect(QRectF(0, top - 13, self.width(), 63), QColor("#f2f8f3"))
            p.setPen(QPen(GUIDE, 0.85))
            for k in range(5):
                _line(p, self.gutter, top + k * SPACE, staff_end, top + k * SPACE)
        for i, tick in enumerate(self.bars):
            x = self.coords[tick] - (23 if i == 0 else 14)
            if not visible_left - 2 <= x <= right + 12:
                continue
            p.setPen(QPen(QColor("#b1bdb4"), 1))
            _line(p, x, self.first_top, x, self.first_top + 3 * self.row_gap + 4 * SPACE)
            if i + 1 < len(self.bars):
                number = i if self.project.pickup else i + 1
                caption = "Pickup" if self.project.pickup and i == 0 else str(number)
                p.setFont(_font(11, True))
                p.setPen(MUTED)
                p.drawText(QPointF(x + 5, 18), caption)
        p.setFont(_font(11, True))
        for tick, label in self.markers.items():
            x = self.coords.get(tick)
            if x is not None and visible_left - 50 <= x <= right:
                p.setPen(TEAL)
                p.drawText(QPointF(x, 34), label)
        for tick, label in self.chords.items():
            x = self.coords.get(tick)
            if x is not None and visible_left - 70 <= x <= right:
                # A chord the user chose is underlined; the harmonizer keeps it.
                p.setFont(_font(15, True, tick in self.pinned))
                p.setPen(ALERT if label == UNKNOWN else INK)
                p.drawText(QPointF(x - 4, CHORD_ROW), label)
        for tick, (label, pin) in self.proposed.items():
            x = self.coords.get(tick)
            if x is not None and visible_left - 70 <= x <= right:
                p.setFont(_font(14, True, pin))
                p.setPen(PREVIEW)
                p.drawText(QPointF(x - 4, CHORD_ROW + 15), label)
        for row, voice in enumerate(VOICES):
            top = self.first_top + row * self.row_gap
            written = {g.tick: g for g in self.glyphs[voice]}
            previous = None
            for g in self.ghosts[voice]:
                x = self.coords[g.tick]
                if x > right + 32:
                    break
                if x >= visible_left - 26:
                    beside = written.get(g.tick)
                    # Next to a note it would sit on or touch, the suggested note moves aside.
                    if beside is not None and beside.pitch is not None and abs(beside.step - g.step) <= 1:
                        x += 11
                    self._draw_glyph(p, voice, top, g, x, PREVIEW)
                    if previous is not None and g.tied:
                        self._tie(p, voice, top, previous, g, PREVIEW)
                previous = g
            previous = None
            for g in self.glyphs[voice]:
                x = self.coords[g.tick]
                if x > right + 32:
                    if previous is not None and g.tied:
                        self._tie(p, voice, top, previous, g)
                    break
                if x >= visible_left - 26:
                    if (voice, g.index) == self.selection:
                        p.setPen(QPen(QColor("#64a28d"), 1.05))
                        p.setBrush(QColor(218, 238, 227, 140))
                        box_y = self._step_y(voice, g.step, top) if not g.rest else top + 2 * SPACE
                        p.drawRoundedRect(QRectF(x - 10, box_y - 9, 20, 18), 5, 5)
                    self._draw_glyph(p, voice, top, g, x)
                    if previous is not None and g.tied:
                        self._tie(p, voice, top, previous, g)
                previous = g
        self._draw_header(p, left)

    def _tie(self, p, voice, top, previous, current, ink=INK):
        if previous.rest or previous.pitch != current.pitch:
            return
        y = self._step_y(voice, previous.step, top)
        side = 1 if y > top + 2 * SPACE else -1
        x1 = self.coords[previous.tick] + 5.5
        x2 = self.coords[current.tick] - 5.5
        if x2 <= x1:
            return
        y += side * 5
        middle = (x1 + x2) / 2
        height = side * min(12, 2 + (x2 - x1) / 5)
        path = QPainterPath(QPointF(x1, y))
        path.quadTo(middle, y + height, x2, y)
        path.quadTo(middle, y + height + side * 2.2, x1, y)
        p.fillPath(path, ink)

    def mousePressEvent(self, event):
        if self.project is None or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pos = event.position()
        row = round((pos.y() - self.first_top - 2 * SPACE) / self.row_gap)
        if not 0 <= row < len(VOICES):
            return
        voice = VOICES[row]
        idx = bisect_right(self.xs, pos.x() + 7) - 1
        tick = self.ticks[max(0, min(idx, len(self.ticks) - 1))]
        event_index = max(0, bisect_right(self.starts[voice], tick) - 1)
        if pos.x() < self.view.horizontalScrollBar().value() + self.gutter:
            event_index = max(0, min(self.selection[1], len(self.starts[voice]) - 1))
        self.selection = (voice, event_index)
        self.update()
        self.view.selected.emit(voice, event_index)


class StaffView(QScrollArea):
    """Horizontally aligned interactive score with an internally frozen clef column."""
    selected = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setAccessibleName("SATB score")
        self.canvas = _Paper(self)
        self.setWidget(self.canvas)
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.canvas.update())

    def set_score(self, project, proposal=None):
        """Show the displayed harmonization of a project, with a pending suggestion over it."""
        self.canvas.rebuild(project, proposal)

    def set_selection(self, voice, index):
        canvas = self.canvas
        if voice not in VOICES:
            return
        canvas.selection = (voice, int(index))
        if canvas.project is not None and 0 <= index < len(canvas.starts[voice]):
            x = int(canvas.coords[canvas.starts[voice][index]])
            hscroll = self.horizontalScrollBar()
            if x < hscroll.value() + canvas.gutter + 17:
                hscroll.setValue(x - canvas.gutter - 26)
            elif x > hscroll.value() + self.viewport().width() - 24:
                hscroll.setValue(x - self.viewport().width() + 52)
        top = canvas.first_top + VOICES.index(voice) * canvas.row_gap
        vscroll = self.verticalScrollBar()
        if top - 38 < vscroll.value():
            vscroll.setValue(max(0, top - 80))
        elif top + SPACE * 4 + 28 > vscroll.value() + self.viewport().height():
            vscroll.setValue(top + SPACE * 4 + 30 - self.viewport().height())
        canvas.update()
