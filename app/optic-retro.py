#!/usr/bin/env python3
"""Optic Retro: retro consoles on the CardputerZero (and on a TV over HDMI).

Folders -> consoles -> games, three icons at a time with the middle one biggest, black and white.
Inside each console the first row is "Get games" (free homebrew, downloaded online), and the
selected game's cover is shown next to the list. Games are played with RetroArch, which is not
part of this app: it and each console's emulator are downloaded on first use (GitHub releases of
optic-retro-engine), so the app itself stays small.

Input: an Xbox controller (A open/play, B back, Y delete) or the keyboard (F Z X C or the fn
arrows to move, Enter / J / Space = A, Esc / Backspace / K = B, Y = delete).

Files: games in ~/roms/<console>/ (copy your own there too), covers in ~/roms/<console>/covers/
(yours) or ~/.local/share/optic-retro/covers/ (downloaded); engine, saves and states in
~/.local/share/optic-retro/.

Testing on a PC: optic-retro.py --size 320x170 --keys djjs --shot out.png
(SDL_VIDEODRIVER=offscreen draws without a window; --keys: w a s d move, j = A, k = B, i = Y).
The --keys letters are only this test's shorthand; on the device moving is F Z X C / fn arrows.
"""
import ctypes
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import sdl2
import sdl2.sdlimage as img
import sdl2.sdlttf as ttf

VERSION = "0.1.0"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data") if os.path.isdir(os.path.join(HERE, "data")) else "/usr/share/optic-retro"
HOME = os.path.expanduser("~")
ROMS = os.environ.get("OPTIC_RETRO_ROMS", os.path.join(HOME, "roms"))
SHARE = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local", "share")), "optic-retro")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.join(HOME, ".cache")), "optic-retro")
CONF = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config")), "optic-retro")
BIN, CORES, COVERS = os.path.join(SHARE, "bin"), os.path.join(SHARE, "cores"), os.path.join(SHARE, "covers")
STATE_FILE = os.path.join(SHARE, "state.json")
# where the engine (RetroArch + emulators) and the free-games list come from
BASE = os.environ.get("OPTIC_RETRO_BASE",
                      "https://github.com/zedward856-spec/optic-retro-engine/releases/latest/download/").rstrip("/") + "/"
THUMBS = "https://raw.githubusercontent.com/libretro-thumbnails/"
UA = {"User-Agent": "optic-retro/" + VERSION}
FONT = None   # Terminus Bold, set once DATA is known
# keyboard -> virtual Xbox pad: our own copy, else Optic Ports' one
PAD_WRAPPER = next((p for p in ("/usr/lib/optic-retro/optic-pad", "/usr/lib/optic-ports/optic-pad")
                    if os.access(p, os.X_OK)), "/usr/lib/optic-retro/optic-pad")
TEST_ONLY = "--keys" in sys.argv     # keyboard -> pad, hold Esc / Guide 2 s = quit game

FOLDERS = [("continue", "Continue", "ui-history"), ("Handhelds", "Handhelds", "gba"), ("Consoles", "Consoles", "snes"),
           ("Arcade", "Arcade", "ui-arcade-controller"), ("Computers", "Computers", "c64"),
           ("Fantasy consoles", "Fantasy consoles", "pico8"), ("Game ports", "Game ports", "doom"),
           ("settings", "Settings", "ui-settings")]


# ------------------------------------------------------------------------------------- data
class System:
    def __init__(self, f):
        self.id, self.name, self.folder, self.tier, self.playlist, self.core, exts = f
        self.exts = () if exts == "-" else tuple("." + e for e in exts.split(","))
        self.no_content = exts == "-"

    @property
    def dir(self):
        return os.path.join(ROMS, self.id)


SYSTEMS = []
for line in open(os.path.join(DATA, "systems.tsv"), encoding="utf-8"):
    if line.startswith("#") or not line.strip():
        continue
    SYSTEMS.append(System(line.rstrip("\n").split("\t")))
BY_ID = {s.id: s for s in SYSTEMS}
FONT = os.path.join(DATA, "TerminusTTF-Bold.ttf")      # has exact pixel strikes at 12-32 px (the panel)
FONT_TV = os.path.join(DATA, "bpreplay_bold.otf")      # the Optic font where there are pixels enough


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


state = load_json(STATE_FILE, {})
state.setdefault("recent", [])       # [{"sys", "path"}], newest first
state.setdefault("titles", {})       # "sys/file" -> title, for games from Get games


def clean_title(stem):
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", stem).replace("_", " ").strip()
    return t or stem


CATALOGUE = {"data": None}


def catalogue():
    """games.json (the free games), or None when it can't be had (offline, never fetched)."""
    if CATALOGUE["data"] is None:
        CATALOGUE["data"] = fetch_json("games.json", 86400) or {}
    return CATALOGUE["data"] or None


_BY_FILE = {"src": None, "idx": {}}


def catalogue_entry(sysid, path):
    """The free-games entry for a game file (by file name), from an index built once per list."""
    cat = CATALOGUE["data"]
    if not cat:
        if CATALOGUE.get("disk") is None:     # offline: the copy on disk, read once
            CATALOGUE["disk"] = load_json(os.path.join(CACHE, "games.json"), {})
        cat = CATALOGUE["disk"]
    if _BY_FILE["src"] is not cat:
        _BY_FILE["src"] = cat
        _BY_FILE["idx"] = {(sid, g["file"].lower()): g for sid, gs in cat.get("systems", {}).items() for g in gs}
    return _BY_FILE["idx"].get((sysid, os.path.basename(path).lower()))


def title_of(sysid, path):
    base = os.path.basename(path)
    t = state["titles"].get(sysid + "/" + base)
    if not t:
        e = catalogue_entry(sysid, path)
        t = e["title"] if e else clean_title(os.path.splitext(base)[0])
    return t.strip()


def games_of(s):
    if s.no_content:
        return ["-"]      # plays without a game file
    try:
        names = sorted(os.listdir(s.dir), key=str.lower)
    except OSError:
        return []
    return [os.path.join(s.dir, n) for n in names
            if n.lower().endswith(s.exts) and os.path.isfile(os.path.join(s.dir, n))]


CONTROLS = {}
for line in open(os.path.join(DATA, "controls.tsv"), encoding="utf-8"):
    if line.strip() and not line.startswith("#"):
        core, btn, name = line.rstrip("\n").split("\t")
        CONTROLS.setdefault(core, []).append((btn, name))
GENERIC = [("a", "A"), ("b", "B"), ("x", "X"), ("y", "Y"), ("l", "L"), ("r", "R"), ("l2", "L2"), ("r2", "R2"),
           ("start", "Start"), ("select", "Select")]
# what presses each RetroPad button in a game: the Xbox pad by its printed names (our autoconfig
# profiles), or the keyboard through optic-pad (J K = A B, I U = X Y; I and U follow the pad's X/Y)
BIND = {"pad": {"a": "A", "b": "B", "x": "X", "y": "Y", "l": "LB", "r": "RB", "l2": "LT", "r2": "RT",
                "l3": "Left stick", "r3": "Right stick", "start": "@menu", "select": "@view", "dpad": "D-pad"},
        "keys": {"a": "J", "b": "K", "x": "I", "y": "U", "l": "Q", "r": "E", "l2": "V", "r2": "B",
                 "l3": "Tab", "r3": "L", "start": "Enter", "select": "Backspace", "dpad": "F Z X C"}}
ORDER = ["a", "b", "x", "y", "l", "r", "l2", "r2", "l3", "r3", "start", "select"]


def controls_of(s, mode):
    """[(the console's button, what presses it now)] for a console, in the pad's order."""
    names = CONTROLS.get(s.core) or GENERIC
    rows = [("D-pad", BIND[mode]["dpad"])]
    rows += [(n, BIND[mode][b]) for b, n in sorted(names, key=lambda t: ORDER.index(t[0]))]
    # on the pad: its own symbols (@xbox = the round Xbox button, @menu = three stripes, @view = two squares)
    rows += [("Game menu", "@xbox" if mode == "pad" else "Esc"),
             ("Quit game", "Hold @xbox" if mode == "pad" else "Hold Esc")]
    return rows


GAME_COUNT = {}


def count_games():
    for s in SYSTEMS:
        GAME_COUNT[s.id] = 0 if s.no_content else len(games_of(s))


def human(n):
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, n // 1000)} KB"


# ------------------------------------------------------------------------------------- network
def fetch(url, dest, progress=None, sha256=None, timeout=30):
    """Download url to dest (atomically); progress(done, total)."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    h = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r, open(part, "wb") as out:
        total, done = int(r.headers.get("Content-Length") or 0), 0
        while True:
            b = r.read(65536)
            if not b:
                break
            out.write(b)
            h.update(b)
            done += len(b)
            if progress:
                progress(done, total)
    if sha256 and h.hexdigest() != sha256:
        os.unlink(part)
        raise IOError("download damaged (checksum)")
    os.replace(part, dest)


def fetch_json(name, max_age=86400):
    """engine.json / games.json from BASE, kept in the cache (used when offline)."""
    path = os.path.join(CACHE, name)
    try:
        fresh = time.time() - os.path.getmtime(path) < max_age
    except OSError:
        fresh = False
    if not fresh:
        try:
            fetch(BASE + name, path, timeout=15)
        except Exception:
            pass
    return load_json(path, None)


class Job:
    """One background task (download): the UI shows its text and progress."""
    def __init__(self, text, fn, then=None):
        self.text, self.done, self.total, self.error, self.finished, self.then = text, 0, 0, None, False, then
        threading.Thread(target=self._run, args=(fn,), daemon=True).start()

    def progress(self, done, total):
        self.done, self.total = done, total
        wake()

    def _run(self, fn):
        try:
            fn(self)
        except Exception as e:   # shown to the user
            self.error = str(e) if not isinstance(e, urllib.error.URLError) else "no internet"
        self.finished = True
        wake()


# ------------------------------------------------------------------------------------- engine
def engine_files(sysid):
    """What a console needs that isn't here yet: [(name, entry)] from engine.json; None if unknown."""
    idx = fetch_json("engine.json", max_age=7 * 86400)
    if not idx:
        return None
    core = idx.get("systems", {}).get(sysid, BY_ID[sysid].core)
    need = []
    ra, co = idx.get("retroarch"), idx.get("cores", {}).get(core)
    if ra is None or co is None:
        return None
    inst = load_json(os.path.join(SHARE, "installed.json"), {})
    if not os.path.exists(os.path.join(BIN, "retroarch")):
        need.append(("retroarch", ra))
    if not os.path.exists(os.path.join(CORES, core + "_libretro.so")):
        need.append((core, co))
    del inst
    return need


def install_engine(job, need):
    inst = load_json(os.path.join(SHARE, "installed.json"), {})
    total = sum(e.get("size", 0) for _, e in need) or 1
    base = 0
    for name, e in need:
        gz = os.path.join(CACHE, "dl", e["file"])
        fetch(BASE + e["file"], gz, lambda d, t: job.progress(base + d, total), sha256=e["sha256"], timeout=60)
        dest = os.path.join(BIN, "retroarch") if name == "retroarch" else os.path.join(CORES, name + "_libretro.so")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with gzip.open(gz) as src, open(dest + ".part", "wb") as out:
            shutil.copyfileobj(src, out)
        os.chmod(dest + ".part", 0o755)
        os.replace(dest + ".part", dest)
        os.unlink(gz)
        inst[name] = e["sha256"]
        base += e.get("size", 0)
    save_json(os.path.join(SHARE, "installed.json"), inst)


def update_engine(job):
    """Settings -> Update: newer RetroArch / emulators for what is installed."""
    try:
        os.unlink(os.path.join(CACHE, "engine.json"))
    except OSError:
        pass
    idx = fetch_json("engine.json", 0)
    if not idx:
        raise IOError("no internet")
    inst = load_json(os.path.join(SHARE, "installed.json"), {})
    need = []
    for name, sha in inst.items():
        e = idx["retroarch"] if name == "retroarch" else idx.get("cores", {}).get(name)
        if e and e["sha256"] != sha:
            need.append((name, e))
    install_engine(job, need)
    job.text = f"{len(need)} updated" if need else "Up to date"


def sound_device(hdmi):
    """The ALSA device for the game's sound: the TV's (HDMI) card on a TV, else the built-in one.
    Named outright because ALSA's "default" differs by system (the stock CardputerZero image points
    it at HDMI and plays through PipeWire, which this RetroArch can't use; PipeWire lets go of the
    card while nothing else plays). "" = ALSA's default, if no card is known."""
    try:
        ids = [l.split("[", 1)[1].split("]", 1)[0].strip()
               for l in open("/proc/asound/cards") if "[" in l and l.split("[", 1)[0].strip().isdigit()]
    except OSError:
        return ""
    pick = [i for i in ids if ("hdmi" in i.lower()) == bool(hdmi)]
    return f"plughw:CARD={pick[0]},DEV=0" if pick else ""


def write_retroarch_cfg(hdmi):
    """The settings RetroArch must have here; the rest (changed in its menu) is kept between games."""
    os.makedirs(CONF, exist_ok=True)
    base = os.path.join(CONF, "retroarch.cfg")
    if not os.path.exists(base):
        open(base, "w").close()
    forced = {
        "video_driver": "gl", "video_fullscreen": "true", "video_threaded": "false", "video_smooth": "false",
        # the panel shows 30 frames a second: games keep time with the sound, not the screen
        "video_vsync": "true" if hdmi else "false", "audio_sync": "true", "audio_driver": "alsa", "audio_device": sound_device(hdmi),
        "audio_latency": "64", "video_aspect_ratio_auto": "true",
        "input_driver": "udev", "input_joypad_driver": "udev", "input_autodetect_enable": "true",
        "joypad_autoconfig_dir": os.path.join(DATA, "autoconfig"), "input_player1_analog_dpad_mode": "1",
        "menu_driver": "rgui", "rgui_menu_color_theme": "0",
        "rgui_menu_theme_preset": os.path.join(DATA, "rgui-optic.cfg"), "menu_rgui_transparency": "false",
        "rgui_border_filler_enable": "false", "menu_rgui_shadows": "false", "rgui_particle_effect": "0",
        "menu_show_online_updater": "false", "menu_show_core_updater": "false",
        "libretro_directory": CORES, "libretro_info_path": CORES,
        "system_directory": os.path.join(SHARE, "system"), "savefile_directory": os.path.join(SHARE, "saves"),
        "savestate_directory": os.path.join(SHARE, "states"), "screenshot_directory": os.path.join(SHARE, "shots"),
        "savestate_auto_save": "true", "savestate_auto_load": "true",   # Continue = where you left off
        "pause_nonactive": "false", "config_save_on_exit": "true", "fps_show": "false",
        # no RetroArch pop-ups over the game ("Saved config to ...", "... configured in port 1",
        # the loading box): the app already says what is happening. Its menu is unaffected.
        "menu_enable_widgets": "false", "video_font_enable": "false",
    }
    for d in ("system", "saves", "states", "shots"):
        os.makedirs(os.path.join(SHARE, d), exist_ok=True)
    over = os.path.join(CONF, "optic.cfg")
    with open(over, "w") as fh:
        fh.writelines(f'{k} = "{v}"\n' for k, v in forced.items())
    return base, over


# ------------------------------------------------------------------------------------- covers
_tree_lock = threading.Lock()
_cover_jobs = set()


def norm(t):
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", t.lower())
    t = t.replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", t)


def thumb_index(s):
    """{normalised title: (kind, file name)} of libretro's covers for a console (box art first)."""
    repo = s.playlist.replace(" ", "_").replace("&", "_")
    path = os.path.join(CACHE, "thumbs", repo + ".json")
    idx = load_json(path, None)
    if idx is None or time.time() - os.path.getmtime(path) > 30 * 86400:
        with _tree_lock:
            try:
                url = f"https://api.github.com/repos/libretro-thumbnails/{repo}/git/trees/master?recursive=1"
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                    tree = json.load(r)
                idx = {}
                for kind in ("Named_Titles", "Named_Snaps", "Named_Boxarts"):   # later wins: box art first
                    for t in tree.get("tree", []):
                        p = t["path"]
                        if p.startswith(kind + "/") and p.endswith(".png"):
                            idx.setdefault(norm(p[len(kind) + 1:-4]), {})[kind] = p
                idx = {k: v.get("Named_Boxarts") or v.get("Named_Titles") or v.get("Named_Snaps") for k, v in idx.items()}
                save_json(path, idx)
            except Exception:
                return idx or {}
    return idx


def cover_path(sysid, game):
    """The cover file for a game if we have one ("" = known to have none, None = not looked yet)."""
    stem = os.path.splitext(os.path.basename(game))[0]
    for p in (os.path.join(ROMS, sysid, "covers", stem + ".png"), os.path.join(ROMS, sysid, "covers", stem + ".jpg"),
              os.path.join(COVERS, sysid, stem + ".png")):
        if os.path.exists(p):
            return p
    if os.path.exists(os.path.join(COVERS, sysid, stem + ".none")):
        return ""
    return None


def find_cover(sysid, game, url=None):
    """In the background: download the cover (url, or libretro's by title)."""
    key = (sysid, game)
    if key in _cover_jobs:
        return
    _cover_jobs.add(key)
    stem = os.path.splitext(os.path.basename(game))[0]
    dest = os.path.join(COVERS, sysid, stem + ".png")

    def run():
        try:
            u = url
            if not u:
                idx = thumb_index(BY_ID[sysid])
                p = idx.get(norm(title_of(sysid, game))) or idx.get(norm(stem))
                if p:
                    repo = BY_ID[sysid].playlist.replace(" ", "_").replace("&", "_")
                    u = THUMBS + repo + "/master/" + urllib.parse.quote(p)
            if u:
                fetch(u, dest, timeout=20)
            elif idx:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                open(dest[:-4] + ".none", "w").close()
        except Exception:
            pass
        finally:
            _cover_jobs.discard(key)
            wake()
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------------------------- drawing
WAKE = None


def wake():
    if WAKE is not None:
        ev = sdl2.SDL_Event()
        ev.type = WAKE
        sdl2.SDL_PushEvent(ctypes.byref(ev))


# Optic's look (Optic Suite / Optic launcher, black theme): Terminus Bold 14/16, a dark title pill
# and a status pill on top, the selected row on a white rounded plate, the carousel's name in a
# white pill, key hints as plain text at the bottom. Drawn in the panel's 320x170 pixels; a TV
# (HDMI) gets the same screen scaled up, centred.
BG = DARK = FG = GREY = FAINT = INK = DIM = None


def apply_theme(white):
    """Dark (default) or White: the same palette turned over."""
    global BG, DARK, FG, GREY, FAINT, INK, DIM
    if white:
        BG, DARK, FG, GREY, FAINT, INK, DIM = (255,) * 3, (0xe2,) * 3, (0,) * 3, (0x5c,) * 3, (0x8a,) * 3, (255,) * 3, (0x99,) * 3
    else:
        BG, DARK, FG, GREY, FAINT, INK, DIM = (0,) * 3, (0x26,) * 3, (255,) * 3, (0x99,) * 3, (0x7c,) * 3, (0,) * 3, (0x66,) * 3


apply_theme(state.get("theme") == "white")
W, H = 320, 170
Y0, DY, ROW_H, VIS = 29, 24, 22, 5
FOOT_Y = 152
CAR_CY, CAR_GAP, CAR_BIG, CAR_SIDE, CAR_FAR = 70, 104, 100, 60, 42
CAR_MS = 0.24          # the slide; eased out, so it settles softly on the 30 Hz panel


def ease(t):
    return 1 - (1 - t) ** 3


def car_light(dist):
    """Brightness by distance from the middle: 255 there, 105 beside it, 55 further out."""
    d = min(2.0, abs(dist) / CAR_GAP)
    return 255 - 150 * d if d <= 1 else 105 - 50 * (d - 1)
ICON = 18


def car_size(dist):
    dist = abs(dist)
    if dist <= CAR_GAP:
        return CAR_BIG - (CAR_BIG - CAR_SIDE) * dist / CAR_GAP
    if dist <= 2 * CAR_GAP:
        return CAR_SIDE - (CAR_SIDE - CAR_FAR) * (dist - CAR_GAP) / CAR_GAP
    return CAR_FAR


class PsfFont:
    """A Linux console font (Terminus Bold 8x14 / 8x16, as Optic's other CPZ apps use), drawn with
    its exact pixels: no scaling, no smoothing."""
    def __init__(self, path):
        data = gzip.open(path).read()
        if data[:2] == b"\x36\x04":
            mode, self.h = data[2], data[3]
            n, self.w, bpg, off, tab = (512 if mode & 1 else 256), 8, data[3], 4, bool(data[2] & 2)
        else:
            import struct
            _, off, flags, n, bpg, self.h, self.w = struct.unpack("<7I", data[4:32])
            tab = bool(flags & 1)
        self.row, self.bpg = (self.w + 7) // 8, bpg
        self.glyphs = [data[off + i * bpg: off + (i + 1) * bpg] for i in range(n)]
        self.cmap = {}
        p = off + n * bpg
        if tab and data[:2] == b"\x36\x04":
            g, seq = 0, False
            while g < n and p + 1 < len(data):
                u = data[p] | data[p + 1] << 8
                p += 2
                if u == 0xFFFF:
                    g, seq = g + 1, False
                elif u == 0xFFFE:
                    seq = True
                elif not seq:
                    self.cmap.setdefault(u, g)
        elif tab:
            for g in range(n):
                end = data.index(b"\xff", p)
                for ch in data[p:end].split(b"\xfe")[0].decode("utf-8", "ignore"):
                    self.cmap.setdefault(ord(ch), g)
                p = end + 1
        else:
            self.cmap = {i: i for i in range(n)}

    def render(self, ren, s, color):
        """An SDL texture of the text in colour (transparent elsewhere): (texture, w, h)."""
        s = s or " "
        W_, H_ = self.w * len(s), self.h
        buf = bytearray(W_ * H_ * 4)
        px = bytes((*color, 255))
        q = self.cmap.get(ord("?"), 0)
        for i, ch in enumerate(s):
            gl = self.glyphs[self.cmap.get(ord(ch), q)]
            for y in range(self.h):
                for bx in range(self.row):
                    b = gl[y * self.row + bx]
                    if not b:
                        continue
                    for k in range(8):
                        if b & (0x80 >> k) and bx * 8 + k < self.w:
                            o = (y * W_ + i * self.w + bx * 8 + k) * 4
                            buf[o:o + 4] = px
        pixels = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
        surf = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(pixels, W_, H_, 32, W_ * 4, sdl2.SDL_PIXELFORMAT_ABGR8888)
        tex = sdl2.SDL_CreateTextureFromSurface(ren, surf)
        sdl2.SDL_FreeSurface(surf)
        sdl2.SDL_SetTextureBlendMode(tex, sdl2.SDL_BLENDMODE_BLEND)
        if hasattr(sdl2, "SDL_SetTextureScaleMode"):
            sdl2.SDL_SetTextureScaleMode(tex, 0)
        return tex, W_, H_


class Gfx:
    def __init__(self, ren, w, h):
        self.ren = ren
        self.w, self.h = w, h
        self.s = min(w / W, h / H)
        self.ox, self.oy = (w - W * self.s) / 2, (h - H * self.s) / 2
        self.tv = h >= 400
        self.fonts, self.texts, self.pics, self.psfs = {}, {}, {}, {}
        self.disc = self._make_disc(256 if self.tv else 64)

    def _make_disc(self, n):
        """A white anti-aliased disc (4x4 samples a pixel): pill ends and round marks."""
        buf = bytearray(n * n * 4)
        r = n / 2
        for y in range(n):
            for x in range(n):
                inside = 0
                for sy in (0.125, 0.375, 0.625, 0.875):
                    dy = y + sy - r
                    for sx in (0.125, 0.375, 0.625, 0.875):
                        dx = x + sx - r
                        inside += dx * dx + dy * dy <= r * r
                i = (y * n + x) * 4
                buf[i:i + 4] = bytes((255, 255, 255, inside * 255 // 16))
        pixels = (ctypes.c_ubyte * len(buf)).from_buffer(buf)   # kept alive until the texture is made
        surf = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(pixels, n, n, 32, n * 4, sdl2.SDL_PIXELFORMAT_ABGR8888)
        tex = sdl2.SDL_CreateTextureFromSurface(self.ren, surf)
        sdl2.SDL_FreeSurface(surf)
        sdl2.SDL_SetTextureBlendMode(tex, sdl2.SDL_BLENDMODE_BLEND)
        if hasattr(sdl2, "SDL_SetTextureScaleMode"):
            sdl2.SDL_SetTextureScaleMode(tex, 1)
        self.disc_n = n
        return tex

    def X(self, x):
        return self.ox + x * self.s

    def Y(self, y):
        return self.oy + y * self.s

    def R(self, x, y, w, h):
        x0, y0 = round(self.X(x)), round(self.Y(y))
        return sdl2.SDL_Rect(x0, y0, round(self.X(x + w)) - x0, round(self.Y(y + h)) - y0)

    def psf(self, size):
        if size not in (14, 16):
            return None
        if size not in self.psfs:
            path = os.path.join(DATA, f"Uni2-TerminusBold{size}.psf.gz")
            self.psfs[size] = PsfFont(path) if os.path.exists(path) else None
        return self.psfs[size]

    def font(self, size):
        px = max(6, round(size * self.s))
        if px not in self.fonts:
            self.fonts[px] = ttf.TTF_OpenFont((FONT_TV if self.tv else FONT).encode(), px)
        return self.fonts[px]

    def text_tex(self, s, size, color):
        key = (s, size, color)
        t = self.texts.get(key)
        if t is None:
            if len(self.texts) > 400:
                for tex, _, _ in self.texts.values():
                    sdl2.SDL_DestroyTexture(tex)
                self.texts.clear()
            psf = None if self.tv else self.psf(size)
            if psf:
                t = psf.render(self.ren, s, color)
                if self.s != 1:      # a bigger window on a PC: whole-pixel steps
                    t = (t[0], int(t[1] * self.s), int(t[2] * self.s))
            else:
                surf = ttf.TTF_RenderUTF8_Blended(self.font(size), s.encode() or b" ", sdl2.SDL_Color(*color, 255))
                tex = sdl2.SDL_CreateTextureFromSurface(self.ren, surf)
                t = (tex, surf.contents.w, surf.contents.h)
                sdl2.SDL_FreeSurface(surf)
            self.texts[key] = t
        return t

    def width(self, s, size):
        return self.text_tex(s, size, (255, 255, 255))[1] / self.s

    def fit(self, s, size, maxw):
        if self.width(s, size) <= maxw:
            return s
        lo, hi = 0, len(s)
        while lo < hi:
            m = (lo + hi + 1) // 2
            if self.width(s[:m].rstrip() + "…", size) <= maxw:
                lo = m
            else:
                hi = m - 1
        return s[:lo].rstrip() + "…"

    def text(self, s, x, y, size, color=None, align="l", maxw=None):
        """Text whose box (size px tall) starts at y; returns its width (panel pixels)."""
        color = color or FG
        if maxw:
            s = self.fit(s, size, maxw)
        tex, w, h = self.text_tex(s, size, color)
        ww = w / self.s
        if align == "c":
            x -= ww / 2
        elif align == "r":
            x -= ww
        px, py = round(self.X(x)), round(self.Y(y) + (size * self.s - h) / 2)
        sdl2.SDL_RenderCopy(self.ren, tex, None, sdl2.SDL_Rect(px, py, w, h))
        return ww

    def rect(self, x, y, w, h, color):
        sdl2.SDL_SetRenderDrawColor(self.ren, *color, 255)
        sdl2.SDL_RenderFillRect(self.ren, self.R(x, y, w, h))

    def pill(self, x, y, w, h, color, r=None):
        """A rounded box; r = corner radius (default: fully round ends)."""
        r = min(h / 2, w / 2) if r is None else r
        X0, Y0, X1, Y1 = self.X(x), self.Y(y), self.X(x + w), self.Y(y + h)
        R = r * self.s
        sdl2.SDL_SetTextureColorMod(self.disc, *color)
        n, half = self.disc_n, self.disc_n // 2
        for sx, sy, dx, dy in ((0, 0, X0, Y0), (half, 0, X1 - R, Y0), (0, half, X0, Y1 - R), (half, half, X1 - R, Y1 - R)):
            sdl2.SDL_RenderCopyF(self.ren, self.disc, sdl2.SDL_Rect(sx, sy, half, half), sdl2.SDL_FRect(dx, dy, R, R))
        sdl2.SDL_SetRenderDrawColor(self.ren, *color, 255)
        sdl2.SDL_RenderFillRectF(self.ren, sdl2.SDL_FRect(X0 + R, Y0, X1 - X0 - 2 * R, Y1 - Y0))
        sdl2.SDL_RenderFillRectF(self.ren, sdl2.SDL_FRect(X0, Y0 + R, R, Y1 - Y0 - 2 * R))
        sdl2.SDL_RenderFillRectF(self.ren, sdl2.SDL_FRect(X1 - R, Y0 + R, R, Y1 - Y0 - 2 * R))

    def pic(self, path, smooth=True):
        t = self.pics.get(path)
        if t is None:
            if len(self.pics) > 140:
                for tex, _, _ in self.pics.values():
                    if tex:
                        sdl2.SDL_DestroyTexture(tex)
                self.pics.clear()
            tex = img.IMG_LoadTexture(self.ren, path.encode())
            w, h = ctypes.c_int(), ctypes.c_int()
            if tex:
                sdl2.SDL_QueryTexture(tex, None, None, ctypes.byref(w), ctypes.byref(h))
                sdl2.SDL_SetTextureBlendMode(tex, sdl2.SDL_BLENDMODE_BLEND)
                if hasattr(sdl2, "SDL_SetTextureScaleMode"):
                    sdl2.SDL_SetTextureScaleMode(tex, 1 if smooth else 0)
            t = (tex, w.value, h.value)
            self.pics[path] = t
        return t

    def image(self, path, x, y, w, h, alpha=255, color=None, smooth=True):
        """Fit the picture in the box (keeping its shape), centred; pixel art in whole steps."""
        tex, iw, ih = self.pic(path, smooth)
        if not tex or not iw:
            return False
        bw, bh = w * self.s, h * self.s
        k = min(bw / iw, bh / ih)
        if not smooth and k >= 1:
            k = int(k)
        dw, dh = iw * k, ih * k
        sdl2.SDL_SetTextureAlphaMod(tex, alpha)
        sdl2.SDL_SetTextureColorMod(tex, *(color or (255, 255, 255)))
        sdl2.SDL_RenderCopyF(self.ren, tex, None, sdl2.SDL_FRect(self.X(x) + (bw - dw) / 2, self.Y(y) + (bh - dh) / 2, dw, dh))
        return True

    def icon(self, name, x, y, size, alpha=255, color=None):
        return self.image(os.path.join(DATA, "icons", name + ".png"), x, y, size, size, alpha, color or FG)

_SLOW = {}


def every(secs, key, fn):
    """fn() at most once every secs seconds (things read from /sys and /proc for the status pill)."""
    t, v = _SLOW.get(key, (0, None))
    if time.time() - t > secs:
        v = fn()
        _SLOW[key] = (time.time(), v)
    return v


def battery():
    for d in ("/sys/class/power_supply",):
        try:
            for n in os.listdir(d):
                try:
                    return int(open(os.path.join(d, n, "capacity")).read())
                except (OSError, ValueError):
                    pass
        except OSError:
            pass
    return None


def network():
    """("eth" | "wifi" | "", wifi level 0-4) from the default route."""
    try:
        dev = next(l.split()[0] for l in open("/proc/net/route").read().splitlines()[1:] if l.split()[1] == "00000000")
    except (OSError, StopIteration, IndexError):
        return "", 0
    if os.path.isdir(f"/sys/class/net/{dev}/wireless"):
        try:
            for l in open("/proc/net/wireless").read().splitlines()[2:]:
                if l.split(":")[0].strip() == dev:
                    q = float(l.split()[2].rstrip("."))
                    return "wifi", max(1, min(4, int(q / 70 * 4 + 0.5)))
        except (OSError, ValueError, IndexError):
            pass
        return "wifi", 2
    return "eth", 0


def input_mode():
    try:
        return open(os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "optic-input-mode")).read().strip()
    except OSError:
        return "keys"


def set_input_mode(m):
    d = os.environ.get("XDG_RUNTIME_DIR")
    if not d:
        return
    try:
        with open(os.path.join(d, "optic-input-mode.tmp"), "w") as fh:
            fh.write(m)
        os.replace(os.path.join(d, "optic-input-mode.tmp"), os.path.join(d, "optic-input-mode"))
    except OSError:
        pass


# ------------------------------------------------------------------------------------- the app
class App:
    def __init__(self, gfx):
        self.g = gfx
        self.level, self.fsel, self.ssel, self.lsel, self.tsel, self.rsel, self.esel = "main", 1, 0, 0, 0, 0, 0
        self.csel = 0
        self.mode = input_mode()
        self.job = None          # the one running download
        self.toast, self.toast_until = "", 0
        self.confirm = None      # (question, action)
        self.dl = {}             # store downloads: game id -> Job
        self.running = True
        self.after_job = None
        self.dirty = True
        self.anim_from, self.anim_t0, self.animating = 0.0, 0.0, False
        self.drawn_level, self.dip_t0, self.plate, self.counter, self.status_w = None, 0.0, None, "", 100
        count_games()

    # --- what's on screen
    def folder_systems(self):
        return [s for s in SYSTEMS if s.folder == FOLDERS[self.fsel][0]]

    def sys(self):
        return self.folder_systems()[self.ssel] if self.level not in ("recent",) else None

    def rows(self):
        """The list levels: (name, sub, icon, payload)."""
        if self.level == "system":
            s = self.sys()
            cat = self.catalogue_for(s)
            rows = [("Get games", "online" if cat is None or cat else "none yet", "ui-menu_updater", None)]
            if s.no_content:
                rows.append((s.name, "", None, "-"))
            for g in games_of(s):
                rows.append((title_of(s.id, g), "", None, g))
            if len(rows) == 1:
                rows.append((f"Or copy games to ~/roms/{s.id}", "", None, None))
            return rows
        if self.level == "store":
            s = self.sys()
            have = set(os.listdir(s.dir)) if os.path.isdir(s.dir) else set()
            out = []
            for gm in self.catalogue_for(s) or []:
                j = self.dl.get(gm["id"])
                sub = ("installed" if gm["file"] in have else
                       (f"{int(100 * j.done / j.total)}%" if j and not j.finished and j.total else ("…" if j and not j.finished else "")))
                out.append((gm["title"], sub, None, gm))
            return out or [("Nothing to get yet", "", None, None)]
        if self.level == "recent":
            out = []
            for r in state["recent"]:
                s = BY_ID.get(r["sys"])
                if s and (r["path"] == "-" or os.path.exists(r["path"])):
                    out.append((title_of(s.id, r["path"]) if r["path"] != "-" else s.name, s.name, None, r))
            return out or [("Nothing played yet", "", None, None)]
        if self.level == "controls":
            return [(n, b, None, None) for n, b in controls_of(self.sys(), "pad" if self.mode == "pad" else "keys")]
        if self.level == "settings":
            inst = load_json(os.path.join(SHARE, "installed.json"), {})
            n = len([k for k in inst if k != "retroarch"])
            size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(BIN) for f in fs) + \
                sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(CORES) for f in fs)
            return [("Update emulators", "ready" if "retroarch" in inst else "none yet", "ui-menu_updater", "update"),
                    ("Delete emulators", f"{n} · {human(size)}" if size else "", "ui-close", "delete"),
                    ("Game folder", "~/roms", "ui-folder", None),
                    ("Theme", "White" if state.get("theme") == "white" else "Dark", "ui-settings", "theme"),
                    ("Credits", "", "ui-menu_info", "credits"),
                    ("Exit", "", "ui-menu_exit", "exit")]
        return []

    def catalogue_for(self, s):
        """Free games for a console: list, [] = none, None = not loaded (offline)."""
        cat = catalogue()
        return None if cat is None else cat.get("systems", {}).get(s.id, [])

    def path_text(self):
        if self.level == "main":
            return "OPTIC RETRO"
        if self.level == "folder":
            return FOLDERS[self.fsel][1]
        if self.level in ("recent", "settings"):
            return FOLDERS[self.fsel][1]
        return self.sys().name + (" › Get games" if self.level == "store" else "")

    # --- drawing
    def draw(self):
        g = self.g
        now = time.time()
        if self.level != self.drawn_level:            # a new page: dip to black, the selection jumps
            self.drawn_level, self.dip_t0, self.plate = self.level, now, None
        sdl2.SDL_SetRenderDrawColor(g.ren, *BG, 255)
        sdl2.SDL_RenderClear(g.ren)
        self.status_pill()
        title = g.fit(self.title_text(), 14, W - self.status_w - 32)
        tw = g.width(title, 14) + 20
        g.pill(4, 4, tw, 20, DARK)
        g.text(title, 14, 7, 14, FG)

        if self.level == "main":
            items = []
            for fid, name, ic in FOLDERS:
                if fid == "continue":
                    r = state["recent"][0] if state["recent"] else None
                    info = (title_of(r["sys"], r["path"]) if r["path"] != "-" else BY_ID[r["sys"]].name) \
                        if r and r["sys"] in BY_ID else "Nothing played yet"
                elif fid == "settings":
                    info = ""
                else:
                    ss = [s for s in SYSTEMS if s.folder == fid]
                    n = sum(GAME_COUNT.get(s.id, 0) for s in ss)
                    info = f"{n} game" + ("s" if n != 1 else "")
                items.append((ic, name, info, False))
            self.carousel(items, self.fsel)
            hints = [("OK", "Open"), ("ESC", "Exit")]
        elif self.level == "folder":
            items = []
            for s in self.folder_systems():
                n = GAME_COUNT.get(s.id, 0)
                info = "No game needed" if s.no_content else (f"{n} game" + ("s" if n != 1 else "") if n else "No games")
                items.append((s.id, s.name, info, not n and not s.no_content))
            self.carousel(items, self.ssel)
            hints = [("OK", "Open"), ("ESC", "Back")]
        else:
            rows = self.rows()
            at = {"system": "lsel", "store": "tsel", "recent": "rsel", "settings": "esel", "controls": "csel"}[self.level]
            sel = getattr(self, at) % len(rows)
            setattr(self, at, sel)
            with_cover = self.level in ("system", "store", "recent")
            self.listview(rows, sel, 204 if with_cover else W - 4)
            if with_cover:
                self.cover(rows[sel])
            hints = self.list_hints(rows[sel])
            self.counter = f"{sel + 1}/{len(rows)}"
        if self.confirm:
            hints = [("OK", "Yes"), ("ESC", "No")]
        if not self.overlays():
            self.hints(hints)
        # page change: black, then the new page fades in (80 ms + 110 ms)
        t = now - self.dip_t0
        if t < 0.19:
            a = 255 if t < 0.08 else int(255 * (1 - (t - 0.08) / 0.11) ** 2)
            sdl2.SDL_SetRenderDrawBlendMode(g.ren, sdl2.SDL_BLENDMODE_BLEND)
            sdl2.SDL_SetRenderDrawColor(g.ren, *BG, a)
            sdl2.SDL_RenderFillRect(g.ren, None)
            sdl2.SDL_SetRenderDrawBlendMode(g.ren, sdl2.SDL_BLENDMODE_NONE)
            self.animating = True
        sdl2.SDL_RenderPresent(g.ren)

    def status_pill(self):
        """Top right, dark: day and time, the network (ETH, or Wi-Fi bars), the battery."""
        g = self.g
        clock = time.strftime("%a %H:%M")
        b = every(10, "bat", battery)
        kind, level = every(5, "net", network)
        bat = f"{b}%" if b is not None else ""
        net_w = g.width("ETH", 14) if kind == "eth" else 4 * 3 - 1
        w = 10 + g.width(clock, 14) + 7 + net_w + (7 + g.width(bat, 14) if bat else 0) + 10
        self.status_w = w
        x = W - 4 - w
        g.pill(x, 4, w, 20, DARK)
        x += 10
        x += g.text(clock, x, 7, 14, FG) + 7
        if kind == "eth":
            x += g.text("ETH", x, 7, 14, FG)
        else:
            for i, h in enumerate((3, 5, 7, 9)):     # Wi-Fi: 4 bars, faint when off
                g.rect(x + i * 3, 4 + 15 - h, 2, h, FG if kind == "wifi" and level > i else FAINT)
            x += net_w
        if bat:
            g.text(bat, x + 7, 7, 14, FG)

    def title_text(self):
        if self.level == "main":
            return "Optic Retro"
        if self.level in ("folder", "recent", "settings"):
            return FOLDERS[self.fsel][1]
        if self.level == "controls":
            return "Controls · " + ("Xbox" if self.mode == "pad" else "Keys")
        return "Get " + self.sys().name + " games" if self.level == "store" else self.sys().name

    def carousel(self, items, at):
        """The launcher's carousel: middle icon 100 px, beside it 72, then 52; slides 150 ms.
        The middle one is the selection, so its name sits in the white pill."""
        g = self.g
        n = len(items)
        t = min(1.0, (time.time() - self.anim_t0) / CAR_MS)
        off = self.anim_from * (1 - ease(t))
        if t < 1:
            self.animating = True
        for d in (-2, -1, 1, 2, 0):
            if n < 5 and abs(d) == 2:
                continue
            it = items[(at + d) % n]
            x = W / 2 + d * CAR_GAP + off
            size = car_size(x - W / 2)
            light = car_light(x - W / 2) * (0.45 if it[3] else 1)     # no games: dimmer still
            g.icon(it[0], x - size / 2, CAR_CY - size / 2, size, alpha=int(light))
        M = items[at]
        name = g.fit(M[1], 16, W - 40)
        nw = g.width(name, 16) + 20
        g.pill(W / 2 - nw / 2, 124, nw, 20, FG)
        g.text(name, W / 2, 126, 16, INK, "c")
        self.counter = M[2]

    def listview(self, rows, at, width):
        """Rows 22 px every 24 px from y 29. The selection is a white pill that hugs the text
        (full width when the row has a value) and slides 90 ms to a new row."""
        g = self.g
        top = max(0, min(at - 2, len(rows) - VIS))
        bar = len(rows) > VIS
        full = width - 4 - (8 if bar else 0)
        name, sub, ic, _ = rows[at]
        tx = 36 if ic else 16
        tw = min(full, (tx - 4) + g.width(g.fit(name, 16, full - (tx - 4) - 12), 16) + 12) if not sub else full
        ty = Y0 + (at - top) * DY
        # the slide: from where the pill was drawn last, 90 ms ease-out
        now = time.time()
        if self.plate is None or self.plate[4] != (ty, tw):
            cur = self.plate_now() if self.plate else (ty, tw)
            self.plate = (cur[0], cur[1], now, None, (ty, tw)) if self.plate else (ty, tw, now - 1, None, (ty, tw))
        py, pw = self.plate_now()
        if now - self.plate[2] < 0.09:
            self.animating = True
        g.pill(4, py, pw, ROW_H, FG)
        for i, (name, sub, ic, _) in enumerate(rows[top:top + VIS]):
            y = Y0 + i * DY
            on = top + i == at
            fg = INK if on else (DIM if not rows[top + i][3] and self.level == "system" and not ic else FG)
            x = 16
            if ic:
                g.icon(ic, 14, y + (ROW_H - 14) / 2, 14, color=fg)
                x = 36
            right = 4 + full - 12
            subw = 0
            if sub:
                col = DARK if on else (FG if self.level == "controls" else GREY)
                subw = self.value(sub, right, y + 4, col, FG if on else BG) + 8
            g.text(name, x, y + 3, 16, fg, maxw=right - x - subw)
        if bar:
            x = 4 + full + 4
            h = VIS * DY - (DY - ROW_H)
            g.pill(x, Y0, 4, h, DARK)
            th = max(8, h * VIS / len(rows))
            g.pill(x, Y0 + (h - th) * top / max(1, len(rows) - VIS), 4, th, FG)

    def value(self, sub, right, y, col, bg):
        """A row's right-hand value, right-aligned at `right`; words starting with @ are the Xbox
        pad's symbols. Returns its width."""
        g = self.g
        parts = sub.split(" ")
        widths = [14 if w.startswith("@") else g.width(w, 14) for w in parts]
        total = sum(widths) + 8 * (len(parts) - 1)
        x = right - total
        for w, pw in zip(parts, widths):
            if w.startswith("@"):
                self.symbol(w[1:], x, y, col, bg)
            else:
                g.text(w, x, y, 14, col)
            x += pw + 8
        return total

    def symbol(self, name, x, y, col, bg):
        """The Xbox pad's button symbols, 14 px, in whole pixels: the Xbox button (a ring with an
        X), Menu (three stripes), View (two overlapping squares)."""
        g = self.g
        if name == "menu":
            for i in range(3):
                g.rect(x + 2, y + 3 + i * 4, 10, 2, col)
        elif name == "view":
            for (sx, sy) in ((5, 1), (1, 5)):          # back square, then the front one over it
                g.rect(x + sx, y + sy, 8, 8, col)
                g.rect(x + sx + 2, y + sy + 2, 4, 4, bg)
            g.rect(x + 3, y + 7, 4, 4, bg)              # the front square's inside covers the back one
        elif name == "xbox":
            g.pill(x, y, 14, 14, col)
            g.pill(x + 2, y + 2, 10, 10, bg)
            for i in range(6):                           # the X: two 2 px diagonals
                g.rect(x + 4 + i, y + 4 + i, 1, 1, col)
                g.rect(x + 5 + i, y + 4 + i, 1, 1, col)
                g.rect(x + 9 - i, y + 4 + i, 1, 1, col)
                g.rect(x + 8 - i, y + 4 + i, 1, 1, col)

    def plate_now(self):
        y0, w0, t0, _, (y1, w1) = self.plate
        t = min(1.0, (time.time() - t0) / 0.09)
        e = 1 - (1 - t) ** 3
        return y0 + (y1 - y0) * e, w0 + (w1 - w0) * e

    def cover(self, row):
        """The selected game's cover beside the list (content keeps its colours); none: the
        console's icon, faint."""
        g = self.g
        x, y, w, h = 212, Y0, W - 4 - 212, VIS * DY - (DY - ROW_H)
        name, sub, ic, p = row
        sysid, game, url = None, None, None
        if self.level == "system" and p:
            sysid, game = self.sys().id, p
        elif self.level == "recent" and p:
            sysid, game = p["sys"], p["path"]
        if sysid and game and game != "-":
            e = catalogue_entry(sysid, game)
            url = e.get("cover") if e else None
        if self.level == "store" and p:
            sysid, game, url = self.sys().id, p["file"], p.get("cover")
        if not ic and sysid and game and game != "-":
            c = cover_path(sysid, game)
            if c:
                if g.image(c, x, y, w, h, smooth=False):
                    return
            elif c is None:
                find_cover(sysid, game, url)
        sid = ic or sysid or (self.sys().id if self.level in ("system", "store") else "ui-history")
        g.icon(sid, x + w / 2 - 28, y + h / 2 - 28, 56, color=FAINT)

    def list_hints(self, row):
        p = row[3]
        if self.level == "system":
            if row[2] == "ui-menu_updater":
                return [("OK", "Get"), ("H", "Keys"), ("ESC", "Back")]
            if p and p != "-":
                return [("OK", "Play"), ("Y", "Del"), ("H", "Keys"), ("ESC", "Back")]
            return [("OK", "Play"), ("H", "Keys"), ("ESC", "Back")] if p else [("H", "Keys"), ("ESC", "Back")]
        if self.level == "controls":
            return [("ESC", "Back")]
        if self.level == "store":
            if not p or row[1] == "installed":
                return [("ESC", "Back")]
            return [("OK", "Get"), ("ESC", "Back")]
        if self.level == "recent":
            return [("OK", "Continue"), ("ESC", "Back")] if p else [("ESC", "Back")]
        if self.level == "settings" and p == "theme":
            return [("OK", "Change"), ("ESC", "Back")]
        return [("OK", "Open"), ("ESC", "Back")] if p else [("ESC", "Back")]

    def hints(self, items):
        """Bottom line: n/N (or the carousel's info) at the left; at the right each key in a
        small white pill (a white circle with A/B/Y on a controller), then what it does."""
        g = self.g
        if self.counter:
            g.text(g.fit(self.counter, 14, 120), 8, FOOT_Y + 1, 14, FG)
        pad = self.mode == "pad"
        names = {"OK": "A", "ESC": "B", "Y": "Y", "H": "X"} if pad else {}
        parts = []
        for k, what in items:
            k = names.get(k, k)
            kw = 16 if pad else g.width(k, 14) + 10
            parts.append((k, kw, what))
        total = sum(kw + 4 + g.width(w, 14) for _, kw, w in parts) + 10 * (len(parts) - 1)
        x = W - 8 - total
        for k, kw, what in parts:
            g.pill(x, 151, kw, 16, FG)
            g.text(k, x + kw / 2, 152, 14, INK, "c")
            x += kw + 4
            x += g.text(what, x, FOOT_Y + 1, 14, FG) + 10

    def overlays(self):
        """Messages (toasts, questions, downloads) take the hint line as a dark pill; a download
        also gets a pill bar above it. True when the hint line was used."""
        g = self.g
        prog = None
        if self.confirm:
            q = g.fit(self.confirm[0], 14, W - 30)
            qw = g.width(q, 14) + 20
            g.pill(W / 2 - qw / 2, 124, qw, 20, DARK)
            g.text(q, W / 2, 127, 14, FG, "c")
            return False                      # the hints say OK Yes / ESC No
        if self.job and not self.job.finished:
            msg = self.job.text
            prog = self.job.done / self.job.total if self.job.total else None
        elif self.toast and time.time() < self.toast_until:
            msg = self.toast
        else:
            return False
        g.rect(0, 146, W, H - 146, BG)
        msg = g.fit(msg, 14, W - 28)
        g.pill(4, 148, W - 8, 20, DARK)
        g.text(msg, 14, 151, 14, FG)
        if self.job and not self.job.finished:
            g.pill(4, 138, W - 8, 6, DARK)
            if prog is None:                  # unknown length: a sliding pill
                u = (time.time() % 1.1) / 1.1
                bw = (W - 8) / 4
                g.pill(4 + (W - 8 - bw) * (0.5 - 0.5 * math.cos(u * 2 * math.pi)), 138, bw, 6, FG)
                self.animating = True
            elif prog > 0:
                g.pill(4, 138, max(6, (W - 8) * min(1, prog)), 6, FG)
        return True

    # --- input
    def act(self, k):
        self.dirty = True
        if self.confirm:
            q, fn = self.confirm
            self.confirm = None
            if k == "a":
                fn()
            return
        if self.job and not self.job.finished:
            return               # wait for the download
        if self.level == "main":
            n = len(FOLDERS)
            if k in ("left", "up"):
                self.fsel = (self.fsel - 1) % n
                self.slide(-1)
            elif k in ("right", "down"):
                self.fsel = (self.fsel + 1) % n
                self.slide(1)
            elif k == "a":
                fid = FOLDERS[self.fsel][0]
                if fid == "continue":
                    self.level, self.rsel = "recent", 0
                elif fid == "settings":
                    self.level, self.esel = "settings", 0
                else:
                    self.level = "folder"
                    ss = self.folder_systems()
                    self.ssel = next((i for i, s in enumerate(ss) if GAME_COUNT.get(s.id)), 0)
            elif k == "b":
                self.running = False
        elif self.level == "folder":
            n = len(self.folder_systems())
            if k in ("left", "up"):
                self.ssel = (self.ssel - 1) % n
                self.slide(-1)
            elif k in ("right", "down"):
                self.ssel = (self.ssel + 1) % n
                self.slide(1)
            elif k == "a":
                self.level = "system"
                self.lsel = 1 if (GAME_COUNT.get(self.sys().id) or self.sys().no_content) else 0
            elif k == "b":
                self.level = "main"
        else:
            rows = self.rows()
            at = {"system": "lsel", "store": "tsel", "recent": "rsel", "settings": "esel", "controls": "csel"}[self.level]
            sel = getattr(self, at)
            if k in ("up", "left"):
                setattr(self, at, (sel - 1) % len(rows))
            elif k in ("down", "right"):
                setattr(self, at, (sel + 1) % len(rows))
            elif k == "b":
                self.level = {"store": "system", "system": "folder", "controls": "system"}.get(self.level, "main")
                count_games()
            elif k == "a":
                self.choose(rows[sel % len(rows)])
            elif k == "x" and self.level == "system":
                self.level, self.csel = "controls", 0
            elif k == "y" and self.level == "system":
                p = rows[sel % len(rows)][3]
                if p and p != "-":
                    self.confirm = (f"Delete {title_of(self.sys().id, p)}?", lambda: self.delete(p))

    def slide(self, d):
        """The carousel moved one step: start its 150 ms slide from where it was."""
        t = min(1.0, (time.time() - self.anim_t0) / CAR_MS)
        self.anim_from = self.anim_from * (1 - ease(t)) + d * CAR_GAP
        self.anim_t0 = time.time()

    def delete(self, path):
        try:
            os.unlink(path)
        except OSError as e:
            self.say(str(e))
        count_games()

    def say(self, text, secs=2.5):
        self.toast, self.toast_until = text, time.time() + (secs if secs != 2.5 else (1.6 if len(text) < 30 else 4))

    def choose(self, row):
        name, sub, ic, p = row
        if self.level == "system":
            if ic == "ui-menu_updater":
                cat = self.catalogue_for(self.sys())
                if cat is None:
                    CATALOGUE["data"] = None
                    self.say("No internet: can't get games")
                elif not cat:
                    self.say(f"No free {self.sys().name} games online yet")
                else:
                    self.level, self.tsel = "store", 0
            elif p:
                self.play(self.sys().id, p)
        elif self.level == "store" and p:
            if sub == "installed" or p["id"] in self.dl and not self.dl[p["id"]].finished:
                return
            self.download_game(self.sys(), p)
        elif self.level == "recent" and p:
            self.play(p["sys"], p["path"])
        elif self.level == "settings":
            if p == "update":
                self.job = Job("Checking for updates", update_engine)
            elif p == "delete":
                self.confirm = ("Delete the emulators?", self.delete_engine)
            elif p == "theme":
                state["theme"] = "dark" if state.get("theme") == "white" else "white"
                save_json(STATE_FILE, state)
                apply_theme(state["theme"] == "white")
                self.g.texts.clear()
                self.drawn_level = None
            elif p == "credits":
                self.say("Icons: libretro XMB Monochrome (CC BY 4.0) · RetroArch (GPLv3) · games: Homebrew Hub", 6)
            elif p == "exit":
                self.running = False

    def delete_engine(self):
        for d in (BIN, CORES):
            shutil.rmtree(d, ignore_errors=True)
        try:
            os.unlink(os.path.join(SHARE, "installed.json"))
        except OSError:
            pass
        self.say("Emulators deleted (saves kept)")

    def download_game(self, s, gm):
        dest = os.path.join(s.dir, gm["file"])

        def run(job):
            fetch(gm["url"], dest, job.progress, timeout=60)
            state["titles"][s.id + "/" + gm["file"]] = gm["title"].strip()
            save_json(STATE_FILE, state)
            if gm.get("cover"):
                try:
                    fetch(gm["cover"], os.path.join(COVERS, s.id, os.path.splitext(gm["file"])[0] + ".png"), timeout=20)
                except Exception:
                    pass
        self.dl[gm["id"]] = Job(gm["title"], run)

    # --- playing
    def play(self, sysid, game):
        s = BY_ID[sysid]
        need = engine_files(sysid)
        if need is None and not (os.path.exists(os.path.join(BIN, "retroarch")) and
                                 os.path.exists(os.path.join(CORES, s.core + "_libretro.so"))):
            self.say(f"Can't download the {s.name} emulator right now" if not fetch_json("engine.json", 7 * 86400)
                     else f"No {s.name} emulator yet")
            return
        if need:
            size = sum(e.get("size", 0) for _, e in need)
            self.job = Job(f"Getting the {s.name} emulator · {human(size)}", lambda j: install_engine(j, need))
            self.after_job = lambda: self.play(sysid, game)
            return
        self.launch(s, game)

    def launch(self, s, game):
        g = self.g
        if TEST_ONLY:                      # --keys: pictures only, never start a game
            self.say(f"Would play {title_of(s.id, game) if game != '-' else s.name}")
            return
        state["recent"] = [r for r in state["recent"] if not (r["sys"] == s.id and r["path"] == game)]
        state["recent"].insert(0, {"sys": s.id, "path": game})
        del state["recent"][20:]
        save_json(STATE_FILE, state)
        hdmi = g.tv
        cfg, over = write_retroarch_cfg(hdmi)
        cmd = [os.path.join(BIN, "retroarch"), "--config", cfg, "--appendconfig", over,
               "-L", os.path.join(CORES, s.core + "_libretro.so")]
        if game != "-":
            cmd.append(game)
        if os.environ.get("OPTIC_RETRO_DEBUG"):
            cmd.append("--verbose")
        if os.access(PAD_WRAPPER, os.X_OK):
            cmd = [PAD_WRAPPER, "--"] + cmd
        self.say("Starting…", 30)
        self.draw()
        log = open(os.path.join(CACHE, "retroarch.log"), "w")
        try:
            p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            self.say(str(e))
            return
        # while the game runs (cage shows it on top): keep answering the compositor, nothing else
        ev = sdl2.SDL_Event()
        while p.poll() is None:
            sdl2.SDL_WaitEventTimeout(ctypes.byref(ev), 200)
            sdl2.SDL_FlushEvents(sdl2.SDL_FIRSTEVENT, sdl2.SDL_LASTEVENT)
        log.close()
        time.sleep(0.2)
        sdl2.SDL_FlushEvents(sdl2.SDL_FIRSTEVENT, sdl2.SDL_LASTEVENT)
        self.toast = ""
        if p.returncode not in (0, None) and p.returncode > 0:
            self.say("The game stopped (see ~/.cache/optic-retro/retroarch.log)", 4)
        self.mode = input_mode()
        self.dirty = True

    def tick(self):
        """Background work finished?"""
        if self.job and self.job.finished:
            j, self.job = self.job, None
            if j.error:
                self.say(j.error, 3)
                self.after_job = None
            else:
                if j.text in ("Up to date",) or j.text.endswith("updated"):
                    self.say(j.text)
                if self.after_job:
                    fn, self.after_job = self.after_job, None
                    fn()
            self.dirty = True
        for gid, j in list(self.dl.items()):
            if j.finished:
                del self.dl[gid]
                if j.error:
                    self.say(f"{j.text}: {j.error}", 3)
                else:
                    self.say(f"{j.text} installed")
                count_games()
                self.dirty = True


def main():
    global WAKE
    args = sys.argv[1:]
    opt = {}
    while args:
        a = args.pop(0)
        if a in ("--size", "--keys", "--shot"):
            opt[a] = args.pop(0)
    os.makedirs(CACHE, exist_ok=True)
    sdl2.SDL_SetHint(b"SDL_RENDER_SCALE_QUALITY", b"1")
    sdl2.SDL_SetHint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"0")
    if sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_GAMECONTROLLER | sdl2.SDL_INIT_EVENTS) != 0:
        sys.exit("SDL: " + sdl2.SDL_GetError().decode())
    ttf.TTF_Init()
    img.IMG_Init(img.IMG_INIT_PNG | img.IMG_INIT_JPG)
    WAKE = sdl2.SDL_RegisterEvents(1)
    if "--size" in opt:
        w, h = map(int, opt["--size"].split("x"))
        win = sdl2.SDL_CreateWindow(b"Optic Retro", 0, 0, w, h, 0)
    else:
        win = sdl2.SDL_CreateWindow(b"Optic Retro", 0, 0, 320, 170, sdl2.SDL_WINDOW_FULLSCREEN_DESKTOP)
    ren = sdl2.SDL_CreateRenderer(win, -1, sdl2.SDL_RENDERER_ACCELERATED) or sdl2.SDL_CreateRenderer(win, -1, sdl2.SDL_RENDERER_SOFTWARE)
    sdl2.SDL_ShowCursor(0)
    w, h = ctypes.c_int(), ctypes.c_int()
    sdl2.SDL_GetRendererOutputSize(ren, ctypes.byref(w), ctypes.byref(h))
    app = App(Gfx(ren, w.value, h.value))

    if "--keys" in opt:     # testing: press keys, draw, save a picture
        for c in opt["--keys"]:
            app.anim_t0 = 0
            app.act({"j": "a", "k": "b", "i": "y", "h": "x", "w": "up", "s": "down", "a": "left", "d": "right"}[c])
            deadline = time.time() + 8
            while app.job and not app.job.finished and time.time() < deadline:
                time.sleep(0.1)
            app.tick()
        app.anim_from, app.dip_t0, app.drawn_level, app.plate = 0, 0, app.level, None
        app.draw()                       # asks for the covers it shows
        deadline = time.time() + 15
        while _cover_jobs and time.time() < deadline:
            time.sleep(0.2)
        app.anim_from, app.dip_t0, app.plate = 0, 0, None
        if os.environ.get("OPTIC_RETRO_MID"):
            app.slide(1)
            app.anim_t0 = time.time() - CAR_MS * float(os.environ["OPTIC_RETRO_MID"])
        app.draw()
        if "--shot" in opt:
            surf = sdl2.SDL_CreateRGBSurfaceWithFormat(0, app.g.w, app.g.h, 32, sdl2.SDL_PIXELFORMAT_ARGB8888)
            sdl2.SDL_RenderReadPixels(ren, None, sdl2.SDL_PIXELFORMAT_ARGB8888, surf.contents.pixels, surf.contents.pitch)
            img.IMG_SavePNG(surf, opt["--shot"].encode())
        return

    pads = {}
    held, next_rep = None, 0
    ev = sdl2.SDL_Event()
    # moving: F Z X C (no fn needed), or the fn arrows (also their plain keys ; , . /), as in the
    # other Optic CPZ apps
    KEYS = {sdl2.SDLK_UP: "up", sdl2.SDLK_f: "up", sdl2.SDLK_SEMICOLON: "up",
            sdl2.SDLK_DOWN: "down", sdl2.SDLK_x: "down", sdl2.SDLK_PERIOD: "down",
            sdl2.SDLK_LEFT: "left", sdl2.SDLK_z: "left", sdl2.SDLK_COMMA: "left",
            sdl2.SDLK_RIGHT: "right", sdl2.SDLK_c: "right", sdl2.SDLK_SLASH: "right",
            sdl2.SDLK_RETURN: "a", sdl2.SDLK_KP_ENTER: "a", sdl2.SDLK_j: "a", sdl2.SDLK_SPACE: "a",
            sdl2.SDLK_ESCAPE: "b", sdl2.SDLK_BACKSPACE: "b", sdl2.SDLK_k: "b", sdl2.SDLK_y: "y", sdl2.SDLK_DELETE: "y", sdl2.SDLK_h: "x"}
    SCANS = {sdl2.SDL_SCANCODE_UP: "up", sdl2.SDL_SCANCODE_F: "up", sdl2.SDL_SCANCODE_SEMICOLON: "up",
             sdl2.SDL_SCANCODE_DOWN: "down", sdl2.SDL_SCANCODE_X: "down", sdl2.SDL_SCANCODE_PERIOD: "down",
             sdl2.SDL_SCANCODE_LEFT: "left", sdl2.SDL_SCANCODE_Z: "left", sdl2.SDL_SCANCODE_COMMA: "left",
             sdl2.SDL_SCANCODE_RIGHT: "right", sdl2.SDL_SCANCODE_C: "right", sdl2.SDL_SCANCODE_SLASH: "right"}
    BTNS = {sdl2.SDL_CONTROLLER_BUTTON_A: "a", sdl2.SDL_CONTROLLER_BUTTON_B: "b", sdl2.SDL_CONTROLLER_BUTTON_Y: "y", sdl2.SDL_CONTROLLER_BUTTON_X: "x",
            sdl2.SDL_CONTROLLER_BUTTON_START: "a", sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: "up",
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: "down", sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: "left",
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: "right"}
    stick = {"x": 0, "y": 0}
    while app.running:
        busy = app.job or app.dl or _cover_jobs or (app.toast and time.time() < app.toast_until) or app.animating
        timeout = 16 if app.animating else (100 if busy or held else 1000)
        if sdl2.SDL_WaitEventTimeout(ctypes.byref(ev), timeout):
            while True:
                t = ev.type
                if t == sdl2.SDL_QUIT:
                    app.running = False
                elif t == sdl2.SDL_KEYDOWN:
                    sym = ev.key.keysym.sym
                    k = KEYS.get(sym) or SCANS.get(ev.key.keysym.scancode)
                    if sym in (sdl2.SDLK_VOLUMEUP, sdl2.SDLK_VOLUMEDOWN):
                        subprocess.Popen(["optic", "volume", "up" if sym == sdl2.SDLK_VOLUMEUP else "down"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    elif k and (not ev.key.repeat or k in ("up", "down", "left", "right")):
                        if app.mode != "keys":
                            app.mode = "keys"
                            set_input_mode("keys")
                        app.act(k)
                elif t == sdl2.SDL_CONTROLLERDEVICEADDED:
                    c = sdl2.SDL_GameControllerOpen(ev.cdevice.which)
                    if c:
                        pads[sdl2.SDL_JoystickInstanceID(sdl2.SDL_GameControllerGetJoystick(c))] = c
                elif t == sdl2.SDL_CONTROLLERDEVICEREMOVED:
                    c = pads.pop(ev.cdevice.which, None)
                    if c:
                        sdl2.SDL_GameControllerClose(c)
                elif t == sdl2.SDL_CONTROLLERBUTTONDOWN:
                    k = BTNS.get(ev.cbutton.button)
                    if k:
                        if app.mode != "pad":
                            app.mode = "pad"
                            set_input_mode("pad")
                        app.act(k)
                        if k in ("up", "down", "left", "right"):
                            held, next_rep = k, time.time() + 0.35
                elif t == sdl2.SDL_CONTROLLERBUTTONUP:
                    if BTNS.get(ev.cbutton.button) == held:
                        held = None
                elif t == sdl2.SDL_CONTROLLERAXISMOTION and ev.caxis.axis in (0, 1):
                    ax = "x" if ev.caxis.axis == 0 else "y"
                    val = ev.caxis.value
                    d = 1 if val > 20000 else (-1 if val < -20000 else 0)
                    if d != stick[ax]:
                        stick[ax] = d
                        if d:
                            k = {("x", 1): "right", ("x", -1): "left", ("y", 1): "down", ("y", -1): "up"}[(ax, d)]
                            if app.mode != "pad":
                                app.mode = "pad"
                                set_input_mode("pad")
                            app.act(k)
                            held, next_rep = k, time.time() + 0.35
                        elif held:
                            held = None
                elif t == WAKE:
                    app.dirty = True
                if not sdl2.SDL_PollEvent(ctypes.byref(ev)):
                    break
        if held and time.time() >= next_rep:
            app.act(held)
            next_rep = time.time() + 0.09
        app.tick()
        if app.dirty or busy:
            app.dirty = False
            app.animating = False
            app.draw()
    save_json(STATE_FILE, state)


if __name__ == "__main__":
    main()
