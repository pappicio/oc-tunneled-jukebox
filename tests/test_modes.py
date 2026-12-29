"""SoC and tunneled mode: which Klipper gets the moves; the copy from the printer.
python3 tests/test_modes.py [OC_JUKEBOX built for the PC: the same G-code, line by line]"""
import http.server, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request

R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); W = tempfile.mkdtemp(prefix="octjm."); fails, ps = [], []
APP = [sys.executable, R + "/app/jukebox.py"]; OLD = sys.argv[1] if len(sys.argv) > 1 else None; mode = {"now": "soc"}
def check(name, good, extra=""):
    print(("PASS " if good else "FAIL ") + name + ("" if good else "   " + str(extra)[:700]))
    if not good: fails.append(name)
class Api(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self): b = json.dumps({"mode": mode["now"]}).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api); threading.Thread(target=api.serve_forever, daemon=True).start()
def start(*a, **e): p = subprocess.Popen(list(a), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **e)); ps.append(p); return p
def call(port, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/%s" % (port, path), None if body is None else body.encode(), {"X-OC-Jukebox": "1"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x: return json.load(x)
    except urllib.error.HTTPError as e: return json.load(e)
    except OSError: return None
def wait(ok, s=60):
    end = time.time() + s
    while time.time() < end and not ok(): time.sleep(0.05)
    return ok()
SBC, SOC, C, ME, HIS = 17301, 17302, 17303, 18811, 18812
for port in (SBC, SOC, C): start(sys.executable, R + "/tests/fake_moonraker.py", str(port), "40")
with open(W + "/creator.json", "w") as f: json.dump({"creator_ip": "127.0.0.1"}, f)
ENV = dict(OC_JUKEBOX_DATA=W + "/me", OC_MOONRAKER_URL="http://127.0.0.1:%d" % SBC, OC_PRINTER_MOONRAKER_PORT=str(SOC), OC_PRINTER_API_PORT=str(api.server_port), OC_CONFIG_FILE=W + "/creator.json", OC_JUKEBOX_FRESH="0.1")
state = lambda p=ME: call(p, "api/state") or {}
logs = lambda p: call(p, "log")["log"]
def play(song, port=ME, more=""): call(port, "api/play?id=%s%s" % (song, more), ""); wait(lambda: state(port).get("state") == "idle"); return state(port)
try:
    me = start(*APP, "--port", str(ME), **ENV); check("starts", wait(lambda: state()) and wait(lambda: call(SOC, "log") and call(SBC, "log")))
    check("page: mode and target", call(ME, "api/settings")["mode"] == "soc" and call(ME, "api/settings")["target"].endswith(str(SOC)))
    s = play("u-jingle_bells"); check("SoC: the Klipper of the printer, only that", not s["error"] and "G28" in logs(SOC) and not logs(SBC), s)
    mode["now"] = "tunneled"; time.sleep(0.3); call(SOC, "clear"); s = play("u-jingle_bells"); check("tunneled: the Klipper of the SBC, only that", not s["error"] and "G28" in logs(SBC) and not logs(SOC), s)
    call(ME, "api/play?id=u-jingle_bells&repeat=one", ""); wait(lambda: state()["state"] == "playing"); mode["now"] = "soc"
    check("the mode changes: it stops, its Klipper is put back", wait(lambda: state()["state"] == "idle", 15) and "changed mode" in state()["error"] and call(SBC, "log")["p"]["acc"] == 20000 and not logs(SOC), state())
    if OLD:
        call(SOC, "set?homed="); his = start(OLD, "--dir", R, "--port", str(HIS), OC_JUKEBOX_DATA=W + "/his", OC_MOONRAKER_URL="http://127.0.0.1:%d" % C, OC_JUKEBOX_TUNNEL_MARK=W + "/creator.json"); wait(lambda: state(HIS))
        good, lines, one = True, 0, None
        for axis in (0, 1, 2):
            for more in ("tempo=100&octave=0&bass_oct=0&bass=1&loud=1", "tempo=137&octave=-1&bass_oct=1&bass=1&loud=0", "tempo=61&octave=1&bass=0&loud=1"):
                for p in (ME, HIS): call(p, "api/settings", "axis=%d&%s" % (axis, more))
                for song in ("u-astro_del_ciel", "u-tu_scendi_dalle_stelle", "u-we_wish_you_con_assoli"):
                    for p in (SOC, C): call(p, "clear"); call(p, "set?x=150"); call(p, "set?y=100"); call(p, "set?z=5")
                    t = threading.Thread(target=play, args=(song, HIS)); t.start(); play(song); t.join(); a, b = [[x for x in logs(p) if x] for p in (SOC, C)]; lines += len(b)
                    if a != b and good: good = False; one = (axis, more, song, len(a), len(b), next(((x, y) for x, y in zip(a, b) if x != y), None))
        check("the same G-code as oc-jukebox (%d lines)" % lines, good and lines > 3000, one)
        call(HIS, "api/import", "Mia:d=8,o=5,b=120:c,d,e"); call(HIS, "api/delete?id=u-deck_the_halls", ""); call(HIS, "api/settings", "tempo=88&axis=1&x_min=66")
        r = subprocess.run(APP + ["--import"], env=dict(os.environ, **dict(ENV, OC_JUKEBOX_DATA=W + "/new", OC_PRINTER_JUKEBOX_PORT=str(HIS))), stdout=subprocess.PIPE, text=True)
        new = start(*APP, "--port", "18813", **dict(ENV, OC_JUKEBOX_DATA=W + "/new")); wait(lambda: state(18813))
        a, b = call(18813, "api/songs"), call(HIS, "api/songs"); s = call(18813, "api/settings")
        check("songs and settings copied from the printer", "9 songs" in r.stdout and a == b and (s["tempo"], s["axis"], s["x_min"]) == (88, 1, 66) and "u-deck_the_halls" not in str(a), (r.stdout, s))
        again = subprocess.run(APP + ["--import"], env=dict(os.environ, **dict(ENV, OC_JUKEBOX_DATA=W + "/new", OC_PRINTER_JUKEBOX_PORT=str(HIS))), stdout=subprocess.PIPE, text=True); check("only once", again.stdout == "")
    me.terminate(); check("stops", me.wait(10) == 0)
finally:
    for p in ps: p.kill()
    shutil.rmtree(W, 1)
print("%d FAILURES" % len(fails) if fails else "ALL OK"); sys.exit(bool(fails))
