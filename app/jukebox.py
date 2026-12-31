#!/usr/bin/env python3
"""OC Tunneled Jukebox: melodies with the X/Y motors of the Creator 5, and a bass line with the bed. For the SBC, Python standard
library only. Songs, page and settings are here; the moves go to the Klipper in use, through its Moonraker: the one of this SBC in
tunneled mode, the one of the printer in SoC mode. Nothing runs on the printer.

A song is streamed in chunks of about 1 s. Before each one it is checked that no print started, that nobody else moved the head and
that the printer has not changed mode.

usage: jukebox.py [--port N] [--dir PLUGIN_DIR]     the service (page on port 8794)
       jukebox.py --import                          copies songs and settings of the oc-jukebox of the printer, if there are none
       jukebox.py --uninstall                       takes the page off the touchscreen"""
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from music import MAX_SONG, Bass, Rig, Song, frequency  # noqa: E402
from printer import MoonError, OPENER, Printer, moon  # noqa: E402

VERSION = "1.2.0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("OC_JUKEBOX_PORT") or 8794)
DATA = os.environ.get("OC_JUKEBOX_DATA") or os.path.expanduser("~/printer_data/oc_jukebox_data")
MAX_BODY, MAX_SONGS = 256 * 1024, 300
CHUNK_S = 1.0               # music sent with each request
Z_ROOM = 30.0               # height of the space in which the bed plays
LOUD_PCT = 50               # current bandwidth of the motor drivers while playing: louder steps
EDGE_MM = 15.0              # the window always stays this far from the axis limits
X_HARD_MAX = 245.0          # tool docks: the head approaches them from X250
STOP = threading.Event()

# name: (default, lowest, highest); y_max and x_max also depend on the others
SETTINGS = {"x_min": (50.0, 30, X_HARD_MAX - 60), "x_max": (220.0, 0, X_HARD_MAX), "y_min": (45.0, 20, 160), "y_max": (205.0, 0, 240),
            "z_drop": (50, 10, 150), "accel": (8000, 1000, 20000), "vmax": (320, 60, 500), "tempo": (100, 50, 200), "octave": (0, -2, 2),
            "home": (1, 0, 1), "bass": (1, 0, 1), "bass_oct": (0, -1, 1), "loud": (1, 0, 1), "motors_off": (1, 0, 1), "axis": (0, 0, 2)}


def log(text):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + text, flush=True)


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write(path, text):
    with open(path + ".new", "w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def num(v, default=0.0):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return v if v - v == 0 else default


class Wrong(ValueError):
    def __init__(self, text, code=400):
        super().__init__(text)
        self.code = code


class Halt(Exception):
    """Stop was pressed"""


# ---------------------------------------------------------------- settings: settings.conf is the one of oc-jukebox

class Settings:
    def __init__(self):
        self.path = os.path.join(DATA, "settings.conf")
        self.now, self.apikey = {k: v[0] for k, v in SETTINGS.items()}, ""
        self.change(dict(line.split("=", 1) for line in (read(self.path) or "").splitlines() if "=" in line))

    def change(self, new):
        s = self.now
        for k, (default, low, high) in SETTINGS.items():
            v = min(max(num(new.get(k), s[k]), low), high)
            s[k] = v if isinstance(default, float) else int(v)
        s["x_max"], s["y_max"] = max(s["x_max"], s["x_min"] + 60), max(s["y_max"], s["y_min"] + 60)
        key = new.get("apikey")
        if key is not None and key != "********":
            self.apikey = re.sub(r"[^\x21-\x7e]", "", key)[:127]

    def save(self):
        write(self.path, "".join("%s=%g\n" % (k, v) for k, v in self.now.items()) + "apikey=%s\n" % self.apikey)


# ---------------------------------------------------------------- songs: id = u-<file>

class Songs:
    ID = re.compile(r"u-[a-z0-9_-]{1,68}")

    def __init__(self, root):
        self.edited = lambda: None              # the touchscreen: the songs have changed
        self.folder, self.lock = os.path.join(DATA, "songs"), threading.RLock()
        os.makedirs(self.folder, exist_ok=True)
        self.seed(os.path.join(root, "songs"))

    def path(self, ident):
        if not self.ID.fullmatch(ident):
            raise Wrong("song not valid")
        return os.path.join(self.folder, ident[2:] + ".rtttl")

    def ids(self):
        names = ("u-" + n[:-6] for n in os.listdir(self.folder) if n.endswith(".rtttl"))
        return sorted(i for i in names if self.ID.fullmatch(i))[:MAX_SONGS]

    def text(self, ident):
        """None if it is not there"""
        try:
            if os.path.getsize(self.path(ident)) > MAX_SONG:
                return None
            return (read(self.path(ident)) or "").rstrip()
        except (Wrong, FileNotFoundError):
            return None

    def seed(self, included):
        """The included songs, each one only once: those changed or deleted by the user stay as they are"""
        path = os.path.join(DATA, "included.txt")
        done = (read(path) or "").split()
        for n in sorted(os.listdir(included)):
            if n.endswith(".rtttl") and n not in done:
                if not os.path.exists(os.path.join(self.folder, n)):
                    write(os.path.join(self.folder, n), read(os.path.join(included, n)))
                done += [n, n + "+bass"]
        write(path, "\n".join(done) + "\n")

    def add(self, text):
        if len(text.encode()) > MAX_SONG - 2:
            raise Wrong("song too long")
        slug = re.sub(r"[^a-z0-9]+", "_", Song(text).name.lower().encode("ascii", "replace").decode())[:47].strip("_") or "song"
        with self.lock:
            if len(self.ids()) >= MAX_SONGS:
                raise Wrong("too many songs (max %d)" % MAX_SONGS)
            for i in range(1, MAX_SONGS + 2):
                ident = "u-" + slug + ("_%d" % i if i > 1 else "")
                if not os.path.exists(self.path(ident)):
                    write(self.path(ident), text + "\n")
                    self.edited()
                    return ident
        raise Wrong("too many songs with this name")

    def load(self, body):
        """One or more songs: a line with two ':' starts a song, other lines continue it. (added, errors)"""
        found, added, errors = [], [], []
        for line in re.split(r"[\r\n]+", body.lstrip("\ufeff")):
            if line.count(":") >= 2 or not found:
                found.append("")
            found[-1] += line.lstrip()
        for text in found:
            if text:
                try:
                    added.append(self.add(text))
                except ValueError as e:
                    errors.append("%.40s: %s" % (text, e))
        if not added and not errors:
            raise Wrong("empty file")
        log("import: %d added, %d refused" % (len(added), len(errors)))
        return added, errors

    def save(self, ident, text):
        if not os.path.exists(self.path(ident)):
            raise Wrong("song not found", 404)
        if len(text.encode()) > MAX_SONG - 2:
            raise Wrong("song too long", 413)
        Song(text)
        write(self.path(ident), text)
        self.edited()

    def delete(self, ident):
        try:
            os.unlink(self.path(ident))
        except FileNotFoundError:
            raise Wrong("song not found", 404) from None
        self.edited()
        log("deleted " + ident)


# ---------------------------------------------------------------- the player

class Player:
    """One song at a time, in a thread of its own"""

    def __init__(self, app):
        self.app, self.lock, self.thread = app, threading.Lock(), None
        self.back = os.path.join(DATA, "restore.json")          # G-code that puts the printer's own values back
        self.state, self.song, self.title, self.error = "idle", "", "", ""
        self.halt = self.skip = False
        self.loop, self.dur, self.started, self.ended = 0, 0.0, 0.0, -1000.0
        self.url, self.key, self.s, self.rig = "", "", {}, None

    def shown(self):
        return {"ok": True, "version": VERSION, "state": self.state, "stopping": self.halt and self.state != "idle",
                "elapsed": round(time.monotonic() - self.started, 1) if self.state == "playing" else 0, "dur": round(self.dur, 1),
                "loop": self.loop, "song": self.song, "title": self.title, "error": self.error}

    def play(self, ident, repeat):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise Wrong("already playing", 409)
            if self.app.songs.text(ident) is None:
                raise Wrong("song not found", 404)
            self.halt = self.skip = False
            self.loop, self.dur, self.error, self.title, self.song, self.state = 0, 0.0, "", "", ident, "checking"
            self.thread = threading.Thread(target=self.run, args=(ident, repeat), daemon=True)
            self.thread.start()

    def stop(self, wait=0):
        self.halt = True
        if wait and self.thread:
            self.thread.join(wait)

    # ------------------------------------------------------------ the Klipper in use

    def gcode(self, script, timeout=60):
        moon(self.url, "/printer/gcode/script", {"script": script}, timeout, self.key)

    def ask(self, what):
        return moon(self.url, "/printer/objects/query?" + what, None, 20, self.key)["status"]

    @staticmethod
    def printing(st):
        return st["print_stats"]["state"] in ("printing", "paused")

    @staticmethod
    def homed(st):
        return set("xyz") <= set(st["toolhead"].get("homed_axes") or "")

    def guard(self):
        """Before each chunk"""
        if self.halt or STOP.is_set():
            raise Halt
        if self.app.moonraker() != self.url:
            raise Wrong("the printer has changed mode: music stopped")
        r, st = self.rig, self.ask("print_stats=state&toolhead=position,homed_axes")
        pos = st["toolhead"]["position"]
        if self.printing(st):
            r.print_started = True
            raise Wrong("a print started: music stopped")
        if not self.homed(st):
            raise Wrong("motors turned off: music stopped")
        if abs(pos[0] - r.x) > 20 or abs(pos[1] - r.y) > 20:        # 20 mm: room for tool offsets
            raise Wrong("something else moved the head: music stopped")

    def restore(self):
        """Puts limits and motor bandwidth back, if the file says that they were changed: also after a service that was killed.
        If that Moonraker does not answer the file stays, for the next start or the next song."""
        try:
            saved = json.loads(read(self.back) or "null")
            if not saved:
                return
            self.url, self.key = saved["url"], self.app.settings.apikey
            self.gcode(saved["gcode"])
            log("limits restored")
        except MoonError as e:
            log("WARNING: limits not restored (restart Klipper to do it): %s" % e)
            if "does not answer" in str(e):
                return
        except (ValueError, KeyError, TypeError):
            pass
        os.unlink(self.back)

    def keep(self, script):
        write(self.back, json.dumps({"url": self.url, "gcode": script}))

    def louder(self, limits):
        """Always at a standstill (M400 in the same script); not available = play at normal volume."""
        on, off = "M400", ""
        for axis, pct in self.rig.bandwidth.items():
            if pct > LOUD_PCT:
                line = "\nMCLIB_SET_BANDWIDTH STEPPER=stepper_%s PERCENT=%d"
                on, off = on + line % (axis, LOUD_PCT), off + line % (axis, pct)
        if not off:
            log("louder motors not supported here")
            return
        self.keep(limits + off)             # first the way back
        try:
            self.gcode(on)
        except MoonError as e:
            log("normal volume: %s" % e)
            # some motors may have changed: only the bandwidth goes back, the song still needs its limits
            try:
                self.gcode("M400" + off)
            except MoonError:
                pass
            self.keep(limits)

    # ------------------------------------------------------------ before and after

    @staticmethod
    def gear(g):
        """gear_ratio: [[2.4, 1.0], ...] or "2.4:1, ..."; none = 1; 0 if not understood"""
        if not g:
            return 1.0
        n = [float(x) for x in re.findall(r"\d+(?:\.\d*)?(?:e[+-]?\d+)?", g if isinstance(g, str) else json.dumps(g))]
        if len(n) % 2 or 0 in n:
            return 0
        out = 1.0
        for a, b in zip(n[::2], n[1::2]):
            out *= a / b
        return out

    def prepare(self):
        s, r = self.s, self.rig
        st = self.ask("print_stats=state&idle_timeout=state&toolhead")
        homed = self.homed(st)
        if self.printing(st):
            raise Wrong("the printer is printing")
        if (st.get("idle_timeout") or {}).get("state") == "Printing" and time.monotonic() - self.ended > 10:
            raise Wrong("the printer is busy with another command")
        cfg = self.ask("configfile=settings")["configfile"]["settings"]
        sx, printer = cfg.get("stepper_x") or {}, cfg.get("printer") or {}
        rd, fs = num(sx.get("rotation_distance")), num(sx.get("full_steps_per_rotation"), 200)
        r.step_mm = rd / fs if rd > 0 and fs > 0 else 0
        r.accel, r.vmax = min(s["accel"], num(printer.get("max_accel"), s["accel"])), min(s["vmax"], num(printer.get("max_velocity"), s["vmax"]))
        if s["loud"]:
            r.bandwidth = {a: int(min(max(num((cfg.get("mclib stepper_" + a) or {}).get("current_bandwidth")), 0), 400)) for a in "xyz"}
        if s["bass"]:
            sz = cfg.get("stepper_z") or {}
            rd, fs, gear = num(sz.get("rotation_distance")), num(sz.get("full_steps_per_rotation"), 200), self.gear(sz.get("gear_ratio"))
            r.zaccel, r.zvmax = num(printer.get("max_z_accel"), 100), num(printer.get("max_z_velocity"), 5) * 0.9
            if min(rd, fs, gear, r.zaccel, r.zvmax) > 0:
                r.zstep_mm = rd / fs / gear
            else:
                log("bass off: stepper_z not understood")
        if r.step_mm <= 0 or r.accel < 100 or r.vmax < 10:
            raise Wrong("stepper_x rotation_distance not found in the Klipper config")
        self.halted()
        if s["home"] or not homed:
            self.state = "homing"
            self.gcode("G28", 300)
            self.halted()
            homed = False
        st = self.ask("print_stats=state&toolhead")
        if self.printing(st) or not self.homed(st):
            raise Wrong("a print started" if self.printing(st) else "homing not complete")
        th = st["toolhead"]
        z, low, high = th["position"][2], th["axis_minimum"], th["axis_maximum"]
        zmax = high[2] - 10
        r.x0, r.x1 = max(s["x_min"], low[0] + EDGE_MM), min(s["x_max"], high[0] - EDGE_MM)
        r.y0, r.y1 = max(s["y_min"], low[1] + EDGE_MM), min(s["y_max"], high[1] - EDGE_MM)
        old_accel, old_mcr = num(th.get("max_accel")), num(th.get("minimum_cruise_ratio"), -1)
        if r.x1 - r.x0 < 40 or r.y1 - r.y0 < 40 or old_accel <= 0:
            raise Wrong("movement window too small, check the settings")
        # just homed: lower the bed by z_drop; not homed again: only if it is still high
        zt = max(z, s["z_drop"]) if homed else z + s["z_drop"]
        zt = max(min(zt, zmax), z)
        if r.zstep_mm > 0:
            # the bed plays between zt and zt + Z_ROOM: never closer to the nozzle than zt
            if zmax - Z_ROOM >= s["z_drop"]:
                zt = min(zt, zmax - Z_ROOM)
            else:
                r.zstep_mm = 0
        r.z = r.z0 = zt
        r.z1, r.zdir, r.axis = zt + Z_ROOM, -1, s["axis"]
        r.x, r.y = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        self.state = "moving"
        limits = "M400\nSET_VELOCITY_LIMIT ACCEL=%.3f" % old_accel + (" MINIMUM_CRUISE_RATIO=%.4f" % old_mcr if old_mcr >= 0 else "")
        self.keep(limits)
        r.prepared = True
        self.gcode("SAVE_GCODE_STATE NAME=OC_JUKEBOX\nM220 S100\nG90\nG1 Z%.2f F600\nG1 X%.2f Y%.2f F6000\nM400\nSET_VELOCITY_LIMIT ACCEL=%.0f"
                   % (zt, r.x, r.y, r.accel) + (" MINIMUM_CRUISE_RATIO=0" if old_mcr >= 0 else ""), 120)
        if s["loud"]:
            self.louder(limits)

    def halted(self):
        if self.halt or STOP.is_set():
            raise Halt

    def cleanup(self, off):
        """off: also turn the motors off (only after a normal end or Stop)"""
        if not self.rig.prepared:
            return
        if not self.rig.print_started:      # a print that just started keeps its own G-code state
            try:
                self.gcode("M400\nRESTORE_GCODE_STATE NAME=OC_JUKEBOX")
            except MoonError as e:
                log("G-code state not restored: %s" % e)
        self.restore()
        if off:
            try:
                self.gcode("M84")
            except MoonError as e:
                log("motors not turned off: %s" % e)

    # ------------------------------------------------------------ playing

    def one(self, ident):
        s, r, text = self.s, self.rig, self.app.songs.text(ident)
        if text is None:
            raise Wrong(ident + ": song not found")
        try:
            song = Song(text)
        except ValueError as e:
            raise Wrong("%s: %s" % (ident, e)) from None
        beat = 60.0 / song.bpm * 100 / s["tempo"]
        top, shift = max(m or 0 for m, _ in song.melody), s["octave"] * 12
        while frequency(top + shift) * r.step_mm > r.vmax:
            shift -= 12
        line = []
        if song.bass and r.zstep_mm > 0:
            low, bs, end = max(m or 0 for m, _ in song.bass), s["bass_oct"] * 12, 0
            while frequency(low + bs) * r.zstep_mm > r.zvmax:
                bs -= 12
            for m, beats in song.bass:
                end += beats * beat
                line.append((end, 0 if m is None else frequency(m + bs) * r.zstep_mm))
        bass = Bass(line)
        self.song, self.title, self.dur = ident, song.name, sum(b for _, b in song.melody) * beat
        self.started, self.state = time.monotonic(), "playing"
        log("playing %s: %d notes, bass %d, %.1f s, octave %+d, top %.0f mm/s"
            % (ident, len(song.melody), len(line), self.dur, shift // 12, frequency(top + shift) * r.step_mm))
        out, chunk, limit = ["G90"], 0, CHUNK_S * 1.5
        for i, (m, beats) in enumerate(song.melody):
            t = beats * beat
            if chunk == 0:
                self.guard()                # r.x, r.y: where the last chunk ended
            r.note(out, 0 if m is None else frequency(m + shift) * r.step_mm, t, bass)
            chunk += t
            if chunk >= limit or i == len(song.melody) - 1:
                self.gcode("\n".join(out))
                out, chunk, limit = ["G90"], 0, CHUNK_S
                if self.skip:
                    break

    def run(self, ident, repeat):
        self.rig = r = Rig()
        r.prepared, r.print_started, r.bandwidth = False, False, {}
        self.s, self.key, off = dict(self.app.settings.now), self.app.settings.apikey, True
        try:
            self.restore()                  # of a song that could not do it
            self.url, self.key = self.app.moonraker(), self.app.settings.apikey
            self.prepare()
            while True:
                self.one(ident)
                skipped, self.skip = self.skip, False
                if repeat not in ("one", "all") and not skipped:
                    break
                self.loop += 1
                if repeat == "all" or skipped:
                    ids = self.app.songs.ids()
                    if ids:
                        ident = ids[(ids.index(ident) + 1) % len(ids)] if ident in ids else ids[0]
                self.gcode("G4 P900", 30)
        except Halt:
            pass
        except (Wrong, OSError) as e:
            off, self.error = False, str(e)
        except Exception as e:              # an answer that Klipper never gives: the limits must go back all the same
            off, self.error = False, "%s: %s" % (type(e).__name__, e)
        if self.error:
            log("stopped: " + self.error)
        self.state = "stopping"
        try:
            self.cleanup(off and self.s["motors_off"])
        except OSError as e:
            log("WARNING: %s" % e)
        self.ended, self.state = time.monotonic(), "idle"


# ---------------------------------------------------------------- the page

class App:
    def __init__(self, root=ROOT):
        os.makedirs(DATA, exist_ok=True)
        self.root, self.printer, self.settings, self.songs = root, Printer(), Settings(), Songs(root)
        self.player, self.screen = Player(self), None

    def moonraker(self):
        return self.printer.moonraker()

    def shown_settings(self):
        mode = self.printer.look()
        return dict(self.settings.now, ok=True, mode=mode, target=self.moonraker(), apikey="********" if self.settings.apikey else "")


class Page(BaseHTTPRequestHandler):
    app = None
    timeout = 20

    def log_message(self, *a):
        pass

    def out(self, code, data, kind="application/json", more=()):
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"), *more):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.answer("")

    def do_POST(self):
        if not self.headers.get("X-OC-Jukebox"):    # only this page sends it: other web sites can't start the motors from a browser
            return self.out(403, {"ok": False, "error": "missing X-OC-Jukebox header"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_BODY:
            return self.out(413, {"ok": False, "error": "file too large"})
        body = self.rfile.read(size)
        if len(body) == size:
            self.answer(body.decode("utf-8", "replace"))

    def answer(self, body):
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        try:
            self.route(url.path, q, body)
        except Wrong as e:
            self.out(e.code, {"ok": False, "error": str(e)})
        except BrokenPipeError:
            pass
        except ValueError as e:
            self.out(400, {"ok": False, "error": str(e)})
        except OSError as e:
            self.out(500, {"ok": False, "error": str(e)})

    def route(self, path, q, body):
        app, ident, songs, player = self.app, q.get("id", ""), self.app.songs, self.app.player
        done, post = {"ok": True}, self.command == "POST"
        if path == "/api/settings":
            if post:
                app.settings.change({k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()})
                app.settings.save()
            return self.out(200, app.shown_settings())
        if not post:
            if path in ("/", "/index.html"):
                with open(os.path.join(app.root, "web", "index.html"), "rb") as f:
                    return self.out(200, f.read(), "text/html; charset=utf-8")
            if path == "/api/state":
                return self.out(200, player.shown())
            if path == "/api/screen":
                return self.out(200, app.screen.for_web(app.screen.fresh()))
            if path == "/api/songs":
                rows = ((i, songs.text(i)) for i in songs.ids())
                return self.out(200, dict(done, songs=[{"id": i, "rtttl": t} for i, t in rows if t is not None]))
            if path == "/api/export":
                if "id" in q:
                    text, name = songs.text(ident), ident[2:]
                    if text is None:
                        raise Wrong("song not found", 404)
                else:                       # one song for each line
                    name = "oc-jukebox-songs"
                    text = "\n".join(re.sub(r"[\r\n]", " ", t) for t in map(songs.text, songs.ids()) if t)
                return self.out(200, (text + "\n").encode(), "text/plain; charset=utf-8",
                                [("Content-Disposition", 'attachment; filename="%s.rtttl"' % name)])
        elif path == "/api/screen":
            asked = json.loads(body)
            if not isinstance(asked, dict):
                raise Wrong("bad json")
            return self.out(200, app.screen.for_web(app.screen.set(asked)))
        elif path == "/api/import":
            added, errors = songs.load(body)
            return self.out(200, {"ok": bool(added), "added": added, "errors": errors})
        else:
            work = {"/api/save": lambda: songs.save(ident, body), "/api/delete": lambda: songs.delete(ident),
                    "/api/play": lambda: player.play(ident, q.get("repeat")), "/api/stop": player.stop,
                    "/api/next": lambda: setattr(player, "skip", True)}.get(path)
            if work:
                work()
                return self.out(200, done)
        raise Wrong("not found", 404)


class Server(ThreadingHTTPServer):
    daemon_threads = True


def serve(port, root):
    from screen import Screen
    app = App(root)
    app.screen = Screen(app, VERSION, os.path.join(DATA, "screen.json"), STOP, log)
    app.songs.edited = app.screen.edited
    Page.app = app
    server = Server(("0.0.0.0", port), Page)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: STOP.set())
    app.player.restore()                    # a service that was killed while playing
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app.screen.start()
    log("OC Tunneled Jukebox %s on port %d, %s mode, moonraker %s" % (VERSION, port, app.printer.look(), app.moonraker() or "not found yet"))
    STOP.wait()
    app.player.stop(8)
    server.shutdown()
    log("stopped")
    return 0


def copy_from_printer():
    if os.path.exists(os.path.join(DATA, "included.txt")):
        return 0
    ip = Printer().ip()
    if not ip:
        return 0
    base = "http://%s:%d/api/" % (ip, int(os.environ.get("OC_PRINTER_JUKEBOX_PORT") or 8794))
    try:
        def get(path):
            with OPENER.open(urllib.request.Request(base + path), timeout=8) as r:
                return json.load(r)
        rows, values = get("songs")["songs"], get("settings")
        songs = {s["id"]: s["rtttl"] for s in rows if Songs.ID.fullmatch(s["id"])}
        for text in songs.values():
            Song(text)
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    os.makedirs(os.path.join(DATA, "songs"), exist_ok=True)
    for ident, text in songs.items():
        write(os.path.join(DATA, "songs", ident[2:] + ".rtttl"), text + "\n")
    # the included ones that were deleted there must not come back here
    write(os.path.join(DATA, "included.txt"), "".join("%s\n%s+bass\n" % (n, n) for n in sorted(os.listdir(os.path.join(ROOT, "songs")))))
    s = Settings()
    s.change({k: str(v) for k, v in values.items() if k in SETTINGS})
    s.save()
    print("Songs and settings of the oc-jukebox on the printer copied here (%d songs)." % len(songs))
    return 0


def main(args):
    port, root = PORT, ROOT
    if args == ["--import"]:
        return copy_from_printer()
    if args == ["--uninstall"]:
        from happyscreen import ask
        from printer import PORT as API
        ip = Printer().ip()
        try:
            if ip:
                print("Printer: " + (str(ask(ip, API, "cmd/oc-happyscreen", b'{"remove": "oc-jukebox"}').get("stdout") or "").strip()
                                     or "no page on the touchscreen"))
        except (OSError, ValueError, AttributeError) as e:
            print("WARNING: page on the touchscreen not removed: %s" % e)
        return 0
    while len(args) > 1 and args[0] in ("--port", "--dir"):
        if args[0] == "--port":
            port = int(args[1])
        else:
            root = args[1]
        args = args[2:]
    if args:
        print(__doc__, file=sys.stderr)
        return 2
    return serve(port, root)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
