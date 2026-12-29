"""The page on the touchscreen of the printer: the ticked songs, next and stop. The same page and choice as oc-jukebox on the
Creator. The motors move: a song takes two taps, like the question of the web page."""
from happypage import HappyPage
from printer import PORT

ASK = "Bed clear, hands out? Tap again"
DOING = {"checking": "Checking the printer", "homing": "Homing", "moving": "Lowering the bed, moving to the center",
         "stopping": "Finishing and restoring the limits"}


class Screen(HappyPage):
    def __init__(self, app, version, path, stop, log):
        self.app, self.last, self.say = app, "", log
        super().__init__("oc-jukebox", "oc-jukebox-screen", "oc_jukebox", version, path, app.printer.ip, app.printer.moonraker, self.once,
                         stop, PORT)

    def once(self, text):
        """The printer may be off for days: the same line is written once."""
        if text != self.last:
            self.last = text
            self.say(text)

    def parts(self):
        out = {"stop": ("button", "Stop", {"colour": "danger"}), "next": ("button", "Next", {})}
        for i in self.app.songs.ids():
            text = self.app.songs.text(i)
            if text:
                out[i] = ("button", text.split(":")[0].strip()[:80] or i[2:], {"confirm": ASK})
        return out

    def first(self):
        return list(self.parts())[:self.most]

    def values(self):
        return {}

    def hidden(self):
        state = self.app.player.state
        return ["stop", "next"] if state == "idle" else [] if state == "playing" else ["next"]

    def line(self):
        s = self.app.player.shown()
        if s["stopping"] and s["state"] != "stopping":
            return "Stopping when the current command ends", "accent"
        if s["state"] == "playing":
            return "Playing: " + s["title"], "success"
        if s["state"] != "idle":
            return DOING.get(s["state"], s["state"]), "accent"
        if s["error"]:
            return s["error"][:1].upper() + s["error"][1:], "danger"
        return "Tap a song", "dim"

    def tap(self, ident, value):
        if ident == "stop":
            self.app.player.stop()
        elif ident == "next":
            self.app.player.skip = True
        else:
            self.app.player.play(ident, "once")
