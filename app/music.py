"""RTTTL songs and the moves that play them. The same results as oc-jukebox on the Creator (src/oc_jukebox.c), line by line.

The sound of a stepper follows its step rate: speed [mm/s] = frequency [Hz] * mm per full step. On CoreXY a move along X or along Y turns
both motors at the same speed, so every note is one straight move; consecutive notes turn by 90 degrees and draw squares inside a
safe window, or go back and forth on one axis only. The bed is the second voice: its motor plays the bass with moves of a few mm, in
the same G1 as the melody, so that Klipper keeps the two voices together."""
import math
import re

MAX_SONG, MAX_NOTES = 16384, 3000
LENGTHS = (1, 2, 4, 8, 16, 32)
SEMI = {"a": 9, "b": 11, "c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "h": 11}
NOTE = re.compile(r"(\d*)([a-hA-HpP])(#?)(\.?)(\d?)(\.?)(?=[\s,]|$)", re.A)
SPACE = " \t\n\r\v\f"


def frequency(midi):
    return 440 * 2 ** ((midi - 69) / 12)


def notes(text, length, octave, what):
    """[(midi or None for a rest, beats in quarters)]"""
    out, p = [], 0
    while p < len(text):
        if text[p] in SPACE + ",":
            p += 1
            continue
        m = NOTE.match(text, p)
        dur = int(m[1][:9] or length) if m else 0
        octv = int(m[5] or octave) if m else 0
        if dur not in LENGTHS or not 2 <= octv <= 8:
            raise ValueError("%s: note %d not valid near '%.8s'" % (what, len(out) + 1, text[p:]))
        if len(out) == MAX_NOTES:
            raise ValueError("%s: too many notes (max %d)" % (what, MAX_NOTES))
        k = m[2].lower()
        out.append((None if k == "p" else 12 * (octv + 1) + SEMI[k] + bool(m[3]), 4.0 / dur * (1.5 if m[4] or m[6] else 1)))
        p = m.end()
    if not any(n[0] is not None for n in out):
        raise ValueError("%s: no notes" % what)
    return out


class Song:
    """RTTTL, plus an optional fourth part: the bass for the bed (name:header:melody:bass, octave 4 if not given)"""

    def __init__(self, text):
        parts = text.lstrip(SPACE).split(":", 3)
        if len(parts) < 3:
            raise ValueError("not RTTTL (name:d=4,o=5,b=120:notes)")
        self.name, head = parts[0][:127].rstrip(SPACE), {"d": 4, "o": 6, "b": 63}
        rest = parts[1]
        while rest:
            m = re.match(r"([dobDOB])=\s*([+-]?\d{0,9})", rest, re.A)
            if m:
                head[m[1].lower()] = int(m[2]) if m[2].strip("+-") else 0
                rest = rest[m.end():]
            elif rest[0] in SPACE + ",":
                rest = rest[1:]
            else:
                raise ValueError("bad header near '%.8s'" % rest)
        if head["d"] not in LENGTHS or not 2 <= head["o"] <= 8 or not 20 <= head["b"] <= 900:
            raise ValueError("header out of range (d=1..32, o=2..8, b=20..900)")
        self.bpm = head["b"]
        self.melody = notes(parts[2], head["d"], head["o"], "melody")
        self.bass = []
        if len(parts) > 3 and parts[3].strip(SPACE + ","):
            self.bass = notes(parts[3], head["d"], 4, "bass")


def move_len(v, t, a):
    """Length of a move that starts and ends at rest, lasts t and cruises at v when there is time for it"""
    return a * t * t / 4 if t < 2 * v / a else v * (t - v / a)


def pos_at(v, t, a, q):
    """Distance covered after time q by a move of length move_len(v, t, a)"""
    ta = min(v / a, t / 2)
    vp = a * ta
    if q <= 0:
        return 0
    if q >= t:
        return vp * (t - ta)
    if q < ta:
        return a * q * q / 2
    if q <= t - ta:
        return vp * (q - ta / 2)
    return vp * (t - ta) - a * (t - q) * (t - q) / 2


class Bass:
    """The notes of the bass as (end time, speed of the bed; 0 = rest)"""

    def __init__(self, line=()):
        self.line, self.i, self.now = list(line), 0, 0.0

    def take(self, t):
        """The next t seconds, split where the bass changes: [(end, speed)]"""
        t0 = start = self.now
        t1, out, line = start + t, [], self.line
        while len(out) < 63:
            while self.i < len(line) and line[self.i][0] <= t0 + 0.002:
                self.i += 1
            speed = line[self.i][1] if self.i < len(line) else 0
            if self.i >= len(line) or line[self.i][0] >= t1 - 0.002:
                break
            t0 = line[self.i][0]
            out.append((t0 - start, speed))
        self.now = t1
        out.append((t, speed))
        return out


class Rig:
    """Where the head and the bed are, and how they may move"""

    def __init__(self):
        self.x0 = self.x1 = self.y0 = self.y1 = self.x = self.y = 0.0
        self.step_mm = self.accel = self.vmax = 0.0
        self.z0 = self.z1 = self.z = self.zstep_mm = self.zaccel = self.zvmax = 0.0        # zstep_mm 0: no bass
        self.zdir, self.k, self.last, self.axis = -1, 0, 0, 0       # k: side of the square: +X +Y -X -Y

    def bed(self, length):
        """The bed turns at every move; it goes on in the same direction only if there is no room. 0: no room at all"""
        for d in (-self.zdir, self.zdir):
            if self.z0 <= self.z + d * length <= self.z1:
                self.zdir = d
                return d
        return 0

    def note(self, out, v, t, bass):
        """t seconds with the melody at speed v (0 = rest) and the bass"""
        if v <= 0:
            t0 = 0
            for end, vz in bass.take(t):
                d = move_len(vz, end - t0, self.zaccel) if vz > 0 else 0
                way = self.bed(d) if d > 0.02 else 0
                if way:
                    self.z += way * d
                    out.append("G1 Z%.4f F%.2f" % (self.z, vz * 60))
                else:
                    out.append("G4 P%.0f" % ((end - t0) * 1000))
                t0 = end
            return
        wx, wy = self.x1 - self.x0, self.y1 - self.y0
        half, n = (wx if self.axis == 1 else wy if self.axis == 2 else min(wx, wy)) / 2, 1
        while move_len(v, t / n, self.accel) > half:
            n += 1
        for _ in range(n):
            y = self.axis == 2 if self.axis else self.k & 1
            start, lo, hi = (self.y, self.y0, self.y1) if y else (self.x, self.x0, self.x1)
            a, dz, p0, pieces = self.accel, 0, 0, bass.take(t / n)
            for _, vz in pieces:            # Klipper slows down moves that would pass the Z acceleration limit
                if vz > 0:
                    a = min(a, self.zaccel * v / vz)
            d = move_len(v, t / n, a)
            if d < 0.05:
                continue
            for end, vz in pieces:
                p1 = pos_at(v, t / n, a, end)
                dz += (p1 - p0) * vz / v
                p0 = p1
            zd = self.bed(dz) if dz > 0 else 0
            way = (-1 if self.last > 0 else 1) if self.axis else 1 if self.k < 2 else -1
            if start + way * d < lo or start + way * d > hi:        # the other way always fits: d <= half the window
                way = -way
            # same way as the note before: stop in between, or the two notes would run together
            if self.axis and way == self.last:
                out.append("G4 P1")
            self.last, p0 = way, 0
            for end, vz in pieces:
                p1 = pos_at(v, t / n, a, end)
                ratio, at = vz / v if zd else 0, start + way * p1
                line = "G1 %s%.3f" % ("Y" if y else "X", at)
                if ratio > 0:
                    self.z += zd * (p1 - p0) * ratio
                    line += " Z%.4f" % self.z
                out.append(line + " F%.1f" % (v * math.sqrt(1 + ratio * ratio) * 60))
                p0 = p1
            if y:
                self.y = at
            else:
                self.x = at
            self.k = self.k + 1 & 3
