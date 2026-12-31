"""The printer: its address, its mode, and the Moonraker in use. By IP, that is quicker than the name."""
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request

import oc_net

PORT = int(os.environ.get("OC_PRINTER_API_PORT") or 8765)
MOON_PORT = int(os.environ.get("OC_PRINTER_MOONRAKER_PORT") or 7125)
HERE = os.environ.get("OC_MOONRAKER_URL") or "http://127.0.0.1:7125"
CONFIG = os.environ.get("OC_CONFIG_FILE") or os.path.expanduser("~/printer_data/config/config.json")
NAME = "opencreatorsoc.local"
FRESH = float(os.environ.get("OC_JUKEBOX_FRESH") or 3)          # s: the mode is not asked again before
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def resolve(host):
    """IPv4 of a name, or None."""
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        pass
    ip = oc_net.known(host)
    if ip:
        return ip
    for command in (["avahi-resolve-host-name", "-4", host], ["resolvectl", "query", "-4", "--legend=no", host]):
        if not shutil.which(command[0]):
            continue
        try:
            out = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True, timeout=6).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        found = re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", out)
        if found:
            return found.group(0)
    try:
        return socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except OSError:
        return None


class Printer:
    def __init__(self):
        self.address, self.mode, self.there = None, "tunneled", False
        self.asked, self.lock = -99.0, threading.Lock()

    def find(self):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                saved = str(json.load(f).get("creator_ip") or "").strip()      # of the Mode Monitor
        except (OSError, ValueError, AttributeError):
            saved = ""
        for host in dict.fromkeys(h for h in (oc_net.linked() or "", saved, NAME) if re.fullmatch(r"[A-Za-z0-9.-]+", h)):
            ip = resolve(host)
            if ip:
                return ip
        return None

    def ip(self):
        self.look()
        return self.address

    def look(self):
        """The mode, asked again if it is not fresh. While the printer is off the last one stays."""
        with self.lock:
            if time.monotonic() - self.asked < FRESH:
                return self.mode
            for _ in range(2):
                try:
                    self.address = self.address or self.find()
                    if not self.address:
                        break
                    with OPENER.open("http://%s:%d/api/status" % (self.address, PORT), timeout=3) as r:
                        mode = json.load(r).get("mode")
                    if mode in ("soc", "tunneled"):
                        self.mode = mode
                    self.there = True
                    break
                except (OSError, ValueError, AttributeError):
                    self.there = False
                    old, self.address = self.address, None
                    if self.find() == old:          # not another address: it is off
                        self.address = old
                        break
            self.asked = time.monotonic()
            return self.mode

    def tunneled(self):
        return self.look() != "soc"

    def moonraker(self):
        """The one in use: here in tunneled mode, on the printer in SoC mode."""
        if self.tunneled():
            return HERE
        return "http://%s:%d" % (self.address, MOON_PORT) if self.address else ""


class MoonError(OSError):
    pass


def moon(url, path, body=None, timeout=5, key=""):
    """The result of a request to Moonraker, or MoonError with what it says"""
    if not url:
        raise MoonError("The printer does not answer")
    try:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["X-Api-Key"] = key
        r = urllib.request.Request(url + path, None if body is None else json.dumps(body).encode(), headers,
                                   method="GET" if body is None else "POST")
        with OPENER.open(r, timeout=timeout) as answer:
            return json.load(answer).get("result")
    except urllib.error.HTTPError as e:
        try:
            said = json.load(e)["error"]["message"]
        except (OSError, ValueError, KeyError, TypeError):
            said = "Moonraker: %s" % e
        raise MoonError(str(said)[:300]) from None
    except (OSError, ValueError, AttributeError):
        raise MoonError("Moonraker does not answer at " + url.replace("http://", "")) from None
