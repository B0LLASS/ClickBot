import os
import sys
import base64
import json
import time
import threading
import random
import re
import collections
import difflib
import glob
import ctypes
from ctypes import wintypes

import numpy as np
import cv2
import bettercam
import psutil
import tkinter as tk
import customtkinter as ctk
from PIL import Image
from pynput import keyboard as kb
from pynput import mouse as ms
from pynput.mouse import Controller as MouseCtl, Button as MB
from pynput.keyboard import Controller as KbCtl, Key as KbKey

user32 = ctypes.windll.user32
mouse = MouseCtl()
kbd   = KbCtl()

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")

# ---------- low level HID-style mouse ----------
PUL = ctypes.POINTER(ctypes.c_ulong)
class _MI(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", PUL)]
class _U(ctypes.Union):
    _fields_ = [("mi", _MI)]
class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]
MOUSEEVENTF_MOVE      = 0x0001
MOUSEEVENTF_LEFTDOWN  = 0x0002
MOUSEEVENTF_LEFTUP    = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP   = 0x0010

def _send(flags, dx=0, dy=0):
    extra = ctypes.c_ulong(0)
    inp = _INPUT(type=0, u=_U(mi=_MI(int(dx), int(dy), 0, flags, 0, ctypes.pointer(extra))))
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))

def hid_move(dx, dy): _send(MOUSEEVENTF_MOVE, dx, dy)
def hid_lclick():
    _send(MOUSEEVENTF_LEFTDOWN)
    time.sleep(random.uniform(0.03, 0.07))
    _send(MOUSEEVENTF_LEFTUP)
def hid_rdown(): _send(MOUSEEVENTF_RIGHTDOWN)
def hid_rup():   _send(MOUSEEVENTF_RIGHTUP)

def cursor():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y

def _bez(p0, p1, p2, p3, t):
    u = 1 - t
    return (u*u*u*p0[0] + 3*u*u*t*p1[0] + 3*u*t*t*p2[0] + t*t*t*p3[0],
            u*u*u*p0[1] + 3*u*u*t*p1[1] + 3*u*t*t*p2[1] + t*t*t*p3[1])

view = {"at": (0, 0), "tall": 0, "wide": 0, "dots": 1.0}      # where the Roblox picture is on the screen
# Buttons to stay off: left, top, right, bottom in view heights. Below zero counts from the right side of the view.
KEEP_OUT = ((0.0, 0.36, 0.14, 0.69),             # Shop and Index
            (-0.265, 0.40, 0.0, 0.489),          # Xmas Pass. The paw starts right below it, at 0.499
            (-0.30, 0.80, 0.0, 0.96))            # x2 Range
TOP_BAR = (440, 64)                              # Roblox's own buttons: the same pixels on any screen, times Windows scaling

def menu_buttons():
    """The zones to stay off in screen points."""
    (left, top), tall, wide = view["at"], view["tall"], view["wide"]
    yield left, top, left + TOP_BAR[0] * view["dots"], top + TOP_BAR[1] * view["dots"]
    for a, b, c, d in KEEP_OUT:
        side = left + wide if a < 0 else left
        yield side + a * tall, top + b * tall, side + c * tall, top + d * tall

def on_menu_button(x, y):
    """The zone this screen point is in, or None. The mouse goes around it.

    Only for the way there: menus open on top of these buttons, so what was recognized may be clicked anywhere."""
    if not view["tall"]: return None
    return next((z for z in menu_buttons() if z[0] <= x < z[2] and z[1] <= y < z[3]), None)

def beside_buttons(x, y):
    """The point itself, or the closest one outside those buttons and still in the view."""
    zone = on_menu_button(x, y)
    if zone is None: return x, y
    (left, top), (a, b, c, d) = view["at"], zone
    out = [(a - 2, y), (c + 1, y), (x, b - 2), (x, d + 1)]
    out = [p for p in out if left <= p[0] < left + view["wide"] and top <= p[1] < top + view["tall"]]
    return min(out, key=lambda p: abs(p[0] - x) + abs(p[1] - y))

def on_top_bar(x, y):
    """Nothing of the game is ever on top of Roblox's own buttons, so a find there is always wrong."""
    a, b, c, d = next(menu_buttons())
    return a <= x < c and b <= y < d

def keep_middle():
    """The scope locks the mouse in the middle. If it is loose instead, put it back. True when it had to."""
    if not view["tall"]: return False
    x, y = view["at"][0] + view["wide"] // 2, view["at"][1] + view["tall"] // 2
    if max(abs(a - b) for a, b in zip(cursor(), (x, y))) < 0.2 * view["tall"]: return False
    user32.SetCursorPos(x, y)
    return True

def human_move(target, duration=None):
    start = cursor()
    dx = target[0] - start[0]; dy = target[1] - start[1]
    dist = (dx*dx + dy*dy) ** 0.5
    if dist < 2: return
    if duration is None:
        duration = min(0.45, 0.12 + dist / 1800.0)
    perp = (-dy / dist, dx / dist)
    off1 = random.uniform(-0.25, 0.25) * dist
    off2 = random.uniform(-0.25, 0.25) * dist
    c1 = (start[0] + dx*0.33 + perp[0]*off1, start[1] + dy*0.33 + perp[1]*off1)
    c2 = (start[0] + dx*0.66 + perp[0]*off2, start[1] + dy*0.66 + perp[1]*off2)
    steps = max(18, int(duration * 180))
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)
        bx, by = _bez(start, c1, c2, target, t)
        bx, by = beside_buttons(bx + random.uniform(-0.4, 0.4), by + random.uniform(-0.4, 0.4))
        user32.SetCursorPos(int(bx), int(by))    # exact: relative steps overshoot with other pointer settings
        time.sleep(duration / steps)
    user32.SetCursorPos(int(target[0]), int(target[1]))
    hid_move(1, 0); hid_move(-1, 0)              # Roblox only notices real movement

# ---------- Roblox focus ----------
def is_roblox(hwnd):
    title = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(hwnd, title, 64)
    if not title.value: return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        name = psutil.Process(pid.value).name().lower()
    except Exception:
        name = ""
    if "studio" in name: return False
    return "roblox" in name or title.value == "Roblox"   # Store version hides its process name

def roblox_focused():
    hwnd = user32.GetForegroundWindow()
    return bool(hwnd) and is_roblox(hwnd)

def find_roblox_hwnd():
    result = [None]
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, lparam):
        if user32.IsWindowVisible(hwnd) and is_roblox(hwnd):
            result[0] = hwnd
            return False
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return result[0]

def focus_roblox_window():
    if roblox_focused(): return True
    hwnd = find_roblox_hwnd()
    if not hwnd: return False
    # Alt tap unlocks SetForegroundWindow restriction
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.08)
    return roblox_focused()

# ---------- vision ----------
ORANGE_STRIP = (np.array([13, 120, 195]), np.array([26, 255, 255]))
EQUIP_GREEN  = (np.array([42, 110, 150]), np.array([62, 255, 255]))
PAW_ORANGE   = (np.array([15, 160, 200]), np.array([30, 255, 255]))
PAW_BLUE     = (np.array([100, 200, 180]), np.array([115, 255, 255]))

circle_sizes = (0.055, 0.063, 0.071, 0.076, 0.082, 0.090)   # radius as a part of the screen height
_circle_kernels = {}

def find_purple_circle(hsv, sizes=circle_sizes):
    """The spot most like the 2x circle: (score, x, y, size), positions in parts of the height.

    Looks for the whole picture: purple disc, black rim, yellow hand, no purple around it.
    A clear circle scores above 1.0, a half covered one 0.55 to 0.8."""
    h, w = hsv.shape[:2]
    small = cv2.resize(hsv, (round(w * 360 / h), 360), interpolation=cv2.INTER_AREA)
    fill = cv2.inRange(small, np.array([129, 85, 75]), np.array([143, 190, 255])).astype(np.float32) / 255
    hand = cv2.inRange(small, np.array([18, 90, 80]), np.array([28, 190, 255])).astype(np.float32) / 255
    dark = (small[..., 2] < 70).astype(np.float32)
    best = (0.0, 0.0, 0.0, 0.0)
    for size in sizes:
        if size not in _circle_kernels:
            n = int(360 * size * 1.45)
            y, x = np.mgrid[-n:n+1, -n:n+1]
            d = np.hypot(x, y) / (360 * size)
            parts = (d < 0.90, (d > 0.97) & (d < 1.08), (d > 1.15) & (d < 1.42))
            _circle_kernels[size] = [(k / k.sum()).astype(np.float32) for k in parts]
        inside, rim, around = _circle_kernels[size]
        score = (cv2.filter2D(fill + 0.5 * hand, -1, inside, borderType=cv2.BORDER_CONSTANT)
                 + 0.6 * cv2.filter2D(dark, -1, rim, borderType=cv2.BORDER_CONSTANT)
                 - 0.8 * cv2.filter2D(fill, -1, around, borderType=cv2.BORDER_CONSTANT))
        _, top, _, (x, y) = cv2.minMaxLoc(score)
        if top > best[0]: best = (float(top), x / 360, y / 360, size)
    return best

class CircleCoach:
    """Times the 2x circles and learns from the ones that were missed.

    A clear circle is always followed. A doubtful one is tried once: when it goes away after
    being clicked it was real, and that spot needs less proof next time. When it stays it was
    something else, and the spot is left alone."""
    clear, doubtful = 0.90, 0.52

    def __init__(self, path=None):
        self.path = path
        self.data = {"spots": [], "gaps": [], "size": None, "caught": 0, "missed": 0}
        try:
            with open(path, encoding="utf-8") as f: self.data.update(json.load(f))
        except Exception: pass
        self.pause()

    def pause(self):
        """Forget what is on screen: the bot was off or a popup was in the way."""
        self.now, self.last_seen, self.bad, self.began = None, None, [], None

    def _near(self, spots, x, y):
        return next((s for s in spots if abs(s[0]-x) < 0.08 and abs(s[1]-y) < 0.08), None)

    def step(self, t, found, pointer, width):
        """Returns (x, y) to go to, or None. Sizes and positions are in parts of the height."""
        score, x, y, size = found
        if self.began is None: self.began = t
        spots, cur = self.data["spots"], self.now
        # Doubtful ones only in the middle, away from the shop and Robux buttons at the sides.
        middle = 0.15 * width < x < 0.75 * width and 0.12 < y < 0.75
        ok = score >= self.clear or score >= self.doubtful and middle and not self._near(self.bad, x, y)
        if ok and score < self.clear and t - self.began < 1.0:
            self.bad.append([x, y]); ok = False   # was there before we started, so not a popup
        if cur and (not ok or abs(cur["x"]-x) + abs(cur["y"]-y) > 0.05) and (ok or t - cur["last"] > 0.3):
            self._ended(cur)
            cur = self.now = None
        if not ok: return None
        if cur is None:
            cur = self.now = {"x": x, "y": y, "since": t, "best": 0.0, "touched": None}
        cur.update(last=t, best=max(cur["best"], score))
        if score >= self.clear: self.data["size"] = size
        known = self._near(spots, x, y)
        if cur["touched"] is None and np.hypot(pointer[0]-x, pointer[1]-y) < size * 0.9: cur["touched"] = t
        if cur["best"] < self.clear:
            if cur["touched"] is not None and t - cur["touched"] > 1.5:
                self.bad.append([x, y])          # still there after clicking: not a circle
                if known: spots.remove(known)
                self.now = None
                return None
            if not known and t - cur["since"] < 0.4: return None
        return x, y

    def _ended(self, cur):
        if cur["touched"] is None and cur["best"] < self.clear: return     # never knew what it was
        caught = cur["touched"] is not None
        self.data["caught" if caught else "missed"] += 1
        if (not caught or cur["best"] < self.clear) and not self._near(self.data["spots"], cur["x"], cur["y"]):
            self.data["spots"] = (self.data["spots"] + [[round(cur["x"], 3), round(cur["y"], 3)]])[-40:]
        if self.last_seen is not None:
            self.data["gaps"] = (self.data["gaps"] + [round(cur["since"] - self.last_seen, 2)])[-50:]
        self.last_seen = cur["since"]
        if self.path:
            try:
                with open(self.path, "w", encoding="utf-8") as f: json.dump(self.data, f)
            except OSError: pass

    def stats(self, t):
        """Reached, missed, usual time between two circles, time to the next one."""
        d, every, after = self.data, "-", "-"
        if len(d["gaps"]) >= 3:
            gap = float(np.median(d["gaps"]))
            every = f"{gap:.1f}s"
            if self.last_seen is not None: after = f"{max(0.0, self.last_seen + gap - t):.0f}s"
        return str(d["caught"]), str(d["missed"]), every, after

def modal_open(hsv):
    h, w = hsv.shape[:2]
    m = cv2.inRange(hsv, np.array([105, 180, 220]), np.array([120, 255, 255]))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3,3), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        a = cv2.contourArea(c)
        if a < 2500 or a > 60000: continue
        x, y, bw, bh = cv2.boundingRect(c)
        if bh == 0: continue
        if bw / bh < 4.0: continue
        if a / (bw*bh) < 0.75: continue
        cx = x + bw/2
        if cx < w*0.25 or cx > w*0.75: continue
        return True
    return False

def _largest_blob(mask, min_area=400):
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_a = None, 0
    for c in cnts:
        a = cv2.contourArea(c)
        if a < min_area: continue
        if a > best_a:
            best_a = a; best = c
    if best is None: return None
    x, y, bw, bh = cv2.boundingRect(best)
    return (x + bw//2, y + bh//2, bw, bh, best_a)

def button_side(hsv):
    """The view width to size buttons by. Buttons grow with the height, so extra width on ultrawide screens does not count."""
    h, w = hsv.shape[:2]
    return min(w, h * 1.9)

def equip_box(hsv):
    # A green pill with white text and a dark frame. The grass floor has neither.
    h, w = hsv.shape[:2]
    side = button_side(hsv)
    green = cv2.inRange(hsv, *EQUIP_GREEN)
    cnts, _ = cv2.findContours(green, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        if not (side*0.08 < bw < side*0.45 and 3 < bw/bh < 9): continue
        if cv2.contourArea(c) < 0.85 * bw * bh: continue
        inner = hsv[y:y+bh, x:x+bw]
        text = ((inner[..., 1] < 40) & (inner[..., 2] > 220)).mean()
        g = max(4, bh // 12)
        rim = np.concatenate([hsv[max(0, y-g):y, x:x+bw].reshape(-1, 3),
                              hsv[y+bh:y+bh+g, x:x+bw].reshape(-1, 3)])
        if 0.06 < text < 0.4 and len(rim) and (rim[:, 2] < 90).mean() > 0.6:
            return x, y, bw, bh
    return None

def find_equip_best(hsv):
    box = equip_box(hsv)
    return box and (box[0] + box[2]//2, box[1] + box[3]//2)

def find_sell_all(hsv):
    """("all" or "sure", place) of the button in the Sell Animals window, or None. Only by its words."""
    h, w = hsv.shape[:2]
    side = button_side(hsv)
    for name, word, low, high in (("sure", "SURE", 13, 32), ("all", "SELLALL", 36, 66)):
        pill = cv2.inRange(hsv, np.array([low, 110, 150]), np.array([high, 255, 255]))
        for c in cv2.findContours(pill, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, bw, bh = cv2.boundingRect(c)
            if not (side*0.05 < bw < side*0.4 and 2.5 < bw/bh < 7 and cv2.contourArea(c) > 0.6 * bw * bh): continue
            text = "".join(p[0] for p in read_text(hsv, (x/w, y/h, (x+bw)/w, (y+bh)/h), (0.2 * bh/h, 0.75 * bh/h), GLYPHS[:26]))
            if alike(text[:len(word)], word) > 0.7: return name, (x + bw//2, y + bh//2)
    return None

def find_window_close(hsv):
    """The orange X tile at the right end of a red window title."""
    h, w = hsv.shape[:2]
    tile = cv2.inRange(hsv, np.array([4, 150, 200]), np.array([22, 255, 255]))
    for c in cv2.findContours(tile, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, bw, bh = cv2.boundingRect(c)
        if not (h*0.03 < bh < h*0.11 and 0.8 < bw/bh < 1.25 and cv2.contourArea(c) > 0.8 * bw * bh): continue
        inner, title = hsv[y:y+bh, x:x+bw], hsv[y:y+bh, max(0, x - 3*bw):max(1, x - bw//3)]
        white = ((inner[..., 1] < 60) & (inner[..., 2] > 220)).mean()
        red = (((title[..., 0] <= 6) | (title[..., 0] >= 174)) & (title[..., 1] > 120) & (title[..., 2] > 150)).mean()
        if 0.08 < white < 0.45 and red > 0.6: return x + bw//2, y + bh//2
    return None

def find_sell_sign(hsv):
    """The floating SELL above the stand: its middle and letter height in parts of the view, or None."""
    h, w = hsv.shape[:2]
    red = (((hsv[..., 0] <= 6) | (hsv[..., 0] >= 174)) & (hsv[..., 1] > 85) & (hsv[..., 1] < 190) & (hsv[..., 2] > 175)).astype(np.uint8)
    n, labels, stats, mids = cv2.connectedComponentsWithStats(red, connectivity=4)
    parts = [i for i in range(1, n) if 0.01*h < stats[i][3] < 0.12*h and 0.35 < stats[i][2]/stats[i][3] < 1.2
             and 0.25 < stats[i][4]/(stats[i][2]*stats[i][3]) < 0.85]
    best, best_score = None, 0.5
    keep = [GLYPHS.index(a) for a in "SEL"]
    for i in parts:                              # start from the S and collect what follows it
        x, y, bw, bh, _ = stats[i]
        row = sorted((j for j in parts if x - 1 <= stats[j][0] < x + 4.2*bh and abs(mids[j][1] - mids[i][1]) < 0.4*bh
                      and 0.7 < stats[j][3]/bh < 1.4), key=lambda j: stats[j][0])
        if len(row) != 4 or row[0] != i: continue
        score = 0
        for j, k in zip(row, (0, 1, 2, 2)):
            x2, y2, w2, h2, _ = stats[j]
            a = (cv2.resize((labels[y2:y2+h2, x2:x2+w2] == j).astype(np.uint8)*255, (16, 24), interpolation=cv2.INTER_AREA) > 127).astype(np.float32).ravel()
            score += float(glyph_shapes[keep[k]] @ ((a - a.mean()) / max(1e-3, a.std()))) / 384 / 4
        if score > best_score:
            best, best_score = (float((mids[row[0]][0] + mids[row[3]][0]) / 2 / w), float(mids[i][1] / h), bh / h), score
    return best

def find_menu_close(hsv):
    """Red ">" tab on the left edge of the pet menu. Measured from Equip Best, so any screen shape and size works."""
    box = equip_box(hsv)
    if box is None: return None
    x, y, wide, tall = box
    x0, x1, y0, y1 = [max(0, int(v)) for v in (x - 0.25*wide, x + 0.02*wide, y + tall/2 - wide, y + tall/2 - 0.5*wide)]
    roi = hsv[y0:y1, x0:x1]
    red = ((roi[..., 0] <= 8) | (roi[..., 0] >= 172)) & (roi[..., 1] > 130) & (roi[..., 2] > 150)
    for c in cv2.findContours(red.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, bw, bh = cv2.boundingRect(c)
        if 0.1*wide < bw < 0.22*wide and 0.7 < bw/bh < 1.4 and cv2.contourArea(c) > 0.75 * bw * bh:
            return x0 + x + bw//2, y0 + y + bh//2
    return None

def _word(name):
    bits = np.unpackbits(np.frombuffer(base64.b64decode(word_shapes[name]), np.uint8))
    return bits.reshape(16, 48).astype(np.float32)

word_shapes = {
    "SELL?": "AAyCAIAAPj/3AcA+fz/3AcB//z/nAcBn4DgHAcBj8DgHAcAjeDyHAcAHfj/HAcAeH7/HAcAcB7+HAcAMQ7gHAcAA47gHAcAA/7/nAcAAfz/3+f8APj/3/f8AAASBIEgA",
    "LEAVE": "wH+BDAz/4H+DnAz/4H+DjA3/4H+Dzh3/4GAHzh3A4HAHxhnA4H8H5zn84H8O5zn84H8OYzH84H4P83H84GAf8/HA4GAf8eHA4H+cOeH//3+YOeH//3+4GMH//3+YGMD/",
    "YES": "IAAAAAAAcA8//4fw+A8//w/8fD8//x/8fH48ABw4Png8AB4AH3g+AB8AD/A/+A/4B+A//Af8B8A//AB+A8A+AAAfA8A8ABwfA8A//z8+A8A//5/8A8A//w/8AYAHnwIA",
}

def reads(hsv, name, cx, cy, bw, bh, angle):
    """How well the white text in a tilted box matches a known word, up to 1."""
    bw, bh = int(bw), int(bh)
    turn = cv2.getRotationMatrix2D((cx, cy), angle, 1)
    turn[0, 2] += bw/2 - cx; turn[1, 2] += bh/2 - cy
    box = cv2.warpAffine(hsv, turn, (bw, bh), flags=cv2.INTER_NEAREST)
    white = ((box[..., 1] < 70) & (box[..., 2] > 190)).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(white)
    small = np.flatnonzero(stats[:, cv2.CC_STAT_AREA] < bw * bh * 0.004)
    white[np.isin(labels, small)] = 0
    ys, xs = np.nonzero(white)
    if len(ys) < 40: return 0.0, None
    white = white[ys.min():ys.max()+1, xs.min():xs.max()+1]
    if not 1.2 < white.shape[1] / white.shape[0] < 5: return 0.0, None
    shape = (cv2.resize(white * 255, (48, 16), interpolation=cv2.INTER_AREA) > 127).astype(np.float32)
    if shape.std() == 0: return 0.0, shape
    return float(np.corrcoef(shape.ravel(), _word(name).ravel())[0, 1]), shape

def find_red_button(hsv, name, wide):
    """A red button with this exact word on it: other red buttons look alike."""
    side = button_side(hsv)
    red = ((hsv[..., 0] <= 8) | (hsv[..., 0] >= 172)) & (hsv[..., 1] > 120) & (hsv[..., 2] > 150)
    cnts, _ = cv2.findContours(red.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        (cx, cy), (a, b), angle = cv2.minAreaRect(c)
        if a < b: a, b, angle = b, a, angle - 90
        if angle < -45: angle += 180
        if not (side*0.05 < a < side*wide and 2*b < a < 4.5*b and abs(angle) < 30): continue
        if cv2.contourArea(cv2.convexHull(c)) < 0.85 * a * b: continue
        if reads(hsv, name, cx, cy, a, b, angle)[0] > 0.6: return int(cx), int(cy)
    return None

def find_sell_button(hsv): return find_red_button(hsv, "SELL?", 0.25)

def find_leave_button(hsv):
    """Shows while standing in the training area."""
    return find_red_button(hsv, "LEAVE", 0.35)

def find_yes_button(hsv):
    """The green YES tile. Its text splits the green into a strip above and one below."""
    side = button_side(hsv)
    green = cv2.inRange(hsv, np.array([40, 120, 130]), np.array([65, 255, 255]))
    n, _, stats, _ = cv2.connectedComponentsWithStats(green)
    strips = [st[:4] for st in stats[1:] if side*0.015 < st[2] < side*0.12 and st[3] < st[2] and st[4] > 100]
    best, best_score = None, 0.6
    for x, y, bw, bh in strips:
        for x2, y2, bw2, bh2 in strips:
            gap = y2 - (y + bh)
            if not (-0.15*bw < gap < 0.7*bw and y2 > y and 0.7 < bw/bw2 < 1.4 and abs(x + bw/2 - x2 - bw2/2) < 0.25*bw): continue
            left, right, bottom = min(x, x2), max(x + bw, x2 + bw2), y2 + bh2
            tall = bottom - y
            if not 0.6 < (right - left) / tall < 1.5: continue
            cx, cy = (left + right) / 2, (y + bottom) / 2
            for angle in range(-12, 13, 3):
                score = reads(hsv, "YES", cx, cy, (right - left) * 1.15, tall * 0.8, angle)[0]
                if score > best_score: best, best_score = (int(cx), int(cy)), score
    return best

def find_paw_button(hsv):
    side = button_side(hsv)
    orange = cv2.inRange(hsv, *PAW_ORANGE)
    blue   = cv2.inRange(hsv, *PAW_BLUE)
    # paw = small orange square containing blue paw-shape inside
    cnts, _ = cv2.findContours(orange, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_a = None, 0
    for c in cnts:
        a = cv2.contourArea(c)
        if not 1500 < a * (1920 / side) ** 2 < 20000: continue
        x, y, bw, bh = cv2.boundingRect(c)
        if bh == 0 or bw == 0: continue
        if not (0.6 < bw/bh < 1.6): continue        # roughly square
        inner = blue[y:y+bh, x:x+bw]
        if cv2.countNonZero(inner) < a * 0.08: continue
        if a > best_a:
            best_a = a; best = (x + bw//2, y + bh//2)
    return best

def find_continue_prompt(hsv):
    # White text on the black bar at the bottom of the reveal screen.
    h, w = hsv.shape[:2]
    bar = hsv[int(h*0.93):, :]
    text = bar[:, int(w*0.30):int(w*0.70)]
    white = (text[..., 1] < 40) & (text[..., 2] > 220)
    return bool((bar[..., 2] < 60).mean() > 0.7 and white.mean() > 0.01)

def reach(m, dx, dy, near, far):
    """Where m has something near to far steps away towards (dx, dy)."""
    out = np.zeros_like(m)
    h, w = m.shape
    for d in range(near, far, 2):
        x, y = dx * d, dy * d
        out[max(0, -y):h - max(0, y), max(0, -x):w - max(0, x)] |= m[max(0, y):h - max(0, -y), max(0, x):w - max(0, -x)]
    return out

def find_ledge(hsv):
    """The orange ledge from any side, in parts of the view, or None:
    both ends of its middle line, and a point on its far side as seen from the lobby.

    Its glowing line has orange all along one side and the lobby's grass on the other.
    Pen fences, signs and effects do not have that orange."""
    h, w = hsv.shape[:2]
    best = None
    for sw in (960, 480, 240, 120):              # up close everything is several times bigger
        sh = sw * h // w
        small = cv2.resize(hsv, (sw, sh), interpolation=cv2.INTER_NEAREST)
        orange = (small[..., 0] >= 8) & (small[..., 0] <= 26) & (small[..., 1] > 140) & (small[..., 2] > 180)
        glow = (small[..., 1] < 120) & (small[..., 2] > 225) & ~((small[..., 0] > 135) & (small[..., 1] > 35))   # not pink
        grass = cv2.inRange(small, np.array([42, 140, 120]), np.array([68, 255, 255])) > 0
        edge = np.zeros_like(glow)
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            edge |= glow & reach(orange, dx, dy, 1, 14) & reach(grass, -dx, -dy, 1, 24)
        edge[:int(sh*0.06)] = False
        edge[int(sh*0.38):int(sh*0.63), :int(sw*0.073)] = False      # shop and index buttons
        edge[int(sh*0.91):, int(sw*0.36):int(sw*0.64)] = False       # tool bar
        edge[int(sh*0.41):int(sh*0.5), int(sw*0.86):] = False        # pass button
        edge[int(sh*0.49):int(sh*0.61), int(sw*0.94):] = False       # paw button
        n, labels = cv2.connectedComponents(cv2.dilate(edge.astype(np.uint8), np.ones((31, 31), np.uint8)))
        labels[~edge] = 0
        for i, size in enumerate(np.bincount(labels.ravel(), minlength=n)[1:], 1):
            if size < 20: continue
            ys, xs = np.nonzero(labels == i)
            pts = np.stack([xs, ys], 1).astype(np.float32)
            for _ in range(3):                   # drop what is beside the line and fit again
                mid = np.median(pts, 0)
                way = np.linalg.svd(pts - mid, full_matrices=False)[2][0]
                side = np.array([-way[1], way[0]])
                off = np.abs((pts - mid) @ side)
                if (off < 6).sum() < 20: break
                pts = pts[off < 6]
            along = (pts - mid) @ way
            a, b = np.percentile(along, [1, 99])
            if b - a < 0.045 * sw: continue
            t = np.arange(a, b, 2)
            line = mid + way * t[:, None]
            for sign in (1, -1):
                deep, lawn = np.zeros(len(t), int), np.zeros(len(t), int)     # how much orange follows the glow, at each spot
                for d in range(1, 26):
                    x, y = (line + side * (sign * d)).astype(int).T
                    ok = (x >= 0) & (x < sw) & (y >= 0) & (y < sh)
                    deep[ok] += orange[y[ok], x[ok]]
                    if 5 < d < 16:
                        x, y = (line - side * (sign * d)).astype(int).T
                        ok = (x >= 0) & (x < sw) & (y >= 0) & (y < sh)
                        lawn[ok] += grass[y[ok], x[ok]]
                good = cv2.morphologyEx((deep >= 3).astype(np.uint8)[None], cv2.MORPH_CLOSE, np.ones((1, 25), np.uint8))[0]
                edges = np.flatnonzero(np.diff(np.r_[0, good, 0]))
                if not len(edges): continue
                first, last = max(edges.reshape(-1, 2), key=lambda e: e[1] - e[0])
                if (last - first) * 2 < 0.045 * sw or (deep[first:last] >= 3).mean() < 0.7: continue
                long = (last - first) * 2 / sw
                if lawn[first:last].mean() < 6: continue                  # signs have no grass right beside
                thick = np.median(deep[first:last])
                even = np.minimum(deep[first:last], 10)         # up close it can run off the screen
                if (np.abs(even - np.median(even)) <= 0.35 * np.median(even)).mean() < 0.5: continue
                on = along[(along >= t[first]) & (along <= t[last-1])]
                if len(np.unique((on // 3).astype(int))) * 3 < 0.62 * (t[last-1] - t[first]): continue      # one unbroken glow
                if best is None or long > best[0]:
                    push = side * (sign * thick * 0.6)
                    spots = [(line[k] + push * n) / (sw, sh) for k, n in ((first, 1), (last - 1, 1), ((first + last) // 2, 2))]
                    best = long, *((float(x), float(y)) for x, y in spots)
        if best: return best[1:]
    return None

def hatching(hsv):
    """The black bars across the top and bottom that stay up for the whole hatch."""
    h, w = hsv.shape[:2]
    bars = [hsv[int(h*0.03):int(h*0.075), int(w*0.30):int(w*0.70), 2]]
    bars += [hsv[int(h*0.94):int(h*0.98), int(w*a):int(w*b), 2] for a, b in ((0.08, 0.38), (0.62, 0.92))]
    return all((bar < 25).mean() > 0.95 for bar in bars)

def scope_active(hsv):
    # The middle of each side is black only in the scope, not on reveal screens.
    h, w = hsv.shape[:2]
    pts = [(10, w//4), (10, w*3//4), (h-10, 10), (h-10, w-10), (h//2, 10), (h//2, w-10)]
    return all(hsv[y, x][2] < 40 for y, x in pts)

def scope_range(hsv):
    """Height of the W/S range knob: about 0.34 = max range, 0.65 = nearest world."""
    h, w = hsv.shape[:2]
    y0 = int(h*0.29)
    bar = hsv[y0:int(h*0.70), int(w*0.02):int(w*0.075)]
    red = ((bar[..., 0] <= 8) | (bar[..., 0] >= 172)) & (bar[..., 1] > 150) & (bar[..., 2] > 130)
    cols = np.arange(red.shape[1])
    span = np.where(red, cols, -1).max(axis=1) - np.where(red, cols, red.shape[1]).min(axis=1)
    rows = np.flatnonzero(span > w*0.017)        # the knob is wider than the bar
    return None if len(rows) < 4 else (y0 + rows.mean()) / h

def max_range_height(hsv):
    """How far down the view the red MAX RANGE sign sits (0 to 1), or None."""
    spot = find_sign(hsv)
    return spot[1] if spot else None

def find_sign(hsv):
    """Middle of the red MAX RANGE sign as parts of the view (x, y), or None."""
    hsv = cv2.resize(hsv, (1920, hsv.shape[0] * 1920 // hsv.shape[1]), interpolation=cv2.INTER_NEAREST)
    h, w = hsv.shape[:2]
    x0 = int(w*0.27)
    roi = hsv[:, x0:int(w*0.73)]
    red = ((roi[..., 0] <= 8) | (roi[..., 0] >= 174)) & (roi[..., 1] > 150) & (roi[..., 2] > 190)
    dark = cv2.dilate((roi[..., 2] < 100).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    m = cv2.morphologyEx((red & dark).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 25), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(m)
    for x, y, bw, bh, area in stats[1:]:
        if w*0.09 < bw < w*0.2 and 4 < bw/bh < 16 and area > 0.35 * bw * bh:
            return (x0 + x + bw/2) / w, (y + bh/2) / h
    return None

WORLD_SHAPES = {     # game font, 20 rows high, in unlock order
    "Farm": (52, "f+AAAAAAD/8AAAAAAP/wAAAAAA//AAAAAADwAAAAAAAPAA/z/O88/4H/P+//7/w/8/z////H3z4P///4ePPA88/wB488Dzz/AHjzwPPP8AP/PA88/wA/88Dzz/AB/zwPPPYAB3GA4YYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="),
    "Forest": (67, "f+AAAAAAAAAf/gAAAAAAAcP/wAAAAAAAPH/4AAAAAAAHjwADAAAGAMDx4AH8f8fw/n//4H/P+f8/7//+H/n/f/e5///Hz74PHvgPH/jw94H/z+HjwB4e8D/x/jx4A+PeB/wPx48AP/PA+IZ4/eAH/ngP+f8fvAB/jwH/P+HzAAPgwA/B8B4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"),
    "Savanna": (88, "HwAAAAAAAAAAAAA/wAAAAAAAAAAAAH/AAAAAAAAAAAAA/8AAAAAAAAAAAADwgAAQEAAAAAAAAPAB/3g4f87w/4H/fgP/eDz/z/z/w/9/x/98ef/P/P/n/z/n/zx5/8++++ffB+8PPvHjzx7x548B7w8f8cPOHvDnD/Hnnw/h584e8Oef/+f/D8H/zh7w5///5/8HwP/OHvDj/3/D/weAf84e8OH/HwDmAwA5jgxg4OYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="),
    "Jungle": (67, "AcAAAAAAOAAAOAAAAAAPAAAHAAAAAAHgAADgAAAAADwAABwAAAAAB4BgA54c7wP+8H8Ac8ef8P/eH/AOePP/H/vD/wHPHn3n33j54Dnjzx7x7x/8Bzx5w9494/+x5484e8+8f8/8/+cPf/Pvjf+P/OHn/nz/n+D/nDx/z4/x8A5zgwB48P4AAAAAAQ8AAAAAAAAAf8AAAAAAAAAP+AAAAAAAAAD+AAAA"),
    "Desert": (67, "fwAAAAAAAAAf+AAAAAAAAeP/gAAAAAAAPH/4AAAAAAAHjx+BwDAHAADx4PD+H8P4/3/8Hj/n+P+f7/+Bz/z3P/P9//A5454Hj3gPHg9/8/j/7wHjwe/+P5/54Dx4ff8D+/48B4//HjHPfEeA/f/D/z/v/PAfv/A/5/j/ngHz+AP4fgfjgB4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"),
    "Snow": (54, "HwAAAAAAAP8AAAAAAAf8AAAAAAA/8AAAAAAA8IAAAwAAA8Af8D8OOPfgf+P/PPPf8f+P/PfeP+fffPvf+B+ePeHn/+AeePeHn/88eePePj/8/+ePP/D74/+ePP/D54f8cPH+B54HwcGB4AwwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"),
    "Swamp": (71, "HwAAAAAAAAAAf4AAAAAAAAAB/wAAAAAAAAAH/gAAAAAAAAAPCAAAAAAAAAAeAeOOH+f58f4fg888/8//8/8/4995/5//5/4/5/733z//z74Pz//PHnnnnjwHj/+ePPPHPH+PH/48eeeOef/+H3x/888c/9/8PPh/5545/5/weOB/zzxz/g+AYYB7jDjnsAAAAAAAAAAPAAAAAAAAAAAeAAAAAAAAAAA8AAAAAAAAAAB4AA=="),
    "Ocean": (63, "B8AAAAAAAAA/4AAAAAAAAP/gAAAAAAAD/+AAAAAAAAfHwAAMAAAAHwPD8P4P+f88B4/z/j/z/3gPP+/+f+f+8B77nj33z7/gPeA/+8eeP8B7wH/3jzx7wffM/48eePf/x/3xH/zx5/8P+f8f+ePH/A/x/h/zx4PwB4H4HOcGAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="),
    "Deep Sea": (92, "fwAAAAAAAB8AAAAP/AAAAAAAA/wAAAD/4AAAAAAAf+AAAA//AAAAAAAH/AAAAPH4HAHAAADwgHAADweH8H8f4AeAH8H/8Hj/j/n/AH8D/j//A9/5/5/4B/x/5//wPeOePffAP+ePff8Hv/n/3jwAfn/3j/B7/7/548AB9/5w/w+f4f8efAcOf8ef//HjHhH/gP/nxH///h/5/5/4B/5/4///wP+P+f8AP8P+H/fwB/A/HsAB8A/A5gAAAAAB4AAAAAAAAAAAAAAeAAAAAAAAAAAAAAHgAAAAAAAAAAAAAB4AAAAAAAA="),
    "Dino": (44, "fwHAAAAP/B4AAAD/4cAAAA//AAAAAPH4AAAGDwec/4H88Hnv/D/vA97/5/7wPe++ef8HnvHvD/B57x7w/w+e8e+P//HvHn///h7x5/7/we8eP8fwHGDg+AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="),
    "Circus": (62, "A8HAAAAAAAA/zwAAAAAAA/+cAAAAAAAf/gAAAAAAAHwwAAAAAADD4Ac/w/PDj+8APP8/7w5/vADz/P+8Oe7wA88n3PDng8APPB4Dw5/PgDzweA8OP58M88HyPnh/f/vPA/5/5zz/7zwP+f+f8f+84B/j/n+B+HOAHgc4/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="),
    "Spooky": (73, "HwAAAAAAPAAAH+AAAAAAHgAAH/AAAAAADwAAH/gAAAAAB4AADxgAAHADA8AAJ4A/wP4H4eY4Pfgf8P+P+PeeHv+P/P/n/n/Pnj/nnnn3zz/jzwPzhzx7w9/B/wB5w5w94e/gf548888e8ff4H8/+f+f/P/P+D8f/P+H/H/nvg+H/H+D/B/jzweA+DkAfAPAwwPAABwAAAAAAAPAAA4AAAAAAAHgAAcAAAAAAAHgAAOAAAAAAADwA"),
    "Volcano": (84, "YAYAA4AAAAAAAA8A8AA8AAAAAAAA8A8AA8AAAAAAAAeB4AA8AAAAAAAAeB4DA8AAAAAABgPDwfw8H4P8/4H8PDw/48P8f8/8P+Hnh/88f8/8/+f+Hnh888fZ98++efD/B4c88B488e8PD/B4c88B488e8PB+B488+J888e+PB+B/8+f8/88ef/A8A/4/f8/88ef+A8Af4/P8f88eP8AYAPgeDwHcYOD4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"),
    "Sakura": (70, "HwAAeAAAAAAA/wAB4AAAAAAH/AAHgAAAAAA/8AAeAAAAAADwgAB4AAAAAAPAB/njHD3/H/fgP/eccPf8/9/x/9/5w9/n/z/n/3/HD3wffB+8ff4cPeB48B7w9/Bw94HD/Hvn3+Hn3gef/+f/f+f/eB///5/975/94D/3/D/3nj/3gH/HwDuOMDmMAOYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="),
    "Robot City": (106, "fwAAOAAAAAAB4OAAAD/wAA8AAAPAAf548AAP/gADwAAA8AH/zjwAA/+AAPAAADwA//APAADx8HA8ADgPAD4YA8ABPDx/D/A/j/gfADv+4P8PP+P+H/P+B4Ae/7w/x9/8/8/+/4HgB7/vnv/nzz/7548AeAHjwee/+ePPHvHjwB4AePB/z/54c8e8OPAHwB48D/P/njzz7x48APhnjwH88ff/P/P/j8A//ePwfjw8/4/8f8PwB/94/g+PDx/j/g/gfAD/zh+DwYGD4O4B8A8AD8ODwPAAAAAAAAAAAAAAAAB4AAAAAAAAAAAAAAAAHgAAAAAAAAAAAAAAAA8AAAAAAAAAAAAAAAADwA=="),
    "Kingdom": (85, "YGeAAAAAHAAAAAeHvAAAAADwAAAAPHzgAAAAB4AAAAHnwAAAAAA8AAAAD3wAAAAAAeBgAAB/wc/4P+H/H8O88/wef+P/H/n/H//fwPP/H/n/3/z///4Hn333z/755///+Dzx7x7x94c88//h5w9494e8Oeef7484e8++fePPPP8+ecPf/P/v/nnn+PvOHn/n/z/jzz/D3nDx/x/4/x557AxzgwB4O4Pg4YYAAAAAY8AAAAAAAAAAAAf8AAAAAAAAAAAAP+AAAAAAAAAAAAD+AAAAAAAA"),
    "Myth": (52, "YAMAAABwDwB4AAcHAPgPgABwcA/B+AAHBwD8P4gA+HAP4/vB3+f8/3+8Pf9/7//749/n/vf3nnj4ff8+ePeHB4/zx4/wcHD/GHh/BwcP8AeH4Hxw/wB4PgfnD/AHg+B+cPYAMDwBxwYAAAPAAAAAAAB4AAAAAAAHgAAAAAAAcAAAAA=="),
    "Alien Planet": (125, "AYBw4AAAAA/g8AAAAAAAAB4DjwAAAAD/x4AAAAAAHADwHDgAAAAH/zwAAAAAAPAPwOAAAAAAP/ngAAAAAAeAfgcABwAAAePvAAAAAGA8B/g4cP4/4A8PeD/n/A/n/D/Bx4/5/4B4e8P/P/H/v+PfDjz/z/wDx94f+f+P/f8eeHHnj33wH/zx98+++ePB/8OPf/vHgP/njx549/8eD/8ce/+ePAf+PHjzx7/48P/448/w8eA/gePHnj3/B4f/5954x48B4A/f/PHnjD94Dz7z/zx4DwB+f+ePP/H7wD33j/njwHgB8f88eP+HzAHHnB+ODgOAB4c5wYP4HgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="),
    "Subzero": (83, "HwAAeAAAAAAAAAf4AA8AAAAAAAAB/wAB4AAAAAAAAH/gADwAAAAAAAAPGAAHgAAAOAAAweAOHv+H/h/H+H8fgcPf+P/H/P+f8/44e/+f+f+f5/4/5w9/8D48e+Dz4Pzh7x4Ph/94PDwHnD3hw+D/zweH+PPPvnj4H/HgeP/+f/f/P/PiPA///8f+/8//f+eB/5/w/9/x/+f88B/g+AcxnB/4PwwA+AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="),
}

def _world_shape(name):
    w, data = WORLD_SHAPES[name]
    bits = np.unpackbits(np.frombuffer(base64.b64decode(data), np.uint8))[:20 * w]
    return bits.reshape(20, w).astype(np.float32)

def read_world(hsv):
    """Name on the banner that shows when the scope enters a world, or None."""
    h, w = hsv.shape[:2]
    if w != 1920:
        hsv = cv2.resize(hsv, (1920, h * 1920 // w), interpolation=cv2.INTER_NEAREST)
        h, w = hsv.shape[:2]
    strip = hsv[int(h*0.18):int(h*0.24), int(w*0.40):int(w*0.60)]
    dark = cv2.dilate((strip[..., 2] < 60).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    text = ((strip[..., 1] < 95) & (strip[..., 2] > 150) & dark).astype(np.float32)
    if not 0.02 < text.mean() < 0.35: return None
    best, best_score = None, 0.7
    for px in (28, 29.5, 31, 32.5):                    # letter height in a 1009 high view
        k = 20 / (px * h / 1009)
        small = cv2.resize(text, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        small = cv2.copyMakeBorder(small, 8, 8, 0, 0, cv2.BORDER_CONSTANT)
        for name in WORLD_SHAPES:
            shape = _world_shape(name)
            x = (small.shape[1] - shape.shape[1]) // 2 - 12
            if x < 0: continue
            middle = small[:, x:x + shape.shape[1] + 24]
            ink = cv2.matchTemplate(middle, np.ones_like(shape), cv2.TM_CCORR)
            score = cv2.matchTemplate(middle, shape, cv2.TM_CCOEFF_NORMED)
            score = float(score[ink > 0.6 * shape.sum()].max(initial=0))   # blank areas score 1
            if score > best_score: best, best_score = name, score
    return best

def floor_rows(hsv, top, bottom):
    """Main colour of each 1% high row of floor, as rows of (hue, saturation, value).

    Takes the commonest hue in the row, so animals and trees in the way do not matter."""
    h, w = hsv.shape[:2]
    rows = []
    for y in np.arange(top, min(bottom, 0.80), 0.01):
        band = hsv[int(h*y):int(h*(y+0.01)), int(w*0.33):int(w*0.67):3].reshape(-1, 3).astype(int)
        band = band[(band[:, 1] > 40) & (band[:, 2] > 60)]
        if len(band) < 30:
            rows.append(rows[-1] if rows else np.zeros(3)); continue
        count = np.bincount(band[:, 0], minlength=180)
        near = sum(np.roll(count, k) for k in range(-4, 5))
        main = band[np.abs((band[:, 0] - int(near.argmax()) + 90) % 180 - 90) <= 5]
        rows.append(np.median(main, axis=0))
    return np.array(rows, dtype=float).reshape(-1, 3)

def colour_steps(rows):
    """How sharply the colour changes between rows two apart: hue counts most."""
    a, b = rows[:-2], rows[2:]
    hue = np.abs((a[:, 0] - b[:, 0] + 90) % 180 - 90)
    return hue * 4 + np.abs(a[:, 1] - b[:, 1]) + 0.5 * np.abs(a[:, 2] - b[:, 2])

def find_floor(hsv, sign):
    """The farthest floor that can be hit: (hue, saturation, top, bottom), or None.

    Top is where the range wall meets the floor and bottom is where the next, nearer
    world begins. Both are measured down from the MAX RANGE sign."""
    if sign is None:                             # no wall: the floor just below the crosshair
        start, top = 0.54, -1.0
    else:
        start = sign + 0.10                      # usual place, when an animal hides the edge
        steps = colour_steps(floor_rows(hsv, sign + 0.05, sign + 0.15))
        if len(steps) >= 4 and steps.max() >= 40:
            edge = int(np.flatnonzero(steps > 0.5 * steps.max())[0])
            while edge + 1 < len(steps) and steps[edge + 1] > steps[edge]: edge += 1
            start = sign + 0.05 + 0.01 * (edge + 2)
        top = start - 0.01 - sign
    rows = floor_rows(hsv, start, 0.80)
    first = 0
    for k in range(1, len(rows) - 4):
        if k <= first: continue
        before, after = np.median(rows[max(first, k-3):k], axis=0), rows[k+1:k+5]
        new = np.median(after, axis=0)
        hue = np.abs((after[:, 0] - before[0] + 90) % 180 - 90)
        # A new floor is a change that lasts. Floors fade paler up close, so only a rise counts.
        if (hue > 9).all() or (after[:, 1] - before[1] > 30).all() and np.ptp(after[:, 1]) < 40:
            if k - first >= 3:
                floor = np.median(rows[first:first+3], axis=0)
                return float(floor[0]), float(floor[1]), top, start + 0.01 * k - (sign or 0.0)
            first = k + 1                        # only the border line between two worlds
    if len(rows) - first < 3: return None
    floor = np.median(rows[first:first+3], axis=0)
    return float(floor[0]), float(floor[1]), top, 0.75 - (sign or 0.0)   # end not seen: trust only what was seen

FLOOR_LOOKS = {              # hue and saturation limits, from near and pale to far and strong
    "Farm":       (49, 63, 140, 255),
    "Forest":     (39, 49, 165, 255),
    "Savanna":    (25, 36, 180, 255),
    "Jungle":     (72, 83, 155, 255),
    "Desert":     (27, 38, 75, 212),
    "Snow":       (84, 104, 15, 180),
    "Swamp":      (35, 48, 185, 255),
    "Ocean":      (83, 95, 170, 255),
    "Deep Sea":   (108, 127, 170, 255),
    "Dino":       (40, 55, 175, 255),
    "Circus":     (25, 37, 160, 255),
    "Spooky":     (131, 149, 150, 255),
    "Volcano":    (176, 11, 95, 235),
    "Sakura":     (42, 57, 130, 240),
    "Robot City": (88, 103, 130, 250),
    "Kingdom":    (80, 95, 174, 255),
    "Myth":       (80, 95, 40, 173),
    "Alien Planet": (138, 150, 110, 255),     # strongest close to the range wall, animals there were hit too
    "Subzero":    (96, 107, 30, 130),         # behind the red range wall the ice looks purple, hue 118 to 128
}
exact_looks = ("Alien Planet", "Subzero")               # the look alone tells what can be hit, from any angle

def floor_look(world):
    return aim.data["floors"].get(world) or FLOOR_LOOKS.get(world)

def is_exact(world):
    return world in exact_looks or world in aim.data["floors"]

def matches_look(hue, sat, look):
    low, high, pale, strong = look            # low can be above high: reds go around the hue circle
    pale, strong = max(0, int(pale)), min(255, int(strong))      # numpy 2.1 crashes on limits a byte cannot hold
    return ((np.int16(hue) - low) % 180 <= (high - low) % 180) & (sat >= pale) & (sat <= strong)

def right_look(floor, world):
    look = floor_look(world)
    return look is None or bool(matches_look(floor[0], floor[1], look))

def teach_floor(hsv, worlds, good=True):
    """Learn the floor under the crosshair as the one to hunt on, or as one to never shoot on.

    Returns what to tell the player."""
    world = worlds[0] if len(worlds) == 1 else hunt["world"]
    if not scope_active(hsv): return "teach: look through the scope first"
    if world is None: return "teach: pick one world first"
    h, w = hsv.shape[:2]
    r = int(h * 0.03)
    patch = hsv[h//2-r:h//2+r, w//2-r:w//2+r].reshape(-1, 3).astype(int)
    patch = patch[patch[:, 2] > 60]           # without the black crosshair
    if len(patch) < r * r: return "teach: too dark, aim at bare floor"
    pale, strong = np.percentile(patch[:, 1], (4, 96))
    middle = int(np.median(patch[:, 1]))
    if strong - pale > 80: return "teach: aim at bare floor, no animal or edge"
    if middle < 35: low, high = 0, 179        # white floor, its hue means nothing
    else:
        centre = np.argmax(np.bincount(patch[:, 0], minlength=180))
        a, b = np.percentile((patch[:, 0] - centre + 90) % 180 - 90, (4, 96))
        if b - a > 16: return "teach: aim at bare floor, no animal or edge"
        low, high = int(centre + a - 3) % 180, int(centre + b + 3) % 180
    look = [low, high, max(0, int(pale) - 12), min(255, int(strong) + 12)]
    wrong = aim.data["wrong"].setdefault(world, [])
    if good:
        aim.data["floors"][world] = look
        if world in aim.data["auto"]: aim.data["auto"].remove(world)      # told by the player: keep it
        # the newest answer counts: forget an older "wrong" for this same floor
        wrong[:] = [w for w in wrong if matches_look(patch[:, 0], patch[:, 1], w).mean() < 0.5]
    else: wrong[:] = (wrong + [look])[-6:]
    aim.save()
    hunt.update(new_hunt(), want=world, world=world)
    return f"learned the {world} floor" if good else f"will not shoot on this floor in {world}"

RARITY_SHAPES = {    # game font, capital letters 28 rows high
    "Common": (30, 185, "AB/gAAf8AA8AAA+B4AAB8AA/4AB4AA8Af/4AD/+AD+AAD+H8AAH8AH/8AH8AH8B//8Af//AH8AAP8P4AAf4A//+AP4AP4P//8B///AP8AAf4f4AA/wD//+Af4Afw///4H///Af8AB/w/4AD/gP//+A/4A/j///wf///A/8AH/h/4AP/A///+B/4B/P///h////B/4Af/D/wA/+D///+D/wD+f+B+D/wf+D/4A/+H/wB/8H/g/8H/wH9/wA4P+AP+H/4D/8P/wH/4f8Af8P/wP7/AAAf4AP8P/4P/4f/wf/w/wAf4f/gf/8AAA/gAP8f/w//w//h//h/AAf4//g//4AAD/AAf4//x//h//j//H+AA/x//h//gAAH8AAfx//3//D//v/+P4AA/j//j//AAAP4AA/j///7+H///38fwAB/H//H/+AAAfwAB/H9//38P7//v4/gAD+P7/P/8AAA/gAD+P5//P4fz/+fx/AAH8fz/f/4AAB/AAH8fz/8fw/n/4/j+AAP4/n///4AAD/AAP4/j/4/h/H/x/H+AAfx/H///wAAH+AA/x/D/h/D+H/D+P8AB/j+H/+/wAAH8AB/D+D+D+H8H8H8P4AD+H8H/9/gAQP8AH+H8H4H8P4PwP4f4AP8P4P/7/wDwf8Af8P4DgP4fwHAfw/4A/4fwP/z/4fwf+D/wfwAAfw/gAA/g/8H/g/gP/j///w////A/gAA/h/AAB/B///+B/AP/H///g///+B/AAB/D+AAD+B///8D+Af+H///A///4D+AAD+H8AAH8B///wH8Af8D//8A///gH8AAH8P4AAP4B///AP4Af4D//wA//+AP4AAP4fwAAfwB//8AfwAfwB/+AAf/wAfgAAPw/AAAfgA//gA/AA/gAfwAAH+AAEAAAEAIAAAIAAP8AAYAAcA=="),
    "Uncommon": (30, 242, "fAAPg+AAeAAP+AAB/gAHwAADwPgAAHgAD/AAPgAHv4AH8fwAPwAP/4AD//AD+AAB+H8AAD8AH/+AH8AD/+AB/H+AD+AP//gB//4A/wAA/x/gAB/gD//wB/gA//gAfx/wA/gH//8B///gP+AAf8f8AA/4D///Af8AP/4AH8f8AP4H///g///8D/gAP/H/AAf+B///4H/AD/+AB/H/gD+B///4P///A/8AD/x/4AH/gf//+B/4A//gAfx/8A/g///8H///4P/gB/8f/AD/4P///wf/AP/4AH8f/gP4f/B/D/wP/D/8A//H/4B/+H/gf+H/4D/+AB/H/4D+H/AHg/4B/w//Af/x/+A//h/wD/h/+A//gAfx//A/j/gAAf8AP+P/4H/8f/wP/4/4Af8f/wP/4AH8f/4P4/wAAH+AB/j//D//H/+H/+P8AD/H/+D/+AB/H/+D+P4AAB/AAP4//5//x//z//j+AAfx//g//gAfx//w/j+AAAfwAD+P/+//8f/9//4/gAH8f/8P/4AH8f/+P5/gAAH8AA/z+//9/H9//7+P4AB/n//j/+AB/H9/z+f4AAD/AAP8/n/+fx/P/8/n+AAf5/f8//gAfx/P8/n+AAA/wAD/P5//H8fz/+P5/gAH+fz/P/4AH8fx//4/gAAH8AA/j+P/x/H8f/j+P4AB/H8f//+AB/H8P/+P4AAB/AAP4/h/4fx/D/w/j+AAfx/D///wA/x/D//j+AAAfwAD+P4f8H8fw/4P4/gAH8fw///8AP8fwf/4/wAAH+AB/j+D/B/H8H+D+P8AD/H8H/9/gH+H8D/+H+AAB/wA/4/gfgfx/A/A/j/gB/x/A//f4B/h/Af/h/wB4P+Af8P4DwH8fwHgP4f8A/4fwH/z/h/4fwH/4f/j/D/4f/D+AAB/H8AAD+H/w/+H8B/8///8H8A/+D///wf///g/gAAfx/AAA/g////B/AP/H//+B/AH/gf//+D///wP4AAH8fwAAP4H///gfwB/x///gfwA/4D///gf//4D+AAB/H8AAD+A///wH8AP8P//wH8AP+Af//wD//8A/gAAfx/AAA/gH//4B/AD/B//4B/AB/gD//4Af/+AP4AAH8fwAAP4A//8AfwAfwH/4APwAPwAP/4AB//AB+AAB+D8AAD8AD/+AD8AD8Af4AAwAAwAAfwAAH+AAEAAACAIAAAEAAP8AAMAAMA="),
    "Rare": (30, 104, "f/4AAAcAAH/8AD///P//gAAPwAD//4B///7//+AAH8AA///Af//////wAB/gAP//8H//////+AA/4AD///B///////wAP/AA///4f//////8AH/wAP///H///v4H/AB/+AD+B/x/AAD+Af4A//gA/gP8fwAA/gH+AP/8AP4B/H8AAP4A/gD//AD+Afx/AAD+AP4B//4A/gH8f//A/gH+Af/+AP4B/H//4P4D/gP8/wD+A/x//+D///wD/P8A///8f//g///8B/j/AP//+H//4P//+Af4f4D///h//+D///gP//+A///wf//g///wD///wP//8H8AAP//8B///8D///B/AAD///gf///g///wfwAA/wf4P///4P4H+H8AAP4D/D////D+B/h///z+A/x/gA/w/gP8f//+/gH+f4AH+P4D/H////4B/v8AB/j+Afx////+AP7/AAP8/gH+f////gD+/gAD+P4A/H///34A/H4AAfD8APx///4QADAcAADgMABwH//4"),
    "Epic": (30, 86, "f//8H/8AD4AA/wP///j//4B/AB//j///4///AfwA//+///+P//4H8A///////j///B/Af//////4///4fwP//////8P//+H8H////4AAD+B/x/B/4H7+AAA/gP8fw/4Ac/gAAP4B/H8P8AAP4AAD+Afx/H+AAD//4A/gH8fx/gAA///AP4B/H8fwAAP//4D+A/x/H8AAD//+A///8fx/AAA///gP//+H8fwAAP//wD///h/H8AAD//8A///wfx/gAA/wAAP//4H8f4AAP4AAD//8B/D/AAD+AAA//8Afw/wAI/gAAP4AAH8P/APP//+D+AAB/B/8P7///4/gAAfwP//////+P4AAH8D///////j+AAB/Af//////4/gAAfwB//+///+P4AAH8AP//H///j8AAA/AA//Af//gMAAADAAB/AA="),
    "Legendary": (30, 241, "AAAAAAAAAA/gAAAAAAAAAAAAAAAAAAAAAAAAMAAcPwAAf//+AD/+Af//+H4AH4P/+AAAB4AA//8AfAAfP4AAP///AH//gP///H8AD+P//wAAB+AAf//gfwAP38AAH///wH//8H///z/AB/H//+AAB/AAP//4P4AP/+AAD///4H//+D///5/wA/j///gAA/wAH//+H+AP//AAB///4H///h///4/8Afx///4AA/4AD///j/gH+/gAA///8H///g///8f+AP4///+AAf+AB///w/wH/fwAAf//8H/4/wf//8P/gH8f///gAf/AA///8f8D/P4AAP4AAD/gHwP4AAH/4D+P4D/wAP/wAfwH+H/D/H8AAH8AAD/gAAH8AAD/+B/H8Af8AP/4AP4B/B/j/j+AAD+AAB/gAAD+AAB//A/j+AH+AH/+AH8A/g/5/h/AAB/AAA/gAAB/AAA//wfx/AD/AH//AD+AfwP9/g/gAA//+AfwH/g//+Af/8P4/gA/gD//wB/AP4D//wfwAAf//gP4H/4f//gP//H8fwAf4D/f4A/gP8B//wP4AAP//wP8D/8P//wH9/j+P4AP8B/n+AfwP+Af/wH8AAH//4H+B//H//4D+f5/H8AH+B/j/AP///AH/4D+AAD//8B/A//j//8B/P+/j+AD/A/w/wH///AD/4B/AAB//+A/gf/x//+A/j//x/AB/g/4f4D///AA/4A/gAA//+AfwAf4//+Afw//4/gA/gf//+B///gAP8AfwAAfwAAP8AP8fwAAP4P/8fwA/wf///A///wAH8AP4AAP4AAH/AH+P4AAH8D/+P4A/4P///wf//4AD+AH8AAH8AAB/wD/H8AAD+B//H8A/4P///4P//+AB/AD+AAD+AAA/8B/j+AAB/Af/j+B/8H///+H8D/AA/gB/AAB///4P///x///4/gH/x///8H////D+A/gAfwA///w///8D///4///8fwB/4///8D/AA/x/Af4AP4Af//8f///B///4f///P4A/8f//+B/AAf4/gP8AH8AP//+P///gf//8P///n8AP+P//8B/gAH8fwD/AD+AH///H///wD//8H///z+AD/H//8A/wAD+P4B/gB/AD///j///wA//4D///x/AA/j//8APwAA/H4AfgA/gA///g///4AH/wA///4fAAfg//wADwAAfB8APgAPgAA=="),
    "Mythic": (30, 154, "fAAAPA8AA8P///+HgAHgeAAP+D+AAB+H4AH4////8/AA/D8AD/+P8AAP8/wAfz////z+AH8P4A//+/4AB/z/AD/P////P4Afw/gH////gAP/P+AP8////8/gB/D+B/////AA/8f4B/j////j+AH8P4H////+AH/w/wP+AA/gAP4Afw/g/////8A//D/g/wAD+AA/gB/D+H/wf//wH/8H+H+AAP4AD+AH8P4f8Ae//gf/wP8/4AA/gAP4Afw/j/gAD//D//A/7/AAD+AA/gB/D+P8AAP/+f/8B//4AAP4AD+AH8P4/gAA//7//wD//gAA/gAP///w/j+AAD+//9/AP/8AAD+AA////D+f4AAP5//n8Af/gAAP4AD///8P5/gAA/n/8fwA/+AAA/gAP///w/n+AAD+P/x/AD/wAAD+AA////D+P4AAP4f+H8AH+AAAP4AD///8P4/gAA/h/wfwAP4AAA/gAP4Afw/j+AAD+D/B/AA/gAAD+AA/gB/D+P8AAP4H4H8AD+AAAP4AD+AH8P4f4AA/gPAfwAP4AAA/gAP4Afw/h/wB7+AAB/AA/gAAD+AA/gB/D+H/4//4AAH8AD+AAAP4AD+AH8P4P////gAAfwAP4AAA/gAP4Afw/gf///+AAB/AA/gAAD+AA/gB/D+A////4AAH8AD+AAAP4AD+AH8P4B////gAAfwAP4AAA/gAP4Afw/gD//5+AAB+AA/AAAB+AA/AA/D8AD/+BAAAAgAA4AAABgAAwAAgDAAB/AA="),
    "Secret": (30, 154, "AfwAAAAAAAPAAAAAAAAAAAAAAAH/4B///wAH/wH//gD///z////x//wP///gD//wf//gP///P////P//g///+Af//h///A///+////8///D///4D///H//+D///7////3//8P///gf//8f//8P///P////f//g///+D///x///w///8H///h/B8D///wf//+H///j///gAH8AP8DgP4AAD/wD4fwH+P4AAAAfwA/wAA/gAAP+ACB/AP4/gAAAB/AB/AAD+AAA/wAAH8A/j+AAAAH8AH/AAP4AAH+AAAfwD+P4AAAAfwAf/4A///Af4AAB/AP4//+AAB/AA//4D//8B/AAAH8B/j//8AAH8AD//4P//4H8AAAfwP+P//wAAfwAH//w///gfwAAB///4///AAB/AAH//D//+B/AAAH///D//8AAH8AAH/+P//wH8AAAf//4P//wAAfwAAB/4//+Af4AAB///g//+AAB/AAAB/j+AAA/gAAH//+D+AAAAH8ADgD+P4AAD/AAAf//4P4AAAAfwAfgP4/gAAP+AHB///w/gAAAB/AD/A/j+AAAf+B+H8D/D+AAAAH8AP+P+P///B///4fwH8P///AAfwA///4///+D///x/Af4///8AB/AB///D///4H///H8B/j///4AH8AH//8P///gP//8fwD/P///gAfwAP//g///+Af//h/AP8///+AB/AAP/4D///4Af/4H4Afj///wAH4AAP+AH///AAf+APgB8H///AAPgAA="),
    "Ancient": (30, 180, "AAcAAHgADwAB/gB4H///B4AA8P///+AA/AAP4AP4AP/8D8P///j+AD+P////AB/AAP4AP4Af//D+P///j+AD+P////AB/gAP8AP4B///j+P///j/AD+P////AD/gAP+AP4D///j+P///j/gD+P////AD/wAP/AP4H///j+P///j/wD+P///+AH/wAP/AP4P///j+P///D/wD+AA/gAAH/4AP/gP4P/A/D+P4AAD/4D+AA/gAAP/4AP/wP4f8AOD+P4AAD/8D+AA/gAAP/8AP/wP4f4AAD+P4AAD/8D+AA/gAAP/8AP/4P4/wAAD+P4AAD/+D+AA/gAAf/+AP/8P4/wAAD+P//gD//D+AA/gAAf/+AP/+P4/gAAD+P//wD//j+AA/gAA/z/AP/+P4/gAAD+P//4D//j+AA/gAA/z/AP7/P4/gAAD+P//4D+/z+AA/gAB/j/AP5/v4/gAAD+P//4D+f7+AA/gAB/h/gP5//4/gAAD+P//wD+f/+AA/gAD///gP4//4/wAAD+P//wD+P/+AA/gAD///wP4f/4/wAAD+P8AAD+H/+AA/gAH///wP4P/4f4AAD+P4AAD+D/+AA/gAH///4P4P/4f4AED+P4AAD+D/+AA/gAP///4P4H/4f+AeD+P4AAD+B/+AA/gAP///8P4D/4P/h/D+P//+D+A/+AA/gAf4AP8P4B/4H///j+P///j+Af+AA/gAf4AH+P4B/4H///j+P///j+Af+AA/gA/wAH+P4A/4D///j+P///j+AP+AA/gA/wAD/P4Af4A///D+P///j+AH+AA/gA/gAD+P4AP4Af/+D+P///j+AD+AA/gAfgAB8PwAP4AH/4D8H///j8AD+AAfgAHAAA4DAADgAA/gAwB//+AwAA4AAGAA"),
    "Divine": (30, 132, "f/wAB8DwAAOB8DwAB4H//+//+AD+HwAAfj+H8AH8P//////gD+P4AA/z+H8AH8P//////wD+P4AA/z+H+AH8P//////4D+P8AA/j+H/AH8P//////8D+P8AB/j+H/gH8P//////+D+H+AB/D+H/gH8P////gf/D+H+AD/D+H/wH8P4AA/gH/D+D/AD/D+H/4H8P4AA/gD/j+D/AH+D+H/4H8P4AA/gB/j+B/AH+D+H/8H8P4AA/gA/j+B/gP8D+H/+H8P//g/gA/z+A/gP8D+H//H8P//w/gA/z+A/wf4D+H//H8P//w/gA/z+Afwf4D+H9/n8P//w/gA/z+Af4fwD+H8/38P//w/gA/z+AP4/wD+H8//8P//w/gA/j+AP8/gD+H8f/8P//w/gA/j+AH9/gD+H8P/8P4AA/gB/j+AH//AD+H8H/8P4AA/gD/j+AD//AD+H8H/8P4AA/gP/D+AD/+AD+H8D/8P4AA///+D+AB/+AD+H8B/8P//+///+D+AB/8AD+H8A/8P//////8D+AA/8AD+H8A/8P//////4D+AA/4AD+H8Af8P//////wD+AAf4AD+H8AP8P//////AD+AAfwAD+H8AH8P///f/8AB+AAPgAB+H4AH8P///P/wAA8AAHAAA8DwAD4H//+"),
    "Ethereal": (30, 210, "f//8f///8PAAPA///wf/4AP//+AAHAAD4AA///+f///+fgAfh///4//+Af///AAPgAH8AA///+f///+fwA/h///4///gf///AAfwAH8AA///+f///+fwA/h///8///wf///AA/wAH8AA///+f///+fwA/h///8///4f///AA/4AH8AA///+f///8fwA/h///4///8f///AB/4AH8AA///8AB/AAfwA/h///4///8f//+AB/8AH8AA/gAAAB/AAfwA/h/AAA/gf8fwAAAD/8AH8AA/gAAAB/AAfwA/h/AAA/gH+fwAAAD/+AH8AA/gAAAB/AAfwA/h/AAA/gH+fwAAAH/+AH8AA/gAAAB/AAfwA/h/AAA/gD+fwAAAH//AH8AA//+AAB/AAfwA/h//8A/gD+f//AAH//AH8AA///AAB/AAf///h//+A/gH+f//gAP//gH8AA///gAB/AAf///h//+A/gP+f//wAP9/gH8AA///gAB/AAf///h//+A///8f//wAf4/wH8AA///gAB/AAf///h//+A///8f//wAf4/wH8AA///AAB/AAf///h//+A///4f//gA/w/wH8AA///AAB/AAf///h//+A///4f//gA///4H8AA/wAAAB/AAfwA/h/AAA///wf4AAB///4H8AA/gAAAB/AAfwA/h/AAA///wfwAAB///8H8AA/gAAAB/AAfwA/h/AAA///4fwAAD///8H8AA/gAAAB/AAfwA/h/AAA/wf4fwAAD///+H8AA///4AB/AAfwA/h///w/gP8f//8H///+H8AA///+AB/AAfwA/h///4/gP8f///H+AD/H+AA///+AB/AAfwA/h///4/gH+f///P8AD/H//////+AB/AAfwA/h///8/gH+f///P8AB/n//////+AB/AAfwA/h///8/gD+f///P4AB/n//////+AB/AAfwA/h///4/gD+f///P4AA/n///f//+AA/AAfgAfh///4fgD8P///HwAA/D///H//4AAMAAGAAEAf//gEAAwD//8DgAAcA//8A="),
    "Cosmic": (30, 152, "AAeAAAHwAAB/AAAAAAAAAAAPAAA/+AAP/gAB/+AfgAAfg/AAf/AB//4AP/+AB//wP4AAP8fwA//8A///AP//wA//+D/AAD/H8Af//gf//4H///AP//w/4AB/x/AP//8P//+D///4H//8P/AA/8fwH///H///g///+B//+D/wAf/H8D///z///wf/v/wfwfA/+AP/x/B///5/4B8H/Af+P8DgP/wD/8fw/8A+f8AED/gD/j/AAD/+B//H8P+ACH+AAA/wAf4fwAA//w//x/D/AAD/AAAf4AD/H/AAP/8f/8fx/gAA/wAAH+AA/x//gD//n//H8f4AAP4AAB/AAH8P/+A/////x/H8AAD+AAAfwAB/D//4P7//38fx/AAA/gAAH8AAfwf//D+f/5/H8fwAAP4AAB/AAH8B//w/j/8fx/H8AAD+AAAfwAB/AH/+P4/+H8fx/AAA/wAAH+AA/wAH/j+H/h/H8f4AAH8AAB/gAP8AAf4/g/wfx/D+AAB/gAAP8AH+DgD+P4H4H8fw/wAAf8AOD/gD/h+A/j+B8B/H8P+AHD/wPwf8B/w/wP4/gAAfx/B/4H4///8H///8P+P+P4AAH8fwf//+H///g///+D///j+AAB/H8D///w///4H///Af//w/gAAfx/Af//8H//+A///gH//8P4AAH8fwD///A///AH//wA//+D+AAB/H8Af//gD//AA//4AD/+A/gAAfh/AB//gAP/AAD/4AAP+AHwAAD4PgAH/g"),
    "Eternal": (30, 186, "f//8f///8P//8H/+AD4AB4AAOAADwAA///+f///+f//+P//gH8AD8AAfgAH4AA///+f///+f//+P//4H+AD+AA/gAH8AA///+f///+f///P//8H/AD+AA/wAH8AA///+f///+f///P//+H/AD+AB/wAH8AA///+f///8f//+P///H/gD+AB/4AH8AA///8AB/AAf//+P///H/wD+AD/4AH8AA/gAAAB/AAfwAAP4H/H/4D+AD/8AH8AA/gAAAB/AAfwAAP4B/n/4D+AH/8AH8AA/gAAAB/AAfwAAP4B/n/8D+AH/+AH8AA/gAAAB/AAfwAAP4A/n/+D+AH/+AH8AA//+AAB/AAf//AP4A/n/+D+AP//AH8AA///AAB/AAf//gP4B/n//D+AP//AH8AA///gAB/AAf//gP4D/n//j+Af5/gH8AA///gAB/AAf//gP///H9/z+Af5/gH8AA///gAB/AAf//gP///H8/z+A/x/gH8AA///AAB/AAf//gP//+H8f/+A/w/wH8AA///AAB/AAf//gP//+H8P/+B///wH8AA/wAAAB/AAfwAAP//8H8P/+B///4H8AA/gAAAB/AAfwAAP//8H8H/+D///4H8AA/gAAAB/AAfwAAP//+H8D/+D///8H8AA/gAAAB/AAfwAAP8H+H8B/+H///8H8AA///4AB/AAf//8P4D/H8B/+H///+H8AA///+AB/AAf//+P4D/H8A/+P8AH+H8AA///+AB/AAf//+P4B/n8Af+P8AD/H//+///+AB/AAf///P4B/n8AP+f4AD/H//////+AB/AAf///P4A/n8AP+f4AB/n//////+AB/AAf//+P4A/n8AH+fwAB/H///f//+AA/AAf//+H4A/D8AD8PwAA+H//+H//4AAMAAH//4BAAMAwAAwDgAAcB//4A="),
    "Ascended": (30, 216, "AAAAAAP4AAAPAAAAAAAAAAAAAAAAAAAAAAAAAAeAAA//AAD/4B///w/AAfh//4AH///h//wAAA/AAD//gAP/+D///4/gA/h//+AH///j//8AAB/AAH//wA///j///4/wA/h///AH///z///AAB/gAH//4B///z///4/wA/h///gH///z///gAD/gAP//4D///z///4/4A/h///wH///j///wAD/wAP//wH///j///4/8A/h///4H///j///4AH/wAP4PgP///j///w/+A/h///8H///D///8AH/4Af4HAP/AfD+AAA/+A/h/Af+H8AAD+A/8AP/4Af4AAP8AGD+AAA//A/h/AP+H8AAD+AP+AP/8AP4AAf4AAD+AAA//g/h/AH+H8AAD+AH+Af/8AP+AAf4AAD+AAA//w/h/AD/H8AAD+AH+Af/+AP/8AfwAAD//8A//w/h/AD/H//wD+AD/A/3+AH//AfwAAD//8A//4/h/AB/H//4D+AD/A/z/AH//w/wAAD//+A//8/h/AB/H//4D+AD/B/j/AD//4/wAAD//+A/v+/h/AB/H//4D+AD/B/h/gA//4/wAAD//+A/n+/h/AB/H//4D+AD/D/h/gAP/8fwAAD//8A/j//h/AB/H//4D+AD/D///wAA/8fwAAD//4A/h//h/AD/H//wD+AD/H///wAAP8f4AAD+AAA/h//h/AD/H8AAD+AH+H///4HAH8f4AAD+AAA/g//h/AH+H8AAD+AP+P///4PwH8P+AGD+AAA/gf/h/AP+H8AAD+Af8P///8f4H8P/AfD+AAA/gP/h/A/8H8AAD+B/8f///8f8f8H///j///w/gP/h///8H///j///4f4AH+f//8H///j///4/gH/h///4H///j///wfwAH+P//4D///z///4/gD/h///wH///z///w/wAD+P//4B///j///4/gB/h///gH///z///A/wAD+H//wAf//D///4/gB/h///AH///z//+AfgAB+B//AAP/+D///4/AA/h//8AH///j//8APAAB8Af8AAB/4B///wfAAfA//gAD///h//gA"),
    "Infinite": (30, 167, "fA8AAeB///g+B4AA8Dwf///4f//9/D+AD+H///j+H8AH8Px////5////+H8AH8P///H8P4AP4fz////z////8P8AP4f///P4f4Afw/n////n////4f8Afw///+fw/4A/h/P////P////w/8A/h///4/h/4B/D+P///8f////h/4B/D///x/D/wD+H8AB/AA///9/D/4D+H8AAD+H/wH8P4AD+AB/AAD+H/4H8P4AAH8P/wP4fwAH8AD+AAH8P/wP4fwAAP4f/gfw/gAP4AH8AAP4f/wfw/gAAfw//g/h/AAfwAP4AAfw//w/h//8A/h//h/D+AA/gAf//A/h//x/D//8B/D//j+H8AB/AA///B/D//j+H//4D+H//H8P4AD+AB///D+H9/n8P//wH8P7/P4fwAH8AD//+H8P5/v4f//gP4fz/fw/gAP4AH//8P4fz//w///Afw/n//h/AAfwAP//wfw/j//h//+A/h/H//D+AA/gAf//g/h/D//D+AAB/D+H/+H8AB/AA/wAB/D+D/+H8AAD+H8H/8P4AD+AB/AAD+H8H/8P4AAH8P4P/4fwAH8AD+AAH8P4H/4fwAAP4fwP/w/gAP4AH8AAP4fwH/w/gAAfw/gP/h/AAfwAP//+fw/gH/h/AAA/h/AP/D+AA/gAf////h/AP/D+AAB/D+Af+H8AB/AA/////D+AP+H8AAD+H8Af8P4AD+AB////+H8AP8P4AAH8P4Af4fwAH8AD////8P4AP4fwAAP4fwAfw/gAP4AH///34fgAfw/AAAPw/AA/h+AAfgAH///ngeAAfA8AAAPA8AA+B4AAeAAH//+A"),
}

label_size = {"now": None, "try": 0, "scores": []}     # letter height on this screen, learned from the first clear label
_word_cache = {}

def _rarity_word(name, size):
    """The word at a letter height: centred brightness pattern, its area, its strength."""
    if (name, size) not in _word_cache:
        rows, cols, data = RARITY_SHAPES[name]
        bits = np.unpackbits(np.frombuffer(base64.b64decode(data), np.uint8))[:rows * cols]
        word = cv2.resize(bits.reshape(rows, cols).astype(np.float32), None,
                          fx=size/28, fy=size/28, interpolation=cv2.INTER_AREA)
        word = cv2.copyMakeBorder(word, 2, 2, 2, 2, cv2.BORDER_CONSTANT)
        area = cv2.dilate((word > 0.35).astype(np.uint8),        # letters plus their black outline
                          cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))).astype(np.float32)
        word = (word - (word * area).sum() / area.sum()) * area
        _word_cache[name, size] = word, area, float(np.sqrt((word ** 2).sum()))
    return _word_cache[name, size]

def rarity_scores(hsv, sizes):
    """[(match up to 1, rarity, size)], best first, for the label over the crosshair."""
    h, w = hsv.shape[:2]
    view = hsv[int(h*0.30):int(h*0.515), int(w*0.42):int(w*0.58), 2]
    view = cv2.resize(view, None, fx=960/w, fy=960/w, interpolation=cv2.INTER_AREA).astype(np.float32)
    square, found = view * view, []
    for name in RARITY_SHAPES:
        for size in sizes:
            word, area, strength = _rarity_word(name, size)
            if word.shape[0] > view.shape[0] or word.shape[1] > view.shape[1]: continue
            match = cv2.matchTemplate(view, word, cv2.TM_CCORR)
            total = cv2.matchTemplate(view, area, cv2.TM_CCORR)
            spread = cv2.matchTemplate(square, area, cv2.TM_CCORR) - total * total / area.sum()
            # flat areas have no text; without the floor they divide by almost nothing
            score = match / (strength * np.sqrt(np.maximum(spread, area.sum() * 400)))
            found.append((float(score.max()), name, size))
    return sorted(found, reverse=True)

def find_rarity(hsv, enabled):
    """Reads the rarity word. Returns it only when it is clear and ticked."""
    size = label_size["now"]
    if size is not None: sizes = (size - 0.25, size, size + 0.25)
    else:
        # Trying every size at once is too slow to aim with: the usual one, then another few.
        label_size["try"] += 1
        turn = label_size["try"]
        first = 9.75 if turn % 2 else 9 + turn // 2 % 7 * 0.75
        sizes = (first, first + 0.25, first + 0.5)
    found = rarity_scores(hsv, sizes)
    label_size["scores"] = found
    score, name, size = found[0]
    if name == "Common" and next(f[0] for f in found if f[1] == "Uncommon") > 0.6:
        name = "Uncommon"                        # COMMON also fits inside UNCOMMON
    second = max(f[0] for f in found if f[1] != name and not (name == "Uncommon" and f[1] == "Common"))
    if score - second < (0.10 if score >= 0.65 else 0.15) or score < 0.60: return None
    if label_size["now"] is None:
        if name == "Common": return None          # may be part of UNCOMMON at another size
        if score > 0.70 and score - second > 0.15: label_size["now"] = size
    return name if name in enabled else None

def picked_chance(rarities):
    """How sure the last label is one of the ticked rarities, in percent."""
    best = {}
    for score, name, _ in label_size["scores"]: best[name] = max(best.get(name, -1.0), score)
    weight = {name: float(np.exp(20 * score)) for name, score in best.items()}
    return round(100 * sum(weight.get(r, 0.0) for r in rarities) / max(1e-9, sum(weight.values())))

# ---------- config ----------
DEFAULT_CFG = {
    "hover_key":    "",
    "farm_key":     "",
    "teach_key":    "",
    "wrong_key":    "",
    "sub_shoot":    True,
    "sub_continue": True,
    "sub_paw":      True,
    "sub_equip":    True,
    "sub_walk":     True,
    "sub_sell":     True,
    "sub_sell_all": False,       # sells the whole backpack, so everyone turns it on for themselves
    "ignore_focus": False,
    "show_boxes":   True,
    "worlds":       [],      # empty = best unlocked world
    "rarities":     ["Ancient", "Divine", "Ethereal", "Cosmic", "Eternal", "Ascended", "Infinite"],
}
def load_cfg():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        for k, v in DEFAULT_CFG.items():
            cfg.setdefault(k, v)
        return cfg
    except Exception:
        return dict(DEFAULT_CFG)

def save_cfg(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass

# ---------- shared state ----------
state = {
    "hover_on":   False,
    "farm_on":    False,
    "focused":    False,
    "last_shot":  None,
    "last_hsv":   None,
    "farm_phase": "idle",
    "teach":      None,
    "update":     False,
    "panel":      (0.0, (0, 0, 0, 0), None),
    "scope":      (0.0, (0, 0, 0, 0)),     # when and where the scope was last seen, for the boxes
    "panel_off":  0.0,       # since when captures can't see the panel, 0 = they can
    "panel_tall": 290, "under_panel": 0.0,      # when a purple circle was last seen under it
    "clicks":     0,
    "detected":   False,
    "error":      "",
}
state_lock = threading.Lock()
stop_flag  = threading.Event()
cfg        = load_cfg()
walk_held  = {"on": False, "key": "w"}   # the walking keys being held

_cam = None
_cam_lock = threading.Lock()

PANEL_WIDTH, PANEL_TALL = 290, 290               # biggest the panel gets

def panel_corner(w, h):
    """Left and bottom edge of the panel inside a view."""
    return int(w * 0.008), int(h * 0.88)

def grab_frame():
    """Roblox window contents plus its screen offset, or (None, 0, 0).

    The panel can be seen in captures, so its corner is blacked out or the bot would read its own text."""
    off = state["panel_off"]
    clear = off and time.time() - off > 0.04     # old enough that the next picture is without the panel
    shot, l, t = grab_window()
    if shot is not None and cfg["show_boxes"] and not (clear and state["panel_off"] == off):
        if not shot.flags.writeable: shot = shot.copy()
        x, y = panel_corner(shot.shape[1], shot.shape[0])
        shot[max(0, y - state["panel_tall"]):y, x:x + PANEL_WIDTH] = 0
    return shot, l, t

def roblox_showing():
    """True when no other window covers Roblox, also while the player clicked on something else."""
    if roblox_focused(): return True
    hwnd = find_roblox_hwnd()
    if not hwnd or user32.IsIconic(hwnd): return False
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    for fx, fy in ((0.5, 0.5), (0.5, 0.15), (0.5, 0.85), (0.2, 0.5), (0.8, 0.5)):
        at = user32.WindowFromPoint(wintypes.POINT(int(r.left + (r.right - r.left) * fx), int(r.top + (r.bottom - r.top) * fy)))
        if user32.GetAncestor(at, 2) != hwnd: return False
    return True

def grab_window():
    global _cam
    hwnd = user32.GetForegroundWindow() if roblox_focused() else find_roblox_hwnd()
    if not hwnd: return None, 0, 0
    rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    l, t = origin.x, origin.y
    r, b = l + rect.right, t + rect.bottom
    if rect.right < 400 or rect.bottom < 300: return None, 0, 0
    view.update(at=(l, t), tall=rect.bottom, wide=rect.right, dots=user32.GetDpiForWindow(hwnd) / 96)
    with _cam_lock:
        if _cam is None:
            try:
                _cam = bettercam.create(output_color="BGR")
            except Exception:
                _cam = False                     # some laptops refuse fast capture
        if _cam and l >= 0 and t >= 0 and r <= _cam.width and b <= _cam.height:
            try:
                return _cam.grab(region=(l, t, r, b)), l, t
            except Exception:
                _cam = False
    # Same call PIL.ImageGrab makes. That module is not inside the shipped exe.
    (sx, sy), (sw, sh), data = Image.core.grabscreen_win32(False, True)[:3]
    screen = np.frombuffer(data, np.uint8).reshape(sh, (sw*3 + 3) & -4)[::-1, :sw*3].reshape(sh, sw, 3)
    l2, t2 = max(l, sx), max(t, sy)
    return screen[t2-sy:b-sy, l2-sx:r-sx].copy(), l2, t2

def toggle_hover():
    with state_lock:
        state["hover_on"] = not state["hover_on"]

def toggle_farm():
    with state_lock:
        state["farm_on"] = not state["farm_on"]

def ask_teach(answer):
    with state_lock: state["teach"] = answer

# ---------- hotkey listener ----------
_listener_lock = threading.Lock()
_hotkey_mode = {"keys": {}, "rebinding": False}

def _key_str_from_pynput(k):
    if isinstance(k, kb.KeyCode):
        if k.char: return k.char.lower()
        return f"vk{k.vk}"
    if isinstance(k, kb.Key):
        return k.name
    return str(k)

def _mouse_str(button):
    return f"mouse_{button.name}"

def key_code(name):
    """Windows key number for a saved key name, or 0."""
    buttons = {"mouse_left": 1, "mouse_right": 2, "mouse_middle": 4, "mouse_x1": 5, "mouse_x2": 6}
    if name in buttons: return buttons[name]
    if name in kb.Key.__members__: return kb.Key[name].value.vk or 0
    if re.fullmatch(r"vk\d+", name): return int(name[2:])
    code = user32.VkKeyScanW(ctypes.c_wchar(name)) if len(name) == 1 else -1
    return code & 0xFF if code != -1 else 0

def hotkey_worker():
    """Asks for the few chosen keys. A hook would put every mouse move on the PC through this program."""
    down = {}
    while not stop_flag.is_set():
        with _listener_lock:
            keys = {} if _hotkey_mode["rebinding"] else dict(_hotkey_mode["keys"])
        for name, action in keys.items():
            now = bool(user32.GetAsyncKeyState(key_code(name)) & 0x8000)
            if now and not down.get(name, True): action()
            down[name] = now
        time.sleep(0.015)

def rebuild_hotkeys():
    with _listener_lock:
        _hotkey_mode["keys"] = {}
        if cfg["hover_key"]:
            _hotkey_mode["keys"][cfg["hover_key"]] = toggle_hover
        if cfg["farm_key"]:
            _hotkey_mode["keys"][cfg["farm_key"]] = toggle_farm
        if cfg["teach_key"]:
            _hotkey_mode["keys"][cfg["teach_key"]] = lambda: ask_teach("good")
        if cfg["wrong_key"]:
            _hotkey_mode["keys"][cfg["wrong_key"]] = lambda: ask_teach("wrong")

# ---------- workers ----------
coach = CircleCoach(os.path.join(HERE, "circles.json"))

def hover_worker():
    looks = 0
    while not stop_flag.is_set():
        with state_lock:
            on = state["hover_on"]
        focused = on and focus_roblox_window()
        with state_lock: state["focused"] = focused
        if not focused:
            coach.pause()
            with state_lock: state["detected"] = False
            time.sleep(0.2 if on else 0.1); continue
        shot, ox, oy = grab_frame()
        if shot is None: time.sleep(0.05); continue
        hsv = cv2.cvtColor(shot, cv2.COLOR_BGR2HSV)
        with state_lock:
            state["last_shot"] = shot
            state["last_hsv"]  = hsv
        if modal_open(hsv):
            coach.pause()
            with state_lock: state["detected"] = False
            time.sleep(0.15); continue
        h, w = hsv.shape[:2]
        looks += 1
        # Once the size is known, only check that one, and all of them now and then.
        size = coach.data["size"]
        found = find_purple_circle(hsv, (size,) if size and looks % 20 else circle_sizes)
        cx, cy = cursor()
        now = time.time()
        left, bottom = panel_corner(w, h)
        if found and found[1]*h < left + PANEL_WIDTH + 40 and bottom - state["panel_tall"] - 40 < found[2]*h < bottom + 40:
            state["under_panel"] = now
        spot = coach.step(now, found, ((cx - ox) / h, (cy - oy) / h), w / h)
        with state_lock:
            state["detected"] = spot is not None
        hit = spot and (int(spot[0] * h) + ox, int(spot[1] * h) + oy)
        if hit and not on_menu_button(*hit):
            if abs(cx - hit[0]) > 25 or abs(cy - hit[1]) > 25:
                human_move((hit[0] + random.randint(-3, 3),
                            hit[1] + random.randint(-3, 3)))
            else:
                hid_move(1, 0); time.sleep(0.01); hid_move(-1, 0)
        time.sleep(0.04)

def _hold_key(keys):
    """Hold these letter keys and no others, or nothing."""
    keys = keys or ""
    if walk_held["on"]:
        for k in walk_held["key"]:
            if k not in keys: kbd.release(k)
    for k in keys:
        if not walk_held["on"] or k not in walk_held["key"]: kbd.press(k)
    walk_held.update(on=bool(keys), key=keys or walk_held["key"])

def _hold_w(on): _hold_key("w" if on else None)

nav = {"kind": None, "seen": 0.0, "sure": 0, "turned": 0.0, "found": None, "keys": None, "near": False,
       "step": 0, "turns": 0, "best": None, "moved": 0.0, "struggle": 0, "side": 1, "high": None, "zoomed": False, "hud": 0.0, "backs": 0}

class Routes:
    """Remembers how far to turn to see the ledge, for each place a walk starts from.

    Turns are seconds of the arrow key, right is above zero."""
    def __init__(self, path):
        self.path, self.data = path, {}
        try:
            with open(path, encoding="utf-8") as f: self.data = json.load(f)
        except Exception: pass

    def get(self, kind):
        return float(np.median(self.data[kind])) if self.data.get(kind) else None

    def learn(self, kind, turned):
        self.data[kind] = (self.data.get(kind, []) + [round(turned, 2)])[-5:]
        self.save()

    def failed(self, kind):
        """The walk did not get there: drop the learned way. The next one looks from the other camera height."""
        self.data["high"] = not self.data.get("high", True)
        self.data.pop(kind, None)
        self.save()

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f: json.dump(self.data, f)
        except OSError: pass

routes = Routes(os.path.join(HERE, "routes.json"))

def turn_camera(direction, seconds):
    k = KbKey.right if direction > 0 else KbKey.left
    kbd.press(k); time.sleep(seconds); kbd.release(k)

def turn(seconds):
    if abs(seconds) < 0.02: return
    turn_camera(seconds, abs(seconds))
    nav["turned"] += seconds

def camera_speed(folder=os.path.expandvars(r"%LOCALAPPDATA%\Roblox")):
    """Degrees the camera tilts per mouse step, from this player's own Roblox settings."""
    try:
        path = max((f for f in glob.glob(os.path.join(folder, "GlobalBasicSettings_*.xml")) if "Studio" not in f),
                   key=os.path.getmtime)
        with open(path, encoding="utf-8", errors="ignore") as f: text = f.read()
        third = re.search(r'name="MouseSensitivityThirdPerson">\s*<X>[^<]*</X>\s*<Y>([\d.]+)', text)
        speed = float((third or re.search(r'name="MouseSensitivity">([\d.]+)', text)).group(1))
        flip = -1 if re.search(r'name="CameraYInverted">true', text) else 1
    except (ValueError, AttributeError, OSError): speed, flip = 1.0, 1
    return 0.385 * min(10.0, max(0.05, speed)) * flip

def set_view(high):
    """Tilt the camera to a known angle: from above, or almost level. Zooms out a little once."""
    nav["high"] = high
    hwnd = find_roblox_hwnd()
    if not hwnd or not roblox_focused(): return
    rect, mid = wintypes.RECT(), wintypes.POINT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    mid.x, mid.y = rect.right // 2, rect.bottom // 2
    user32.ClientToScreen(hwnd, ctypes.byref(mid))
    human_move((mid.x, mid.y))
    if not nav["zoomed"]:
        nav["zoomed"] = True
        for clicks, way in ((50, 1), (18, -1)):          # all the way in first, so the end is always the same
            for _ in range(clicks): mouse.scroll(0, way); time.sleep(0.02)
    speed = camera_speed()
    def tilt(degrees):
        steps = 20
        for _ in range(steps): hid_move(0, round(degrees / speed / steps)); time.sleep(0.01)
    hid_rdown()
    try:
        time.sleep(0.05)
        tilt(170)                                # Roblox stops at 80 degrees down
        tilt(-(80 - (42 if high else 15)))
    finally: hid_rup()

def reset_character():
    """Roblox's own shortcut: menu, Reset Character, confirm."""
    _hold_w(False)
    if not roblox_focused(): return
    for key, wait in ((KbKey.esc, 0.6), ("r", 0.5), (KbKey.enter, 0.5)):
        kbd.press(key); time.sleep(0.06); kbd.release(key); time.sleep(wait)

def start_walk(kind):
    """A new walk to the ledge. Nothing moves until the first look."""
    _hold_key(None)
    nav.update(kind=kind, seen=0.0, sure=0, turned=0.0, found=None, keys=None, near=False,
               step=0, turns=0, best=None, moved=0.0, struggle=0, high=None, backs=0)

def walk_arrived(now):
    """The scope opened. When that came from this walk, remember the way."""
    if nav["kind"] and nav["found"] is not None and now - nav["seen"] < 8:
        routes.learn(nav["kind"], nav["found"])
    nav.update(kind=None, found=None, sure=0)

def ground(x, y, shape):
    """The floor under a point of the view, seen from the camera, in camera heights: (right, away)."""
    pitch = np.radians({True: 32, False: 15, None: 22}[nav["high"]])
    u, v = (x - 0.5) * 1.4 * shape[1] / shape[0], (y - 0.5) * 1.4         # Roblox looks 70 degrees high
    down = max(0.06, np.sin(pitch) + v * np.cos(pitch))
    return np.array([u, np.cos(pitch) - v * np.sin(pitch)]) / down

def heading(way): return float(np.arctan2(way[0], way[1])), float(np.linalg.norm(way))

def ledge_way(ledge, shape):
    """Direction (0 = away from the camera, right is above zero) and distance from the character,
    who is always in the middle of the view, to the closest part of the ledge."""
    me = ground(0.5, 0.54, shape)
    a, b = np.array(ledge[0]), np.array(ledge[1])
    ends = ground(*a, shape), ground(*b, shape)
    along = ends[1] - ends[0]
    at = float((me - ends[0]) @ along / max(1e-6, along @ along))
    if not 0 <= at <= 1 and np.linalg.norm(me - ends[0] - at * along) < 1.5:
        # Beside the end of the strip, where the wall corner is: walk out over the grass first, then step on it.
        across = ground(*ledge[2], shape) - ground(*((a + b) / 2), shape)
        near = ends[0] + along * (0.25 if at < 0.5 else 0.75)
        return heading(near - 0.35 * across / max(1e-6, np.linalg.norm(across)) - me)
    ways = [ground(*(a + (b - a) * t), shape) - me for t in np.linspace(0.12, 0.88, 9)]
    way = min(ways, key=np.linalg.norm)
    across = ground(*ledge[2], shape) - ground(*((a + b) / 2), shape)
    return heading(way + 0.25 * across / max(1e-6, np.linalg.norm(across)))      # close by, this decides: over the glow, onto the orange

def stand_way(sign, shape):
    """Direction and distance to the floor in front of the SELL stand, a few letters below its sign."""
    x, y, tall = sign
    return heading(ground(x, min(0.98, y + 4.8 * tall), shape) - ground(0.5, 0.54, shape))

walk_keys = ("w", "wd", "d", "sd", "s", "sa", "a", "wa")          # every 45 degrees, clockwise

def pens_ahead(hsv):
    """How far beside the middle the purple pens are, in parts of the view, when looking at them. Else None."""
    small = cv2.resize(hsv, (240, 135), interpolation=cv2.INTER_NEAREST)[20:120, 18:206]
    ys, xs = np.nonzero(cv2.inRange(small, np.array([128, 170, 110]), np.array([152, 255, 255])))
    if len(xs) < 110 or np.median(ys) + 20 > 0.62 * 135: return None
    return float(np.median(xs) + 18) / 240 - 0.5

def lobby_buttons(hsv):
    """The blue Index button is there. It goes away the moment the scope starts to open."""
    h, w = hsv.shape[:2]
    spot = hsv[int(h*0.535):int(h*0.575), int(w*0.024):int(w*0.048)]
    return ((spot[..., 0] >= 98) & (spot[..., 0] <= 118) & (spot[..., 1] > 120) & (spot[..., 2] > 140)).mean() > 0.4

def walk_step(hsv, now):
    """Walk onto the orange ledge, which opens the scope, or to the SELL stand. Returns the phase."""
    selling = nav["kind"] == "sell"
    goal = "SELL stand" if selling else "orange strip"
    if lobby_buttons(hsv): nav["hud"] = now
    elif now - nav["hud"] < 5:                   # moving the camera now would end up in the scope
        _hold_key(nav["keys"] if nav["found"] is not None else None)
        return "scope is opening"
    seen = find_sell_sign(hsv) if selling else find_ledge(hsv)
    if seen:
        way, far = (stand_way if selling else ledge_way)(seen, hsv.shape)
        nav.update(seen=now, sure=nav["sure"] + 1, near=far < 0.5, turns=0, step=max(1, nav["step"]))
        if nav["sure"] < 2: return goal + " seen"
        if nav["found"] is None: nav.update(found=nav["turned"], best=None)
        if nav["best"] is None or far < nav["best"] * 0.96:
            if nav["best"] is not None: nav["struggle"] = 0       # getting closer
            nav.update(best=far, moved=now)
        elif now - nav["moved"] > 1.5:
            unstick(now)
            return "stuck: going around"
        old = nav["keys"]
        if old is None or abs((np.degrees(way) - 45 * walk_keys.index(old) + 180) % 360 - 180) > 30:
            nav["keys"] = walk_keys[int(round(np.degrees(way) / 45)) % 8]
        _hold_key(nav["keys"])
        return "walk: to " + goal
    if nav["found"] is not None and now - nav["seen"] < (4.0 if nav["near"] else 2.0):
        _hold_key(nav["keys"])                   # the ledge is under the character just before the scope opens
        return "walk: stepping on"
    _hold_key(None)
    if nav["found"] is not None:                 # it was right here: step back until it shows again, do not spin
        nav.update(found=None, step=1, turns=0, backs=nav["backs"] + 1, best=None, moved=now)
        nav["struggle"] += nav["backs"] > 1
        _hold_key(walk_keys[(walk_keys.index(nav["keys"] or "w") + 4) % 8]); time.sleep(0.5); _hold_key(None)
        return "stepping back to see the " + goal
    nav["sure"] = 0
    look = "search: looking for " + goal
    if nav["step"] < 3: nav["step"] += 1; return look             # a few looks before moving anything
    if nav["step"] == 3:
        nav["step"] = 4
        if nav["high"] is None and not nav["backs"]: set_view(routes.data.get("high", True)); return look
    if nav["step"] == 4:
        nav["step"] = 5
        pens, known = pens_ahead(hsv), routes.get(nav["kind"])
        if pens is not None:                     # the ledge is opposite the pens
            turn(1.5 + pens * 0.85 if pens < 0 else -1.5 + pens * 0.85)
            return "turning around"
        if known and not nav["turned"]: turn(known); return f"turning to where the {goal} was"
    nav["turns"] += 1
    if nav["turns"] % 11 == 0:                   # full circle, nothing seen
        nav["struggle"] += 2
        set_view(not nav["high"])
        if nav["turns"] % 22 == 0: _hold_key("w"); time.sleep(0.8); _hold_key(None)
        nav["step"] = 4
        return look
    turn(0.3)
    return look

def unstick(now):
    """Something is in the way: jump, and go around it, the other side every time."""
    nav["struggle"] += 1; nav["side"] = -nav["side"]
    at = walk_keys.index(nav["keys"] or "w")
    kbd.press(KbKey.space); time.sleep(0.15); kbd.release(KbKey.space)
    _hold_key(walk_keys[(at + 2 * nav["side"]) % 8]); time.sleep(0.4 + 0.15 * nav["struggle"])
    nav.update(best=None, moved=now)

look_sides = (0.0, 0.16, -0.16, 0.32, -0.32)   # where to look, in view heights beside the sign
look_depths = (0.25, 0.55, 0.05)               # how deep into the world, from the range wall

class AimMemory:
    """What was learned about aiming: mouse sensitivity, and where animals were met."""
    def __init__(self, path):
        self.path, self.data = path, {"gain": None, "met": [], "floors": {}, "wrong": {},
                                     "shots": {}, "auto": [], "hatches": [], "score": [], "best": None, "looks": {}, "worth": {}, "sized": False, "whole": False}
        try:
            with open(path, encoding="utf-8") as f: self.data.update(json.load(f))
        except Exception: pass
        if not self.data["sized"]:
            # Older versions saved "normal" when the size had not shown up yet. Forget those sizes, keep the types.
            self.data.update(sized=True, score=[], hatches=[[at, None if z == "NORMAL" else z, m] for at, z, m in self.data["hatches"]])

        if not self.data["whole"]:
            # Subzero animals were learned from their feet and tails before. Learn those again from whole animals.
            self.data["whole"] = True
            self.data["looks"].pop("Subzero", None)

    def moved(self, seen, sent):
        """Compare how far the sign moved with how far the mouse was sent. Returns the better gain."""
        real = (seen[0]*sent[0] + seen[1]*sent[1]) / max(1e-6, sent[0]**2 + sent[1]**2)
        side = abs(seen[0]*sent[1] - seen[1]*sent[0]) / max(1e-6, sent[0]**2 + sent[1]**2)
        if not 0.05 < real < 20 or side > 0.35 * real: return None      # not the same sign
        hunt["gain"] = 0.4 * hunt["gain"] + 0.6 * real
        self.data["gain"] = round(hunt["gain"], 4)
        return hunt["gain"]

    def met(self, x, y):
        """An animal of the right world was read here, measured from the sign in view heights."""
        self.data["met"] = (self.data["met"] + [[round(x, 3), round(y, 3)]])[-60:]
        self.save()

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f: json.dump(self.data, f)
        except OSError: pass

aim = AimMemory(os.path.join(HERE, "aim.json"))

scope_side = 360

def new_hunt():
    return {"mode": "probe", "wait": 0.0, "gain": 1.0, "probe": 30, "still": None,
            "pos": [0.0, 0.0], "targets": [], "look": 0, "seen": None, "shots": 0, "skip": 0.0,
            "travel": "up", "world": None, "since": 0.0, "last": 0.0, "knob": 0.0,
            "glide": None, "sign": None, "floor": None, "feet": None, "tries": 0,
            "hold": 0.0, "want": None, "came": 0.0,
            "side": None, "from": None, "sent": [0.0, 0.0], "shown": 0, "pic": 0.0,
            "checked": [], "blind": 0, "fresh": True, "stale": 0, "empty": 0, "lost": False, "ups": 0, "settled": 0,
            "animals": [], "scanned": 0.0, "goal": None, "speed": 0.0}

hunt = new_hunt()

def on_animal(hsv):
    """False when there is bare floor right under the crosshair: the aim landed beside the animal."""
    feet = find_feet(hsv)
    return feet is None or feet > 0.505

def mark_checked(now, keep, h):
    """The animal under the crosshair was looked at: leave it alone for a while."""
    x, y = hunt["pos"]
    near = 0.06 * h
    hunt["checked"] = [c for c in hunt["checked"] if now < c["until"]
                       and not (abs(c["x"] - x) < near and abs(c["y"] - y) < near)][-20:]
    hunt["checked"].append({"x": x, "y": y, "at": now, "until": now + keep})

def not_checked(animals, now, h):
    """Drop the animals that were looked at already.

    Animals walk, so each remembered one claims the closest animal it could have become,
    and only that one. Its place is then updated, which follows it around.
    The whole box of an animal counts, so its other end is not a new animal."""
    hunt["checked"] = [c for c in hunt["checked"] if now < c["until"]]
    pairs = []
    for i, c in enumerate(hunt["checked"]):
        reach = min(0.2, 0.05 + 0.1 * (now - c["at"])) * h
        for j, a in enumerate(animals):
            x0, y0, x1, y1 = a[4] if len(a) > 4 else (a[0], a[1], a[0], a[1])
            dx, dy = max(x0 - c["x"], c["x"] - x1, 0), max(y0 - c["y"], c["y"] - y1, 0)
            if dx < reach and dy < 0.07 * h: pairs.append((dx + dy, abs(a[0] - c["x"]) + abs(a[1] - c["y"]), i, j))
    old, used = set(), set()
    for off, _, i, j in sorted(pairs):
        if i in used: continue
        if j in old:                             # looked at twice: the second one does not claim a neighbour
            if off == 0: used.add(i)
            continue
        used.add(i); old.add(j)
        hunt["checked"][i].update(x=animals[j][0], y=animals[j][1], at=now)
    return [a for j, a in enumerate(animals) if j not in old]

def scope_view(hsv):
    """Brightness of the square inside the scope, plus real pixels per view pixel."""
    h, w = hsv.shape[:2]
    half = int(h * 0.32)
    view = hsv[h//2-half:h//2+half, w//2-half:w//2+half, 2]
    return cv2.resize(view, (scope_side, scope_side), interpolation=cv2.INTER_AREA), 2 * half / scope_side

def moving_animals(before, after, scale):
    """Offsets from the crosshair, in real pixels, of things that moved. Nearest first."""
    m = (cv2.absdiff(before, after) > 28).astype(np.uint8)
    m[:int(scope_side*0.30)] = 0                 # clouds and flags
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    m = cv2.dilate(m, np.ones((13, 11), np.uint8))   # join the parts of one animal
    if m.mean() > 0.5: return []                 # the whole view moved, not the animals
    n, _, stats, centres = cv2.connectedComponentsWithStats(m)
    c = scope_side / 2
    found = [((x - c) * scale, (y - c) * scale, (st[1] + st[3] - 6 - c) * scale,
              st[2] * scale, st[3] * scale) for (x, y), st in zip(centres[1:], stats[1:])
             if st[cv2.CC_STAT_AREA] > 120]
    return sorted(found, key=lambda t: t[0]**2 + t[1]**2)[:6]

view_side = 480                                  # the scope is looked at in this size
view_part = 0.42                                 # half of it, in parts of the picture height
# Plants on the floor are no animals: hue low, high, lowest saturation and brightness.
SCENERY = {"Alien Planet": ((68, 82, 175, 150), (44, 62, 100, 170))}

def scope_objects(hsv):
    """Everything standing on the wanted floor: (numbered areas, how many pixels of each on it, colour of each pixel,
    real pixels per view pixel, where the floor is, box of each area).

    The floor of a room is one clean shape without dents, so what is in that shape and not floor stands on it."""
    H, W = hsv.shape[:2]
    half, c = int(H * view_part), view_side // 2
    v = cv2.resize(hsv[H//2-half:H//2+half, W//2-half:W//2+half], (view_side, view_side), interpolation=cv2.INTER_AREA)
    k = 2 * half / view_side
    for a in (v, v.transpose(1, 0, 2)):          # paint over the crosshair lines
        dark = a[c-1:c+2, :, 2].min(axis=0) < np.maximum(70, 0.75 * a[c+8, :, 2])
        a[c-5:c+6, dark] = a[c+6:c+17, dark]
    hue, sat, val = v[..., 0], v[..., 1], v[..., 2]
    look = floor_look(hunt["want"])
    if look is None and hunt["floor"]: look = ((hunt["floor"][0] - 9) % 180, (hunt["floor"][0] + 9) % 180, hunt["floor"][1] - 70, hunt["floor"][1] + 60)
    if look is None: return None
    yy, xx = np.ogrid[:view_side, :view_side]
    inside = (yy - c) ** 2 + (xx - c) ** 2 < (c * 0.435 / view_part) ** 2
    top = int((hunt["sign"] + wall_gap - 0.5) * H / k + c) if hunt["travel"] == "top" and hunt["sign"] is not None else int(0.36 * view_side)
    if hunt["want"] == "Subzero": top = int(0.1 * view_side)        # its floor ends at a slant in side views, see below
    top = min(view_side - 1, max(0, top))
    floor = matches_look(hue, sat, look) & inside & (val > 90)
    icy = hunt["want"] == "Subzero"
    if icy: floor &= (hue > 97) | (sat < 113)    # light blue fur is a bit greener and stronger than the ice
    floor = floor.astype(np.uint8)
    floor[:top] = 0
    solid = cv2.morphologyEx(floor, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    n, parts, stats, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(solid, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)))
    if n < 2: return None
    big = np.flatnonzero(stats[:, 4] > 0.12 * stats[1:, 4].max())
    big = big[big > 0]
    if icy:                                      # the top of its walls has the colour of the floor: take what lies lowest
        low = np.bincount(parts[c:].ravel(), minlength=n)[1:]
        main = 1 + int(low.argmax())
        big = big[stats[big, 1] >= stats[main, 1] - 12]
        if not len(big): return None
    good = np.isin(parts, big) & (solid > 0)
    if np.count_nonzero(good) < 400: return None
    rows = np.flatnonzero(good.any(axis=1))      # the first and last of each row are enough for the outline
    points = np.concatenate([np.stack([rows, good[rows].argmax(axis=1)], 1), np.stack([rows, view_side - 1 - good[rows, ::-1].argmax(axis=1)], 1)])
    shape = np.zeros((view_side, view_side), np.uint8)
    cv2.fillConvexPoly(shape, cv2.convexHull(points[:, ::-1].astype(np.int32)), 1)
    shape = cv2.erode(shape, np.ones((3, 3), np.uint8))
    plant = np.zeros(hue.shape, bool)
    for low, high, strong, light in SCENERY.get(hunt["want"], ()): plant |= (hue >= low) & (hue <= high) & (sat >= strong) & (val >= light)
    bare = matches_look(hue, sat, (look[0], look[1], look[2] - 45, 130 if icy else 255))         # its paler tiles are no animals either
    if icy: bare &= (hue > 97) | (sat < 113)
    on_floor = (shape > 0) & ~bare & (floor == 0) & (val > 24) & ~plant  # doorways are black
    # Heads reach above the floor: add what is not a big plain area there.
    color = (hue // 6).astype(np.uint8) * 3 + np.clip((sat.astype(np.int16) - 40) // 80, 0, 2).astype(np.uint8)
    color[sat < 40] = 90 + (val[sat < 40] > 120)
    color[val < 45] = 92
    share = np.bincount(color[inside], minlength=93) / inside.sum()
    room = share > 0.025
    for i in np.flatnonzero(share[:90] > 0.025):
        for j in (i-3, i+3, i-1, i+1):
            if 0 <= j < 90 and share[j] > 0.006: room[j] = True
    above = (shape == 0) & inside & ~room[color] & (val > 24) & ~plant
    above[:max(0, top - 40)] = False
    mask = cv2.morphologyEx((on_floor | above).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((7, 1), np.uint8))      # the seam between floor and wall ties animals together
    n, labels, places, _ = cv2.connectedComponentsWithStats(mask)
    standing = np.bincount(labels[on_floor & (mask > 0)], minlength=n)
    label = (slice(c - 34, c - 6), slice(c - 44, c + 44))        # the rarity text hides colours there
    color[label] = np.where(val[label] < 60, 93, color[label])
    dark = None
    if icy:                                      # its black dragon flies in front of the back wall. Doorways are blacker still
        dark = cv2.morphologyEx(((val > 34) & (val < 78) & inside).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    return labels, standing, color, k, shape, places, dark

whole = {"of": None, "found": []}

def see_animals(hsv):
    """Every animal on the wanted floor in the whole scope, moving or not, one entry for each:
    [(x, y, feet, box, looks)] in real pixels from the crosshair, x and y are where to aim."""
    if whole["of"] is not hsv or whole["want"] != hunt["want"]: whole.update(of=hsv, want=hunt["want"], found=find_animals(hsv))
    return whole["found"]

def same_animal(a, b):
    """True when two pieces are one animal, not two next to each other."""
    ax0, ay0, ax1, ay1 = a["box"]; bx0, by0, bx1, by1 = b["box"]
    if min(ax1, bx1) - max(ax0, bx0) < -5 or min(ay1, by1) - max(ay0, by0) < -5: return False
    both = (max(ax1, bx1) - min(ax0, bx0)) * (max(ay1, by1) - min(ay0, by0))
    if both > 1.45 * ((ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0)) or a["size"] + b["size"] < 0.2 * both: return False
    small, big = sorted((a, b), key=lambda p: p["size"])
    alike = float(a["looks"] @ b["looks"])
    if small["size"] < 0.35 * big["size"]:                       # a foot, a tail, a head, but not a small animal beside it
        x0, _, x1, _ = big["box"]; sx0, _, sx1, _ = small["box"]
        grown = both / ((x1 - x0) * (big["box"][3] - big["box"][1]))
        return x0 - 0.1 * (x1 - x0) < (sx0 + sx1) / 2 < x1 + 0.1 * (x1 - x0) and grown < (1.25 if alike < 0.1 else 1.8)
    if min(ax1, bx1) - max(ax0, bx0) > 0.6 * min(ax1 - ax0, bx1 - bx0): return alike > 0.12      # above each other
    wide, tall = max(ax1, bx1) - min(ax0, bx0), max(a["box"][3], b["box"][3]) - min(a["box"][1], b["box"][1])
    return alike > 0.55 and wide < 1.6 * tall

def find_animals(hsv):
    seen = scope_objects(hsv)
    if seen is None: return []
    labels, standing, color, k, ground, places, dark = seen
    c, pieces = view_side / 2, []
    apart = int(0.07 * hsv.shape[0] / k)
    def piece(mask, x, y, thick, px, py):
        ys, xs = np.nonzero(mask)
        return {"mask": mask, "at": (x, y), "size": len(ys), "box": (x + xs.min(), y + ys.min(), x + xs.max() + 1, y + ys.max() + 1),
                "looks": looks_of(color[y:y+mask.shape[0], x:x+mask.shape[1]], mask), "thick": thick, "aim": (x + px, y + py)}
    for i in range(1, len(standing)):
        x, y, w, h, size = places[i]
        if standing[i] < 25: continue
        one = labels[y:y+h, x:x+w] == i
        # Different animals in front of each other are one area: take its thick parts and put those of one animal together again.
        thick = cv2.distanceTransform(np.pad(one, 1).astype(np.uint8), cv2.DIST_L2, 3)[1:-1, 1:-1]
        rest, spots, best = thick.copy(), [], thick.max()
        while len(spots) < 8 and rest.max() >= min(best, max(2, 0.38 * best)) > 0:
            py, px = np.unravel_index(rest.argmax(), rest.shape)
            spots.append((int(px), int(py)))
            cv2.circle(rest, spots[-1], int(max(apart, 1.8 * thick[py, px])), 0, -1)
        gy, gx = np.mgrid[:h, :w]
        owner = np.argmin([np.hypot(gx - px, gy - py) for px, py in spots], axis=0)
        for j, (px, py) in enumerate(spots):
            part = one & (owner == j)
            if np.count_nonzero(part) >= 25: pieces.append(piece(part, x, y, thick[py, px], px, py))
    pieces = [p for p in pieces if looks_memory.guess(p["looks"]).get(NOTHING, 0) < 0.8]
    pieces.sort(key=lambda p: -p["size"])
    i = 0
    while i < len(pieces):                       # biggest first, each takes what touches it
        a, j = pieces[i], i + 1
        while j < len(pieces):
            b = pieces[j]
            if not same_animal(a, b): j += 1; continue
            x0, y0, x1, y1 = [f(p, q) for f, p, q in zip((min, min, max, max), a["box"], b["box"])]
            mask = np.zeros((y1 - y0, x1 - x0), bool)
            for p in (a, b):
                bx0, by0, bx1, by1 = p["box"]; px, py = p["at"]
                mask[by0-y0:by1-y0, bx0-x0:bx1-x0] |= p["mask"][by0-py:by1-py, bx0-px:bx1-px]
            main = max(a, b, key=lambda p: p["thick"])
            a = pieces[i] = piece(mask, x0, y0, main["thick"], main["aim"][0] - x0, main["aim"][1] - y0)
            del pieces[j]
            j = i + 1
        i += 1
    out, small = [], 130 if hunt["want"] == "Subzero" else 60      # its floor has a seam that leaves crumbs
    for p in pieces:
        x0, y0, x1, y1 = p["box"]
        if p["size"] < small or x1 - x0 < 7 or y1 - y0 < (12 if small > 60 else 8) or x1 - x0 > (3 if y1 - y0 > 20 else 1.7) * (y1 - y0): continue     # flat bits along a wall
        if not ground[max(0, y1 - 6):y1, x0:x1].any(): continue          # stands in a nearer world, only its head is over this floor
        out.append(((p["aim"][0] - c) * k, (p["aim"][1] - c) * k, (y1 - c) * k, tuple((v - c) * k for v in p["box"]), p["looks"]))
    end = ice_wall(hsv) if dark is not None else 0
    if end:
        end = (end - 0.5) * hsv.shape[0] / k + c
        _, parts, stats, _ = cv2.connectedComponentsWithStats(dark)
        for i, (x, y, w, h, size) in enumerate(stats):
            if i == 0 or size < 120 or w < 10 or h < 8 or not end - 40 <= y + h <= end + 20 or w < 0.8 * h: continue
            ax, ay = (x + w / 2 - c) * k, (y + h / 2 - c) * k
            if any(a[3][0] < ax < a[3][2] and a[3][1] < ay < a[3][3] for a in out): continue
            out.append((ax, ay, (y + h - c) * k, tuple((v - c) * k for v in (x, y, x + w, y + h)), looks_of(color, parts == i)))
    return out

def animal_here(hsv):
    """The animal under the crosshair, or None. Of two in front of each other the nearer one."""
    m = 0.015 * hsv.shape[0]
    here = [a for a in see_animals(hsv) if a[3][0] - m < 0 < a[3][2] + m and a[3][1] - 3*m < 0 < a[3][3] + m]
    return max(here, key=lambda a: a[2], default=None)

def stands_here(hsv, animal):
    """True when the wanted floor is right under the feet of this animal, however big it is."""
    look, (h, w) = floor_look(hunt["want"]), hsv.shape[:2]
    x0, _, x1, y1 = animal[3]
    under = hsv[int(h/2 + y1 + 0.004*h):int(h/2 + y1 + 0.022*h), max(0, int(w/2 + x0)):max(0, int(w/2 + x1))].reshape(-1, 3)
    return look is not None and len(under) > 0 and float(matches_look(under[:, 0], under[:, 1], look).mean()) > 0.5

def looks_of(color, mask):
    """How much of each colour an animal has, blurred over neighbouring colours so light matters less."""
    n = np.bincount(color[mask], minlength=94).astype(np.float32)[:93]
    hues = n[:90].reshape(30, 3)
    hues = hues + 0.5 * (np.roll(hues, 1, 0) + np.roll(hues, -1, 0))
    n = np.sqrt(np.concatenate([hues.ravel(), n[90:]]))
    return n / max(1e-6, float(np.linalg.norm(n)))

def close_up(hsv):
    """Looks of what is right under the crosshair, or None."""
    animal = animal_here(hsv)
    return animal and animal[4]

START_LOOKS = {"Alien Planet": {                # learned from recordings, so the first hunt knows something
    "Cosmic": ["AAAAAwAABAAAAwMABRYcCys3DjRCETE2GSodISMMIx0JIRcGIRMFIRMFHxYMHxsfIiMpIysgISwTHyohGykxFCUwDiAkCBgZAw8QBAgIAwADAAAAAAAAAAAABhAR", "AAAABAAADAAAEQAADgAAEgAGGAAVFAkeDA0cCBAaABUYBBsSCSwSCz0vCT5QBi9YBilABC4mAC0eACYeACQ3ACNEABkzAAwUAAAGAAAAAAAAAAAAAAAAAAAAAAAA", "AwYAAwQABQMABgAEBAUYAwoqBA0tBg8jCBMYDBoREh0MFRsLFhgMFhYKGBgsGyBcHChsGSdMFB0hJBQdLxMeIxUfDxUjCg8kBgobBgcMBQYABAsABA8ABAwACwAA", "AwUCChUCDx0CDhYFCQsXBgw3BhRIBxk4CRkcDRcRDhcNDBkMCx0NCx8aDCA5ECBJGCA4HDIZIUwPJE8KGjcJDhwLDBYPCBERAwoNAQYFAAQBAAwAABEAAAwCBhUJ"],
    "Ethereal": ["CxAbFSAVGCoLFCAMDg0LDQcIDAUGDQMHDAMJCwUJCwcICwcICgcICQkIChUrDCBODCNWCyY9Dy0dEzIjFDUyFzQxGS8iEyYXCxoVCxMRChANBhUMAhoMAxYUACwM", "EV0jG1IeGkEXDzEUBxwMBxoFBRcHBRMHCgwHCwoFDg8AEhAFDg0JBw8JBxEJCRMQChUUBxMRABANBxQMFBsLHh4HHhsFGBUHFRUHExkJEh4MESERDCAXBUUfDGcA", "AAMFAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQDAAcOAAkWBBInBiJJEjJnLDZlPC8+NCYOJCAFHB0IGyIRGiEcERUfBAYWAAQJAAQGAAUIAAcJAAUIBSoK", "AAAAAAAAAAAAAAAAAAAABgcDCxAGDBYIDhcGEBUDERYAEhYAERYHEhoRFSctFjU6GDkrGzQQGywMHTErHj1AHEc6FkYkDjUTBh8HAA8AAAAAAAAAAAAAAAAAAAYi", "AAgEAAADAAAAAAAAAAQAAwcFBRAJCBoLChsKDRcIEBQFERQEERUDEBkMECciEjMtFzIkGykSHScTHi8tHztBK0Y9NEUpJjEZDBcQAAsKAA0HABUIABkJABQHAAcR"],
    "Ancient": ["DBMJJ0QOPF4OOEkJJB0CFAsCEgkDEgkCEQcFEAUJEAUJEwYGFAkCFRUHFDcuEkhAEDcwEBoNEBQCDxIEERIJFBIRFBEZEBAbDQ8XDhARDg4MCQkJBAIJAAIHBRET", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADAAQGAAgdABtLACprAzBkBDA/BC4aBSkKBiYyBSdOBCVIAhsqAAwQAAMAAAAAAAAAAAAAAAAAAAAJ", "DxMNK1EfP3cmOWQaJC4GGQ0AFgwAEwkAEwgAFA0AFRMGFRUIExYJERgOEB0SDx0QChcJCxIADQ8ADA0ACRYIDR0MEhkKEQ0GCwYGBwgGBAYHAAAJAAAKBAQICjYA", "Bw0JFywOIj0OHy8IExMCDAkFCw4KCxUMDhUIDxIEEBAGERMJEx0RFConFDpDFkJLHDc2ICgWHyIHGx8DGyEMGSkXEysdDB8bCQ0TCAoNBgkLBAYJAwIHAQUFAhAL", "BhcJGz4NLFQNLUMKICIIFx8QFSMWFRwUFxQNGBMJFhMIFRIKFRMKFBcIEigkDzE0DyUoERYOERUEFR8FGigOFyIhEBgqDBQiCxQZCxUVCRkPBhoPBBQMAgwHAyMG"],
    "Divine": ["AAAHAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABIHABwPExwTIBsSMCwYWlgma2wqR0sdBRISAAAPABcM", "FQ4BKCcCMjUBKCgAFg4AEQUAEAMADwMADwQADwQAEQMAEgQAEwYAExMYETJHDkNhDDhPDSgnDyMPEB0BEBsBER4KDx4SCxgVDhIRFhsNGSAMFBcLDwcHDgQEAA8L"],
    "nothing": ["AAAGAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQABAcACQcADQQADwAADQAACwYACgoABgoAAAoAAAsEAA4HAA5YAA2YAAuYAAdZAAAQAAAOAAALAAANAAAPAAAMAAAA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABgYADA8AEBMAERYLFB0PGCALGB0AGRcAHBEAIhMAPlUAUHsJQGUdHzQnDxwdBgYJAAAAAAAAAAAAAAAAAAAAAAAA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAM1AAU38AUHgQNU8XGycQBwAAAAAAAAAAAAAAAAAAAAAAAAAA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA0AACUZCDEnCykiCB4SAB0GAB4AACBGAByDABSOAAtaAAASAAAAAAAAAAAAAAAAAAAAAAAA"],
}, "Subzero": {
    "Divine": ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEBYHGSoMGjwOH0AQIy8XHyUuGC1FES5VCytkBSVeAho6AAoOAAAAAAAAAAAAAAAAAAMA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEhAGGiYIFmAGFHwDGVcLGhwkFyE+EiRNCiVMBB85AhEcAAAAAAAAAAAAAAAAAAAAAAAA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAwAABAAABAAAAwAAAwIABQUAIB8ALzYIJ00QHFUWHj8YHCcjFSo3DSlMCSRRCh08DRUbEhQJHhwIIx4GFxQDAAMAAwQR", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAACAAAFQUAJAwGKRkjIyZFGS1dEyptEyJyEB1bCxYvBQoJAAAAAAAAAAAAAAAAAAAA", "CQAABgAABQAABgAABAAAAwAAAwAAAgAAAgAAAgAAAgAAAAAAAAAAAwQAJhsAOT8HM1sdKls8J0VGHyswGR0UGhsaGxkaGBQSGA0IIAwEJg0FIgoEGQUDDwACEw8F"],
    "Cosmic": ["AAAAAAMCBSVQEUJ+H0dwJTE4JBUFHwkAGgYCFwcDFwUCFwMCFwIDGwQCHwsAHREAFhEAEAoDCwQECAQEBQUEAwQFAAIFAAIDAAMAAAIAAAAAAAAAAAAAAAAAAxwK", "AAAAAgABBRw8ETRgHTlZIiYvIA0DGgUAFQIAEgEAEQIAEgMAFAMAGAMALBUBOTMELUAKGDEQFBgTEhUVDxUdDRIlDQ4kDAkXCAQHAwEBAAAAAAAAAAAAAAAAACMK", "Xw0AMwgADAAADAEADAIADAEADAAACwEACgIACwMACwIACwIADAIADAIADQMADwYAEwoBIgoCMAcBMgUAKgQAJQMAJQMAJQIAJQIALAIAOQEASgEAYQcAcA0ADUMA", "TA0AKAgADAIACwEACgEACQIACgIACwIACwEACwEACwEACwEACQEACQYIHCARKDUXI0AZHT8cISscHxMYGxAZGgwcGggbHAUUHQMJHwIAKAIANgIATAcAWgwAC0gA"],
    "nothing": ["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAASjwSa18kUV0xHUs0GTgoEhwVAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA4A", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAFRcAXDkAf1kAXl0AJ0QAJCwAFxsAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAsA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAwAACsNC34bE6UkFnQkERsZCBAJAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAkABGkFBpVHBGtkABBGAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGFsOJ5kUJpQOFVIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"],
}}
NOTHING = "nothing"                              # looks of things that never show a rarity

class LooksMemory:
    """How the animals of each world look, learned from close-ups. It only decides who is checked first:
    the rarity the game shows over an animal still decides the shot."""
    def __init__(self): self.known, self.of = {}, None

    def load(self):
        if self.of is not aim: self.of, self.known = aim, {
            world: {name: [np.frombuffer(base64.b64decode(v), np.uint8) / 255 for v in vs] for name, vs in kinds.items()}
            for world, kinds in {w: {**START_LOOKS.get(w, {}), **aim.data["looks"].get(w, {})} for w in {*START_LOOKS, *aim.data["looks"]}}.items()}
        return self.known

    def guess(self, looks):
        """{name: chance} for these looks. What is like nothing known stays under 1 in total."""
        kinds = self.load().get(hunt["want"])
        if not kinds: return {}
        near = {name: float(np.max(np.stack(vs) @ looks)) for name, vs in kinds.items() if vs}
        power = {name: np.exp((n - 0.86) / 0.03) for name, n in near.items()}
        total = 1.0 + sum(power.values())
        return {name: float(v / total) for name, v in power.items()}

    def learn(self, hsv, name):
        """Remember the thing under the crosshair as this rarity, with a small picture to look at."""
        looks = close_up(hsv)
        if looks is None or not hunt["want"]: return
        mine = self.load().setdefault(hunt["want"], {}).setdefault(name, [])
        if mine and float(np.max(np.stack(mine) @ looks)) > 0.985: return           # knows it already
        mine.append(np.round(looks * 255).astype(np.uint8) / 255)
        del mine[:-12]
        aim.data["looks"].setdefault(hunt["want"], {})[name] = [base64.b64encode(np.round(v * 255).astype(np.uint8).tobytes()).decode() for v in mine]
        aim.save()
        if name != NOTHING: save_close_up(hsv, name)

    def count(self): return sum(len(vs) for kinds in self.load().values() for name, vs in kinds.items() if name != NOTHING)

looks_memory = LooksMemory()

def save_close_up(hsv, name):
    """Keep the last 12 close-ups of each rarity of a world."""
    folder = os.path.join(HERE, "animals")
    os.makedirs(folder, exist_ok=True)
    h, w = hsv.shape[:2]
    r, start = int(h * 0.13), f"{hunt['want']} {name} "
    mine = {f: os.path.getmtime(os.path.join(folder, f)) for f in os.listdir(folder) if f.startswith(start)}
    free = [f for f in (f"{start}{i:02d}.jpg" for i in range(12)) if f not in mine]
    img = cv2.cvtColor(hsv[h//2-r:h//2+r, w//2-r:w//2+r], cv2.COLOR_HSV2BGR)
    cv2.imwrite(os.path.join(folder, free[0] if free else min(mine, key=mine.get)), img, [cv2.IMWRITE_JPEG_QUALITY, 85])

def scan(hsv, now, rarities):
    """Look at the whole scope: where every animal is now and what it looks like. Fills hunt["animals"]."""
    x, y = hunt["pos"]
    h, out = hsv.shape[0], []
    for a, b, feet, box, looks in see_animals(hsv):
        chance = looks_memory.guess(looks)
        name = max(chance, key=chance.get) if chance else None
        wanted = sum(v for n, v in chance.items() if n in rarities)
        if chance.get(NOTHING, 0) > 0.8: continue
        rank = 0 if wanted > 0.5 else 2 if sum(chance.values()) - wanted > 0.75 else 1
        out.append({"x": x + a, "y": y + b, "tall": (feet - b) / h, "rank": rank, "name": name if name != NOTHING else None,
                    "sure": wanted if rank == 0 else chance.get(name, 0.0), "box": (box[0] + x, box[1] + y, box[2] + x, box[3] + y)})
    hunt.update(animals=out, scanned=now)
    return out

def to_check(now, h):
    """Animals nobody looked at yet, best first: (x, y, height above the feet, rank)."""
    x, y = hunt["pos"]
    left = not_checked([(a["x"], a["y"], a["tall"], a["rank"], a["box"]) for a in hunt["animals"]], now, h)
    return sorted(left, key=lambda a: (a[3], np.hypot(a[0] - x, a[1] - y)))

def in_the_way(hsv):
    """True when another animal stands nearer and right beside the crosshair: it could walk into the bullet."""
    animal, side = animal_here(hsv), 0.022 * hsv.shape[0]
    return animal is not None and any(a is not animal and a[2] > animal[2] and a[3][0] < side and a[3][2] > -side and a[3][1] < 0.06 * hsv.shape[0] for a in see_animals(hsv))

def scope_move(dx, dy):
    """Start a smooth glide by this many real screen pixels."""
    if not hunt["glide"]: hunt["speed"] = 0.0
    hunt["glide"] = [dx, dy]
    # Remember where the sign is now, to check afterwards how far the view really moved.
    hunt["from"] = (hunt["side"], hunt["sign"]) if hunt["shown"] >= 1 else None
    hunt["sent"] = [0.0, 0.0]

def look_target():
    """Next place to look, measured from the sign in view heights (right, down)."""
    n = hunt["look"]
    top, bottom = (hunt["floor"][2], hunt["floor"][3]) if hunt["floor"] else (0.08, 0.30)
    exact = is_exact(hunt["want"])
    known = [] if exact else aim.data["met"]
    sides = look_sides[:3] if exact else look_sides     # one look already shows most of the floor
    if n % 3 == 2 and len(known) >= 5:           # every third look: where animals were met before
        x, y = random.choice(known)
    else:
        n -= n // 3 if len(known) >= 5 else 0
        x = sides[n % len(sides)]
        # Animals are taller than the floor strip they stand on, so aim above their feet.
        y = top + (bottom - top) * look_depths[n // len(sides) % len(look_depths)] - 0.035
    return x, float(np.clip(y, 0.04, 0.16))

def save_shot_picture(hsv, text):
    """Keep the last 20 shots, to check later what was hit."""
    folder = os.path.join(HERE, "debug")
    os.makedirs(folder, exist_ok=True)
    img = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    cv2.putText(img, text, (20, img.shape[0] - 20), 0, 0.6, (0, 255, 255), 2)
    cv2.imwrite(os.path.join(folder, f"fired_{skips['shots'] % 20:02d}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    skips["shots"] += 1

def save_aim_picture(hsv, now, text):
    """Keep the last 30 small pictures of the hunt, so bad aiming can be looked at later."""
    if now - hunt["pic"] < 1.0: return
    hunt["pic"] = now
    folder = os.path.join(HERE, "debug")
    os.makedirs(folder, exist_ok=True)
    img = cv2.cvtColor(cv2.resize(hsv, (960, hsv.shape[0] * 960 // hsv.shape[1])), cv2.COLOR_HSV2BGR)
    cv2.putText(img, text, (10, img.shape[0] - 10), 0, 0.45, (0, 255, 255), 1)
    cv2.imwrite(os.path.join(folder, f"aim_{skips['pics'] % 30:02d}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 70])
    skips["pics"] += 1

def glide_step(height):
    """A few small mouse steps of the glide: easing in, quick, easing to a stop.

    Several steps per look keep it smooth but get there before the animal walks off."""
    for k in range(5):
        dx, dy = hunt["glide"]
        left = (dx*dx + dy*dy) ** 0.5
        hunt["speed"] = min(hunt["speed"] + 0.006 * height, 0.025 * height)
        step = min(left, max(4.0, min(left * 0.25, hunt["speed"])))
        mx, my = [round(v * step / max(left, 1e-6) / hunt["gain"]) for v in (dx, dy)]
        if not (mx or my):
            hunt["glide"] = None
            return False
        if k: time.sleep(0.004)
        hid_move(mx, my)
        hunt["sent"][0] += mx; hunt["sent"][1] += my
        mx, my = mx * hunt["gain"], my * hunt["gain"]
        if hunt["side"] is not None: hunt["side"] -= mx / height
        hunt["pos"][0] += mx; hunt["pos"][1] += my
        if hunt["sign"] is not None: hunt["sign"] -= my / height
        hunt["glide"] = [dx - mx, dy - my]
    return True

reader = {"blind": False, "saved": False}   # blind: a whole trip went by with no name read

def save_unread(hsv):
    """Keep one picture of a banner that could not be read, to fix the reader with."""
    if reader["saved"]: return
    reader["saved"] = True
    os.makedirs(os.path.join(HERE, "debug"), exist_ok=True)
    cv2.imwrite(os.path.join(HERE, "debug", "world_unread.png"), cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR))

def travel_step(hsv, knob, worlds, now):
    """Ride W and S to the wanted world. Returns a phase, or None once there."""
    name = read_world(hsv)
    if name:
        hunt["world"] = name
        reader["blind"] = False
    here, order = hunt["world"], list(WORLD_SHAPES)
    if hunt["travel"] == "up":
        if knob is None or knob > 0.36:
            _hold_key("w"); hunt["since"] = now
            return "scope: going to best world"
        _hold_key(None)
        # A banner is easy to miss on the way up. Only turn back when the last name
        # read is past every ticked world, or no name was read at all.
        past = here is None or all(order.index(w) < order.index(here) for w in worlds)
        if not worlds or here in worlds or reader["blind"] or not past:
            # shortcut: Subzero may have no range wall, scope_step switches when it sees the sign
            hunt.update(travel="there" if here == "Subzero" else "top", knob=knob, since=now)
            return None
        if now - hunt["since"] < 0.8: return "scope: reading world name"
        if here is None: save_unread(hsv)
        hunt["travel"] = "down"
    if here in worlds:
        _hold_key(None)
        hunt.update(travel="there", knob=knob or 0.0, since=now)
        return None
    if hunt["travel"] == "lost" or (knob is not None and knob > 0.64):
        _hold_key(None)
        if here is None:                         # names cannot be read here: use the best world
            reader["blind"] = True
            hunt.update(travel="up", since=now)
            return "scope: can't read names, using best world"
        hunt["travel"] = "lost"                  # stay put, do not ride up and down forever
        return "ticked world not found, tick another"
    _hold_key("s")
    return "scope: looking for ticked world"

def wall_world(hsv, sign, worlds):
    """The world right in front of the range wall, told by its floor, or None. The Lucky Snipe button can cover
    the name, and then the last name read is a world passed on the way."""
    h, w = hsv.shape[:2]
    floor = hsv[int(h*(sign+0.12)):int(h*(sign+0.21)):3, int(w*0.32):int(w*0.68):3]
    order = list(WORLD_SHAPES)
    first = order.index(hunt["world"]) if hunt["world"] else 0         # it can only be this one or a later one
    best = (0.35, None)
    for world in order[first:]:
        look = floor_look(world)
        if look is None or worlds and world not in worlds: continue
        exact = matches_look(floor[..., 0], floor[..., 1], look).mean()
        close = matches_look(floor[..., 0], floor[..., 1], (look[0], look[1], look[2], 255)).mean()    # stronger colour near the wall
        part = float(exact + 0.7 * (close - exact))
        if part > best[0] + (0.2 if best[1] else 0.0): best = (part, world)       # alike: the earlier one, that is what was read
    return best[1]

def settle_world(hsv, worlds):
    """At the range wall: find out which world this is, and remember the best one. Range never shrinks."""
    order, best = list(WORLD_SHAPES), aim.data["best"]
    name = wall_world(hsv, hunt["sign"], worlds) if hunt["shown"] and hunt["sign"] is not None else None
    if name is None and not worlds and best and order.index(best) > (order.index(hunt["world"]) if hunt["world"] else -1): name = best
    if name and name != hunt["world"]: hunt.update(world=name, floor=None, targets=[], checked=[])
    if not worlds and hunt["world"] and hunt["world"] != best and hunt["settled"] >= 3:
        aim.data["best"] = hunt["world"]

wall_gap = 0.075                                 # the floor in reach starts at least this far below the MAX RANGE sign
edge = {"of": None, "at": 0.0}

def wall_edge(hsv):
    """How far down (0 to 1) the Alien Planet floor behind the range wall reaches, or 0 when none is seen.
    The wall is red glass: the floor seen through it is a bit more pink (hue 147 instead of 142)."""
    if edge["of"] is not hsv:
        found = 0.0
        if hunt["want"] == "Alien Planet":
            first, last = (hunt["sign"] + 0.02, hunt["sign"] + 0.14) if hunt["sign"] is not None else (0.36, 0.66)
            for i, (hue, sat, _) in enumerate(floor_rows(hsv, first, last)):
                if 146 <= hue <= 152 and sat > 195: found = first + 0.01 * (i + 1)
        edge.update(of=hsv, at=found)
    return edge["at"]

def feet_ok(hsv, x, feet):
    """True when something at x with its feet at this height (0 to 1) stands on the wanted floor."""
    look = floor_look(hunt["want"])
    if not is_exact(hunt["want"]):
        floor = hunt["floor"]
        if floor is None or hunt["travel"] == "top" and hunt["sign"] is None: return False
        base = hunt["sign"] if hunt["travel"] == "top" else 0.0
        if not base + floor[2] < feet < base + floor[3]: return False
        if look is None: return True
    elif hunt["travel"] == "top" and feet < max((hunt["sign"] or -1) + wall_gap, wall_edge(hsv) + 0.005): return False
    # Seen from the side the floors are slanted, so check the floor right beside the feet.
    for patch in floor_beside(hsv, x, feet):
        good = matches_look(patch[:, 0], patch[:, 1], look).mean()
        bad = max([matches_look(patch[:, 0], patch[:, 1], w).mean() for w in aim.data["wrong"].get(hunt["want"], [])], default=0.0)
        if good > 0.4 and good > bad + 0.1: return True
    return False

def floor_beside(hsv, x, feet):
    """The floor left and right of the feet, as lists of pixels."""
    h, w = hsv.shape[:2]
    y0, y1 = int(h * (feet - 0.005)), int(h * (feet + 0.02))
    sides = [hsv[y0:y1, int(max(0, x + w*a)):int(max(0, x + w*b))].reshape(-1, 3) for a, b in ((-0.06, -0.02), (0.02, 0.06))]
    return [p for p in sides if len(p)]

def floor_world(hsv, x, feet):
    """Name of the world whose floor is beside these feet, or None when it looks like none we know."""
    best, order = (0.4, None), list(WORLD_SHAPES)
    for world in sorted(set(FLOOR_LOOKS) | set(aim.data["floors"]), key=order.index):
        # Some floors far apart look the same, so only the world being hunted in and those beside it can be meant.
        if hunt["want"] and abs(order.index(world) - order.index(hunt["want"])) > 2: continue
        for patch in floor_beside(hsv, x, feet):
            best = max(best, (float(matches_look(patch[:, 0], patch[:, 1], floor_look(world)).mean()), world), key=lambda b: b[0])
    return best[1]

def aim_report(hsv):
    """What the bot thinks of the spot under the crosshair, in words."""
    want = hunt["want"]
    if want is None: return "world not read yet"
    if floor_look(want) is None: return f"hunting {want}, floor not taught yet"
    feet, x = find_feet(hsv) or 0.5, hsv.shape[1] / 2
    here = floor_world(hsv, x, feet)
    if feet_ok(hsv, x, feet): return f"{want}: would shoot"
    return f"{here or 'unknown floor or too far'}: would NOT shoot (hunting {want})"

def find_feet(hsv, sure=False):
    """Where the animal under the crosshair ends and bare floor starts (0 to 1), or None.

    Works on animals standing still. Needs 3% of floor in a row, so gaps between legs do not count.
    sure: None as well when the "floor" may be another animal of the same colour right beside it."""
    h, w = hsv.shape[:2]
    clear, doubt, look = 0, 0, floor_look(hunt["want"])
    for y in np.arange(0.50, 0.72, 0.01):
        rows = hsv[int(h*y):int(h*(y+0.01)), int(w*0.43):int(w*0.57)].astype(int)
        n = rows.shape[1]
        under = rows[:, int(n*0.42):int(n*0.58)]
        same = []
        for a, b in ((0.0, 0.22), (0.78, 1.0)):
            floor = np.median(rows[:, int(n*a):int(n*b)].reshape(-1, 3), axis=0)
            hue = np.abs((under[..., 0] - floor[0] + 90) % 180 - 90)
            if ((hue <= 9) & (np.abs(under[..., 1] - floor[1]) <= 50)).mean() > 0.6: same.append(floor)
        clear = clear + 1 if same else 0
        good = look is None or any(matches_look(f[0], f[1], look) for f in same)
        doubt = doubt + (not good) if same else 0
        if clear == 3: return None if sure and doubt >= 2 else y - 0.02
    return None

def update_floor(hsv, worlds):
    """Take a new floor reading. Keeps the last good one when an animal blocks the view."""
    if hunt["travel"] == "top" and hunt["sign"] is None: return
    if is_exact(hunt["want"]):                   # where it is in the view, only used to aim the next look
        small = cv2.resize(hsv, (480, hsv.shape[0] * 480 // hsv.shape[1]), interpolation=cv2.INTER_NEAREST)
        h = small.shape[0]
        ground = matches_look(small[..., 0], small[..., 1], floor_look(hunt["want"])) & (small[..., 2] > 150)
        first = int(h * ((hunt["sign"] or 0.35) + 0.05))      # the walls above can have the same colour
        rows = first + np.flatnonzero(ground[first:int(h*0.9), 240 - int(h*0.4):240 + int(h*0.4)].mean(axis=1) > 0.25)
        if len(rows) > 0.03 * h:
            base = hunt["sign"] or 0.0
            hunt.update(floor=(0.0, 0.0, rows[0] / h - base, rows[-1] / h - base), empty=0)
        else: hunt["empty"] += 1
        return
    floor = find_floor(hsv, None if hunt["travel"] == "there" else hunt["sign"])
    world = hunt["want"]
    if floor is not None and right_look(floor, world): hunt["floor"] = floor

def above_nearer(hsv, animal):
    """True when the purple floor of the world before Subzero is under this animal: it stands there."""
    h, w = hsv.shape[:2]
    x0, _, x1, y1 = animal[3]
    under = hsv[int(h/2 + y1 - 0.01*h):int(h/2 + y1 + 0.08*h), max(0, int(w/2 + x0)):max(0, int(w/2 + x1))]
    return under.size == 0 or float(matches_look(under[..., 0], under[..., 1], floor_look("Alien Planet")).mean()) > 0.1

def flies_over(hsv):
    """Subzero is the last world, nothing is behind it: when the first floor below the crosshair is its ice,
    the animal is in it, also when it flies or is too dark to tell from the back wall. Returns where that floor starts."""
    h, w = hsv.shape[:2]
    rows = hsv[h//2:int(0.7*h), int(0.475*w):int(0.525*w)]
    ice = matches_look(rows[..., 0], rows[..., 1], (97, 109, 30, 190)) & (rows[..., 2] > 180)     # stronger blue far away
    near = matches_look(rows[..., 0], rows[..., 1], floor_look("Alien Planet")) & (rows[..., 2] > 90)
    full, step = ice.mean(axis=1) > 0.7, max(3, int(0.02 * h))
    for y in range(0, int(0.14 * h)):
        if near[y].mean() > 0.3: return None
        if full[y:y+step].all(): return 0.5 + y / h if near[y:y+int(0.06*h)].mean() < 0.2 else None
    return None

def why_not(hsv):
    """Why the animal under the crosshair must not be shot, or None when it is good."""
    if is_exact(hunt["want"]):
        # An animal behind the wall right above one in reach looks like one tall animal, so know where the wall is.
        if hunt["want"] != "Subzero" and hunt["travel"] == "top" and hunt["sign"] is None and hunt["last"] - hunt["since"] < 3: return "range sign not found"
        animal = animal_here(hsv)
        if animal and stands_here(hsv, animal): feet = 0.5 + animal[2] / hsv.shape[0]
        else:
            if animal and hunt["want"] == "Subzero" and hunt["travel"] == "there" and not above_nearer(hsv, animal): return None     # its feet are hidden
            over = flies_over(hsv) if hunt["want"] == "Subzero" else None
            if over and (hunt["travel"] == "there" or over > max((hunt["sign"] or -1) + wall_gap, wall_edge(hsv)) + 0.03): return None
            animal, feet = None, find_feet(hsv, sure=True)
            if feet is None: return "wrong floor colour" if find_feet(hsv) else "feet not found"
        if hunt["travel"] == "top" and feet < max((hunt["sign"] or -1) + wall_gap, wall_edge(hsv) + 0.005): return "behind the range wall"
        return None if animal or feet_ok(hsv, hsv.shape[1] / 2, feet) else f"not on {hunt['want']} floor in reach"
    if hunt["floor"] is None: return "floor not found"
    if hunt["travel"] == "top" and hunt["sign"] is None: return "range sign not found"
    feet = find_feet(hsv, sure=True)
    if feet is None: return "wrong floor colour" if find_feet(hsv) else "feet not found"
    base = hunt["sign"] if hunt["travel"] == "top" else 0.0
    if feet <= base + hunt["floor"][2]: return "behind the range wall"
    if feet >= base + hunt["floor"][3]: return "in a nearer world"
    return None if feet_ok(hsv, hsv.shape[1] / 2, feet) else "wrong floor colour"

skips = {"n": 0, "pics": 0, "shots": 0}

def save_skip(hsv, name, why):
    """Keep the last few pictures of a ticked rarity that was passed over, with the reason."""
    folder = os.path.join(HERE, "debug")
    os.makedirs(folder, exist_ok=True)
    img = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    sign, floor = hunt["sign"], hunt["floor"]
    cv2.putText(img, f"{name}: {why}  sign {sign}  floor {floor}", (20, img.shape[0] - 20), 0, 0.6, (0, 255, 255), 2)
    cv2.imwrite(os.path.join(folder, f"skipped_{skips['n'] % 6}.png"), img)
    skips["n"] += 1

last_shot = {"at": 0.0, "world": None, "rarity": None, "floor": None}     # waiting to hear if it hit
panel_read = {"at": 0.0, "line": None}

def note_read(hsv, now, seen, rarities):
    """What the last label said, for the panel."""
    if seen in rarities:
        why = why_not(hsv)
        line = ("good", f"{seen}, {picked_chance(rarities)}% sure") if why is None else ("bad", f"{seen}: {why}")
    else: line = ("text", f"{seen}, not picked")
    panel_read.update(at=now, line=line)

def panel_lines(now):
    """Text for the panel over the game: (kind, text) lines."""
    tries = [hit for shots in aim.data["shots"].values() for *_, hit in shots]
    lines = [("head", f"Hunting in {hunt['want']}" if hunt["want"] else "Reading the world")]
    lines.append(panel_read["line"] if now - panel_read["at"] < 1.5 else ("dim", "Looking for animals"))
    if tries: lines.append(("dim", f"{sum(tries)} of last {len(tries)} shots hit"))
    if looks_memory.count(): lines.append(("dim", f"Knows {looks_memory.count()} animal looks"))
    return lines

def shot_floor(hsv):
    """Colour limits of the floor beside the animal being shot: hue low, high, saturation low, high."""
    feet = find_feet(hsv)
    sides = floor_beside(hsv, hsv.shape[1] / 2, feet) if feet else []
    if not sides: return None
    floor = np.concatenate(sides).astype(int)
    centre = np.argmax(np.bincount(floor[:, 0], minlength=180))
    a, b = np.percentile((floor[:, 0] - centre + 90) % 180 - 90, (15, 85))
    pale, strong = np.percentile(floor[:, 1], (15, 85))
    if b - a > 16 or strong - pale > 80: return None              # half animal, half floor
    return [int(centre + a), int(centre + b), int(pale), int(strong)]

def learn_shot(world, floor, hit):
    """The game shows dice after a hit and nothing after a miss, so every shot teaches the floor."""
    shots = aim.data["shots"].setdefault(world, [])
    shots.append([floor, bool(hit)])
    del shots[:-30]
    auto = aim.data["auto"]
    if world in aim.data["floors"]:
        if world in auto and [ok for _, ok in shots[-4:]] == [False] * 4:      # learned it wrong, start over
            del aim.data["floors"][world]; auto.remove(world); shots.clear()
    elif world not in exact_looks:
        good = [f for f, ok in shots if ok and f]
        if len(good) >= 3:
            first = good[0][0]
            near = [((f[0] - first + 90) % 180 - 90, (f[0] - first + 90) % 180 - 90 + f[1] - f[0], f[2], f[3]) for f in good]
            low, high, pale, strong = min(n[0] for n in near), max(n[1] for n in near), min(n[2] for n in near), max(n[3] for n in near)
            if high - low <= 24 and strong - pale <= 100:
                aim.data["floors"][world] = [int(first + low - 3) % 180, int(first + high + 3) % 180, max(0, pale - 12), min(255, strong + 12)]
                auto.append(world)
    aim.save()

def sky_end(hsv):
    """How far down the scope the sky reaches (0 to 1), or 0.0 when there is none in it."""
    h, w = hsv.shape[:2]
    small = cv2.resize(hsv, (480, h * 480 // w), interpolation=cv2.INTER_AREA)
    h = small.shape[0]
    sides = np.r_[240-int(h*0.35):240-int(h*0.25), 240+int(h*0.25):240+int(h*0.35)]      # beside the Lucky Snipe button
    rows = small[int(h*0.18):int(h*0.93)][:, sides]             # below the title
    blue = (rows[..., 0] >= 100) & (rows[..., 0] <= 113) & (rows[..., 1] > 150) & (rows[..., 2] > 170)
    found = np.flatnonzero(blue.mean(axis=1) > 0.35)
    if not len(found) or found[0] > 0.12 * h: return 0.0        # something blue lower down is not the sky
    gaps = np.flatnonzero(np.diff(found) > 0.12 * h)            # a cloud may lie in between
    return float(found[gaps[0] if len(gaps) else -1] / h + 0.18)

ice = {"of": None, "at": 0.0}

def ice_wall(hsv):
    """How far down (0 to 1) the dark blue back wall of Subzero ends, or 0 when it is not in view. No other world has it."""
    if ice["of"] is not hsv:
        h = hsv.shape[0] * 480 // hsv.shape[1]
        small = cv2.resize(hsv, (480, h), interpolation=cv2.INTER_NEAREST)
        sides = np.r_[240-int(h*0.35):240-int(h*0.2), 240+int(h*0.2):240+int(h*0.35)]
        rows = small[int(h*0.18):int(h*0.93)][:, sides]
        blue = (rows[..., 0] >= 108) & (rows[..., 0] <= 118) & (rows[..., 1] > 190) & (rows[..., 2] > 70) & (rows[..., 2] < 215)
        found = np.flatnonzero(blue.mean(axis=1) > 0.35)
        ice.update(of=hsv, at=float(found[-1] / h + 0.18) if len(found) else 0.0)
    return ice["at"]

def level_out(hsv):
    """Looking at the ground or the sky, whatever got the aim there: turn back to the animals. True when it had to."""
    if hunt["shown"] or hunt["hold"] or hunt["ups"] > 5: return False
    animal = animal_here(hsv)
    if animal and stands_here(hsv, animal): return False        # right on an animal of the wanted world: not lost
    h, end = hsv.shape[0], sky_end(hsv)
    # An animal can hide the sign for a moment, and close below the sign there is no sky either.
    if end == 0 and hunt["sign"] is not None and hunt["blind"] < 3: return False
    most, right = (0.32, 0.20) if hunt["travel"] == "top" else (0.60, 0.42)      # at the range wall the sky ends higher
    if hunt["want"] == "Subzero" and hunt["travel"] == "there":      # its wall is as blue as the sky
        end, most, right = ice_wall(hsv) or (0.95 if end else 0.0), 0.66, 0.56
    if 0 < end <= most:
        if hunt["lost"]: hunt["pos"][1] = (right - end) * h     # level again, count from here
        hunt.update(lost=False, ups=0)
        return False
    hunt["ups"] = hunt["ups"] + 1 if end == 0 else 0
    if hunt["ups"] > 5: down = 5 * 0.22                         # no blue sky here at all: go back, use the old way
    else: down = end - right if end else -0.22
    hunt.update(lost=hunt["ups"] <= 5, sign=None, side=None, floor=None, targets=[], checked=[], feet=None, look=0, blind=0, mode="point")
    scope_move(0.0, down * h)
    return True

def retarget(now, h):
    """On the way to an animal: follow it, or turn to one that looks more like a picked rarity."""
    gx, gy, rank = hunt["goal"]
    x, y = hunt["pos"]
    left = to_check(now, h)
    if left and left[0][3] == 0 and rank > 0: go_to(left[0])
    else:
        same = [a for a in left if abs(a[0] - gx) < 0.08 * h and abs(a[1] - gy) < 0.05 * h]
        if not same: return
        near = min(same, key=lambda a: abs(a[0] - gx) + abs(a[1] - gy))
        hunt["goal"] = (near[0], near[1], rank)
        if hunt["glide"]: hunt["glide"] = [near[0] - x, near[1] - y]

def go_to(target):
    x, y, hunt["feet"], rank = target[:4]
    hunt.update(tries=0, fresh=True, goal=(x, y, rank))
    scope_move(x - hunt["pos"][0], y - hunt["pos"][1])

def scope_step(hsv, rarities, now, worlds=()):
    """One look through the scope. Returns (phase, fired)."""
    knob = scope_range(hsv)
    arrived = hunt["travel"] in ("top", "there")
    if arrived and knob is not None and now - hunt["since"] < 0.5: hunt["knob"] = knob   # still settling
    moved_away = arrived and knob is not None and abs(knob - hunt["knob"]) > 0.05
    if now - hunt["last"] > 1.5 or moved_away: hunt.update(new_hunt())
    hunt["last"] = now
    if hunt["travel"] not in ("top", "there"):
        phase = travel_step(hsv, knob, worlds, now)
        if phase: return phase, False
    _hold_key(None)
    if keep_middle(): return "scope: mouse back to the middle", False
    h = hsv.shape[0]
    if hunt["travel"] == "top" and hunt["settled"] < 5:
        hunt["settled"] += hunt["shown"] > 0
        settle_world(hsv, worlds)
    name = read_world(hsv) if hunt["settled"] < 5 and arrived else None     # the banner can still be up
    if name and (not worlds or name in worlds): hunt["world"] = name
    hunt["want"] = (worlds[0] if len(worlds) == 1 else hunt["world"]) or hunt["want"]
    label = f"scope: checking {hunt['want'] or 'animals'}"
    if hunt["empty"] >= 6: label = f"scope: no {hunt['want']} floor in reach"

    sign = find_sign(hsv) if hunt["glide"] is None else None
    if sign and hunt["travel"] == "there" and knob is not None and knob <= 0.36:
        hunt.update(travel="top", floor=None)
    if sign:
        side, down = (sign[0] - 0.5) * hsv.shape[1] / h, sign[1]
        if hunt["from"] and hunt["from"][0] is not None and np.hypot(*hunt["sent"]) > 25:
            if aim.moved(((hunt["from"][0] - side) * h, (hunt["from"][1] - down) * h), hunt["sent"]) is None:
                hunt["shown"] = 0
        hunt.update(sign=down, side=side, shown=hunt["shown"] + 1, blind=0)
    elif hunt["glide"] is None: hunt["shown"] = 0
    if hunt["travel"] == "top" and hunt["sign"] is None and (not worlds or "Subzero" in worlds) and ice_wall(hsv):
        # The last world, and the Lucky Snipe button covers its name. It has no range wall when all of it is in reach.
        hunt.update(world="Subzero", want="Subzero", travel="there", floor=None, targets=[], checked=[])
    if hunt["glide"] is None: hunt["from"] = None
    ready = now >= hunt["skip"] and hunt["mode"] not in ("probe", "measure")
    seen = find_rarity(hsv, RARITY_SHAPES) if ready else None
    if seen: note_read(hsv, now, seen, rarities)
    if seen in rarities:
        if not hunt["hold"] or hunt["glide"]:    # stop here, even in the middle of a glide
            hunt.update(hold=hunt["hold"] or now, glide=None, wait=now + 0.03, seen=None, mode="visit", feet=0.0, tries=0)
            return f"locking on:{seen}", False
        if hunt["floor"] is None: update_floor(hsv, worlds)
        why = why_not(hsv) or (now - hunt["hold"] < 0.35 and in_the_way(hsv) and "another animal is in the way") or None
        if why is None and now >= hunt["wait"]:
            if hunt["seen"] == seen:
                hunt.update(seen=None, hold=0.0)
                hunt["shots"] += 1
                if hunt["sign"] is not None and hunt["side"] is not None: aim.met(-hunt["side"], 0.5 - hunt["sign"])
                if hunt["shots"] >= 3:           # shots are not landing, try another animal
                    hunt.update(shots=0, skip=now + 1.0, mode="look", targets=[], feet=None)
                last_shot.update(at=now, world=hunt["want"], rarity=seen, floor=shot_floor(hsv))
                hid_lclick()
                looks_memory.learn(hsv, seen)
                save_shot_picture(hsv, f"{time.strftime('%H:%M:%S')} {seen} want {hunt['want']} feet {find_feet(hsv)} sign {hunt['sign']}")
                return f"shoot:{seen}", True
            hunt["seen"] = seen
            return f"locking on:{seen}", False
        if now - hunt["hold"] < 1.0:             # stay with it, the view may clear up
            hunt["tries"] = 0
        else:
            save_skip(hsv, seen, why)
            hunt.update(hold=0.0, skip=now + 0.4, tries=9, seen=None, mode="visit")
            return f"skipped {seen}: {why}", False
    elif seen:
        hunt.update(hold=0.0, seen=None)
        # Not a wanted one: next animal. Only after arriving at one, never while still searching,
        # or a label that is always up would stop the search. The game shows a new label a bit late.
        if hunt["mode"] in ("visit", "follow") and hunt["glide"] is None and now >= hunt["came"] + 0.15 and hunt["tries"] < 9 and on_animal(hsv):
            if hunt["sign"] is not None and hunt["side"] is not None and why_not(hsv) is None:
                aim.met(-hunt["side"], 0.5 - hunt["sign"])
            looks_memory.learn(hsv, seen)
            mark_checked(now, 6.0, h)
            scan(hsv, now, rarities)
            hunt.update(mode="visit", tries=9, feet=None, goal=None, targets=to_check(now, h))
    elif hunt["hold"] and now - hunt["hold"] > 2.5:
        hunt.update(hold=0.0, seen=None)
    elif hunt["hold"] and ready and hunt["glide"] is None and now >= hunt["wait"] and animal_here(hsv) is None:
        # A picked one was right here and walked out from under the crosshair: go after it.
        near = min(see_animals(hsv), key=lambda a: abs(a[0]) + 2 * abs(a[1]), default=None)
        if near and abs(near[0]) < 0.14 * h and abs(near[1]) < 0.08 * h:
            scope_move(near[0], near[1])
            return "locking on: following it", False
    if ready and not hunt["hold"] and now - hunt["scanned"] > 0.12:
        scan(hsv, now, rarities)                 # the whole view, also on the way to an animal
        if hunt["mode"] == "visit" and hunt["goal"] and hunt["fresh"]: retarget(now, h)
    if hunt["glide"]:
        if glide_step(h): return label, False
        hunt["wait"] = now + 0.05
        if hunt["fresh"]: hunt.update(came=now, fresh=False)     # once per animal, not on every small follow
    if now < hunt["wait"]: return label, False
    if hunt["hold"] and seen in rarities and hunt["mode"] in ("point", "look", "spot"):
        hunt["mode"] = "visit"                   # a picked one is right here, do not look elsewhere
        return f"locking on:{seen}", False
    if hunt["mode"] in ("point", "look", "spot", "visit") and level_out(hsv): return "scope: looking back at the animals", False
    view, scale = scope_view(hsv)
    mode = hunt["mode"]
    if mode == "probe":
        # Nudge the aim and see how far the picture moves: works at any sensitivity.
        hunt.update(still=view, mode="measure", wait=now + 0.12)
        hid_move(hunt["probe"], 0)
    elif mode == "measure":
        window = cv2.createHanningWindow((scope_side, scope_side), cv2.CV_32F)
        (dx, _), sure = cv2.phaseCorrelate(np.float32(hunt["still"]), np.float32(view), window)
        moved = abs(dx) * scale
        if aim.data["gain"]:                     # known from before, only the position is needed
            hunt.update(gain=aim.data["gain"], pos=[aim.data["gain"] * hunt["probe"], 0.0], mode="point")
        elif moved > 6 and sure > 0.05:
            hunt.update(gain=moved / hunt["probe"], pos=[moved, 0.0], mode="point")
        elif hunt["probe"] < 200:
            hunt.update(probe=hunt["probe"] * 2, mode="probe")
        else:
            hunt.update(gain=1.0, mode="point")
    elif mode == "point":
        n = hunt["look"]
        hunt["blind"] += hunt["shown"] == 0
        if hunt["blind"] > 6: hunt.update(sign=None, side=None)       # looked right at it and it was not there
        if hunt["travel"] == "there":            # no wall here, look slightly down into the world
            x = look_sides[n % len(look_sides)] * h - hunt["pos"][0]
            y = (0.03, 0.07, 0.11)[n // len(look_sides) % 3] * h - hunt["pos"][1]
        elif hunt["sign"] is not None and hunt["side"] is not None:
            # The sign was off screen for a few looks: go back under it to be sure where it is.
            right, down = look_target() if hunt["blind"] < 4 else (0.0, 0.10)
            x, y = (hunt["side"] + right) * h, (hunt["sign"] + down - 0.5) * h
        else:                                    # sign not found yet, look around for it, up first
            x = (0.0, 0.15, -0.15, 0.0)[n % 4] * h - hunt["pos"][0]
            y = (0.0, -0.08, -0.16, 0.08)[n % 4] * h - hunt["pos"][1]
        save_aim_picture(hsv, now, f"look {n} sign {hunt['sign']} side {hunt['side']} floor {hunt['floor']} gain {hunt['gain']:.2f}")
        scope_move(float(np.clip(x, -0.7*h, 0.7*h)), float(np.clip(y, -0.25*h, 0.25*h)))
        hunt.update(look=hunt["look"] + 1, mode="look", feet=None)
    elif mode == "look":
        update_floor(hsv, worlds)
        hunt.update(still=view, mode="spot", wait=now + 0.10)
    elif mode == "spot":
        x, y = hunt["pos"]
        good = []
        for a, b, feet, wide, tall in moving_animals(hunt["still"], view, scale):
            if feet_ok(hsv, hsv.shape[1]/2 + a, 0.5 + feet/h):
                good.append((x + a, y + b, (feet - b) / h, 1))
        # What moved is an animal for sure, also when it is not told from the floor by its colours.
        seen_now = [(a["x"], a["y"], a["tall"], a["rank"], a["box"]) for a in scan(hsv, now, rarities)]
        boxes = [a["box"] for a in hunt["animals"]]
        good = seen_now + [g for g in good if not any(b[0] - 0.02*h < g[0] < b[2] + 0.02*h and b[1] - 0.02*h < g[1] < b[3] + 0.02*h for b in boxes)]
        fresh = sorted(not_checked(good, now, h), key=lambda a: (a[3], np.hypot(a[0] - x, a[1] - y)))
        hunt["stale"] = hunt["stale"] + 1 if good and not fresh else 0
        if hunt["stale"] >= 2:                   # all of them checked, twice in a row: do not trust that
            fresh = good
            hunt.update(checked=[], stale=0)
        hunt.update(targets=fresh, mode="visit", feet=None)
    if hunt["mode"] == "visit" and hunt["feet"] is not None and hunt["tries"] < 3:
        # Arrived but no label yet: it walked on, so see where it went and follow.
        hunt.update(still=view, mode="follow", wait=now + 0.06)
        return label, False
    if hunt["mode"] == "follow":
        hunt.update(mode="visit", tries=hunt["tries"] + 1)
        near = [t for t in moving_animals(hunt["still"], view, scale)
                if abs(t[0]) < 0.12*h and abs(t[1]) < 0.08*h
                and (hunt["hold"] or feet_ok(hsv, hsv.shape[1]/2 + t[0], 0.5 + t[2]/h))]
        if near:
            a, b, feet = near[0][:3]
            hunt["feet"] = (feet - b) / h
            if abs(a) + abs(b) > 0.01*h: scope_move(a, b)
            return label, False
        still = [a for a in scan(hsv, now, rarities) if a["box"][0] <= hunt["pos"][0] <= a["box"][2] and a["box"][1] <= hunt["pos"][1] <= a["box"][3]]
        if still and hunt["tries"] < 3 and now - hunt["came"] < 0.35: return label, False      # the label comes a bit late
        if still and hunt["tries"] >= 3: looks_memory.learn(hsv, NOTHING)
        hunt["tries"] = 9
        if still or on_animal(hsv): mark_checked(now, 5.0 if still else 1.5, h)      # nothing to read here, come back later
    if hunt["mode"] == "visit":
        if hunt["animals"] and now - hunt["scanned"] < 0.3: hunt["targets"] = to_check(now, h)     # where they are now
        if not hunt["targets"]: hunt.update(mode="point", goal=None)
        else: go_to(hunt["targets"].pop(0))
    return label, False

# ---------- reading the hatch ----------
GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789x$"           # the game font
GLYPH_WIDTH = [0.99, 0.8, 0.83, 0.86, 0.78, 0.77, 0.87, 0.84, 0.24, 0.66, 0.74, 0.7, 1.08, 0.88, 0.97, 0.77, 1.06, 0.78, 0.71, 0.95, 0.87, 1.01, 1.3, 0.93, 0.88, 0.81, 0.74, 0.48, 0.76, 0.74, 0.73, 0.66, 0.68, 0.72, 0.7, 0.69, 0.98, 0.5]
GLYPH_BITS = "AYADwAPAA8AH4AfgB+AP8A/wD/Af+B54Hng+fD/8P/x//n/+f/74H/AP8A/wD2AGf/D/+P/8//z//v/++D74Pvg++P75/vn++f74/vgf+B/4H/gf/////v/+//z/+H/wAfAH/A/+H/8//3//fg58APgA+AD4APgA+AD4APgA+AB8AH4Of/8//x//D/4H/AHwf4D/4P/w//j//P/+8H7wPvAf8B/wH/AP8A/wH/Af8B/wPvB+//7//P/4//D/4H+Af/7////////////++AD4APgA//D/+P/4//j/+P/w+AD4APgA//7//////////3/+f/7////////////++AD4APgA//D/+P/4//j/+P/w+AD4APgA+AD4APgA+AD4AHAAA/AH/B/+H/4//n/+fgx8APgA+ADw//D/8P/4//gf+A98D34PP/8//x//D/4H/APwcA7wD/gf+B/4H/gf+B/4H/gf+B////////////gf+B/4H/gf+B/4H/gf+B/wD3AOP/z//////////////////////////////////////////////////////////z/8AB4APwA/AD8APwA/AD8APwA/AD8APwA/AD8APwA/AD8wP3h///7//v/8f/g/8A/AcAz4Hvg/+D/4fvj++fz7+Pvw/+D/wP+A/4D/wP/g+/D7+Pn8+P74fvg/+D/4HnAMeAD4APgA+AD4APgA+AD4APgA+AD4APgA+AD4APgA+AD4APgA+AD//v///////3//YAbwD/AP+B/4H/w//D/8f/5//v//////9+/37/PP88/zj/GP8A/wD/AP8A/gD2AGcA7wD/gP/A/8D/4P/g//D/8P/4//z/fP8+/z//H/8f/w//D/8H/wP/A/8B/wH3AOA8AP8B/4P/w//H/+fD54Hvgf8A/wD/AP8A/wD/AP+A94Hnw+f/4//D/8H/gP8Afgf+D/+P/8//7//v/++D/4H/gf+B/4P/h///7//v/8//j/8PgA+AD4APgA+AD4AHAAB4AP4B/wP/A/+H/8fHx4PPA88BzwHvAe8B7wHvAc8Bz4PHh8f/4//z//H/8P7gfGf+D/8P/8//z//v/++D/4H/gf+B/4P//+//7//P/8//z//Ph++D74Pvg/+B/4H3AMB+Af+D/8f/5//H58/Bj8AH4Af8B/+D/8H/4H/wD/AD9wH/g//n///n/+P/wf+Afg//////////9//gPAA8ADwAPAA8ADwAPAA8ADwAPAA8ADwAPAA8ADwAPAA8ADwAGAcA7wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/gf+B/4H3w+f/4//j/8H/gP8AfgYAbwD/AP8A/wH3geeB54Hjw8PDw8PB54HngeeA/wD/AP8AfgB+AH4APAA8ADwAGAQALhh+GH48fjx+PPc85zznPOd+537n/8P/w//D58Pnw+fB54HngeeBw4HDgcOAgwYAZwDvgf+B/8P3w+Pnw//B/4D/AP8AfgB+AP8A/wH/g//D58fD78P/gf+B9wDmAGMA7wD/gf+B/8P3w+fn4+fB98H/gP+A/wB/AH4APAA8ADwAPAA8ADwAPAA8ADwAPAf/7//v///////n/+APwA+AH4A/AD8AfgB8APwB+AH4A/AD4Af/7//////////3/+B+AP8B/4P/x//n/+fD78P/gf+B/4H/gf+B/4H/gf+B/8P3w+f/5//j/8H/gP8APgAD4A/wH/B/8f/z//f///////f/8c/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wB+B8Af8D/4f/x//H/+/H74Pvg++D74PiB+APwD/Af4D/A/4H/Af/7//////////3/+B+Af+D/8P/5//n5+fD44PwH+A/4D/AP8A/4D/gA/+B/4H/w///9//n/+P/wf+AfgHh4fHz8fPx8+Hz4fPh9+H34ffB98H/w///////////9//wAfAB8AHwAfAB8AHwAeH/4//j/+P/5//n/8fgB+AH/gf/h//P/+//5//xw/AD8AP3h///7//v/8f/w/8AfAAH4B/gf+D/4f/j/8P4B/AH4AfID/8P/8//7//v///D/8H/w/fn9//j/+P/wf+Afgf/7//////////3//AH4AfgD8APwB+AP4A/AH8AfgD8APwA+AH4AfgB+AH4AfAA8AB+AP8D/8P/x//n5+fD58Pn5+f/4//D/8f/5//vw/+D/4H/w//n9//n/+P/wf+AfgB+Af+D/8f/5//v5+/D/8P/w///9//3//P/8P/wA+AH4A/gH8P/x/+H/wf+B/wH4AMAx4Hvgf/D/+f/5/f/5//j/8H/gf+A/wD/Af+B/4P/x//n/+/n/+f/w/eB54HjAMA8ADwAPAA8Af+D/8f/58PPwAfgB/8D/8D/4A/wA/eB/+f3/+P/wP8APAA8ADwAPA"
glyph_shapes = np.unpackbits(np.frombuffer(base64.b64decode(GLYPH_BITS), np.uint8)).reshape(-1, 384).astype(np.float32)
glyph_shapes = (glyph_shapes - glyph_shapes.mean(1, keepdims=True)) / glyph_shapes.std(1, keepdims=True)

def read_text(hsv, box, tall, allowed=GLYPHS):
    """Letters with a black outline inside a box (left, top, right, bottom in parts of the view).

    tall = smallest and biggest letter height in parts of the view. Returns [(letter, score, x, y, height)]."""
    h, w = hsv.shape[:2]
    view = hsv[int(h*box[1]):int(h*box[3]), int(w*box[0]):int(w*box[2]), 2]
    k = 720 / h
    view = cv2.resize(view, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    n, labels, stats, centers = cv2.connectedComponentsWithStats((view > 105).astype(np.uint8), connectivity=4)
    parts = []
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if not tall[0]*720 <= bh <= tall[1]*720 or not 0.15 < bw/bh < 1.7 or area < 0.22*bw*bh: continue
        if x == 0 or y == 0 or x + bw == view.shape[1] or y + bh == view.shape[0]: continue
        parts.append(i)
    if not parts: return []
    slope = 0.0
    if len(parts) > 2:                           # the text wobbles, so level it first
        c = centers[parts]
        dx, dy = c[:, None, 0] - c[None, :, 0], c[:, None, 1] - c[None, :, 1]
        far = dx > 0.04 * 720
        if far.any(): slope = float(np.clip(np.median(dy[far] / dx[far]), -0.25, 0.25))
    keep = [GLYPHS.index(a) for a in allowed]
    out = []
    for i in parts:
        x, y, bw, bh, _ = stats[i]
        m = (labels[y:y+bh, x:x+bw] == i).astype(np.uint8) * 255
        if abs(slope) > 0.02:
            pad = cv2.copyMakeBorder(m, 6, 6, 6, 6, cv2.BORDER_CONSTANT)
            turn = cv2.getRotationMatrix2D((pad.shape[1]/2, pad.shape[0]/2), float(np.degrees(np.arctan(slope))), 1)
            m = cv2.warpAffine(pad, turn, pad.shape[::-1])
            ys, xs = np.nonzero(m > 127)
            if len(ys) < 10: continue
            m = m[ys.min():ys.max()+1, xs.min():xs.max()+1]
        ratio = m.shape[1] / m.shape[0]
        a = (cv2.resize(m, (16, 24), interpolation=cv2.INTER_AREA) > 127).astype(np.float32).ravel()
        if a.std() == 0: continue
        score = glyph_shapes[keep] @ ((a - a.mean()) / a.std()) / 384
        score = score - 0.5 * np.abs(np.log(ratio / np.array(GLYPH_WIDTH)[keep]))
        best = int(score.argmax())
        if score[best] > 0.62: out.append((allowed[best], float(score[best]), x + bw/2, y + bh/2, bh))
    return sorted(out, key=lambda p: p[2])

def dice_product(n):
    """True for a number that dice showing 2 to 6 can make."""
    for f in (2, 3, 5):
        while n % f == 0: n //= f
    return n == 1

def read_luck(hsv):
    """The number after "Luck x" while the dice roll, or None."""
    text = read_text(hsv, (0.22, 0.07, 0.80, 0.26), (0.03, 0.12), "0123456789x")
    at = [i for i, p in enumerate(text) if p[0] == "x"]
    for i in reversed(at):
        digits, last = "", text[i]
        for p in text[i+1:]:
            if p[0] == "x" or p[2] - last[2] > 1.6 * p[4] or abs(p[3] - last[3]) > 0.7 * p[4] or not 0.7 < p[4] / max(1, last[4]) < (2.2 if last is text[i] else 1.4): break
            digits += p[0]; last = p
        if digits and digits[0] != "0" and len(digits) < 8 and dice_product(int(digits)): return int(digits)
    return None

SIZES = {"NORMAL": 1, "BIG": 2, "LARGE": 3, "HUGE": 5, "MASSIVE": 10, "GIGANTIC": 20, "COLOSSAL": 30}
MUTATIONS = {"": 0, "SILVER": 1.5, "GOLD": 3, "RUBY": 5, "RAINBOW": 10}      # money: base x (size + mutation)
# What the animals of a world earn, times the world's base. Worlds have 8 animals, Subzero 12.
# shortcut: the last 4 go on in the same steps, correct them when a guide or a hatch shows the real money
SLOTS = (1, 1.5, 2.5, 4, 6, 10, 15, 25, 40, 60, 100, 150)
WORLD_MONEY = {"Snow": 11e3, "Swamp": 69e3, "Ocean": .44e6, "Deep Sea": 2.8e6, "Dino": 18e6, "Circus": .12e9,
               "Spooky": .74e9, "Volcano": 4.8e9, "Sakura": 30e9, "Robot City": .19e12, "Kingdom": 1.2e12,
               "Myth": 8e12, "Alien Planet": 51e12, "Subzero": 330e12}
ANIMALS = {    # weakest first, with rarity
    "Snow": "WALRUS Uncommon, SNOWMAN Rare, POLAR BEAR Rare, MAMMOTH Epic, SABERTOOTH Epic, WENDIGO Legendary, GLACIER BEAR Legendary, YETI Mythic",
    "Swamp": "TROLL Rare, ANACONDA Rare, CROCODILE Epic, PLAGUE DOCTOR Epic, WITCH Legendary, SWAMP THING Legendary, BASILISK Mythic, BONE CENTIPEDE Mythic",
    "Ocean": "DOLPHIN Rare, ORCA Epic, WHALE Epic, CORAL WHALE Legendary, SEA SERPENT Legendary, STAR JELLY Mythic, GHOST PIRATE Mythic, WORLD SERPENT Secret",
    "Deep Sea": "PUFFERFISH Epic, ANGLERFISH Epic, SHARK Legendary, NARWHAL Legendary, SEA KING Mythic, VOID ANGLER Mythic, KRAKEN Secret, LEVIATHAN Secret",
    "Dino": "RAPTOR Epic, TRICERATOPS Legendary, STEGOSAURUS Legendary, STEGO FORTRESS Mythic, BONE CHIEF Mythic, PTERODACTYL Secret, TREX Secret, BRACHIOSAURUS Ancient",
    "Circus": "JACKINTHEBOX Legendary, CIRCUS SEAL Legendary, BOXER KANGAROO Mythic, JESTER MONKEY Mythic, STRONGMAN GORILLA Secret, CLOWN LION Secret, PUPPET MASTER Ancient, BALLOON HYDRA Ancient",
    "Spooky": "SKELETON HORSE Legendary, WEREWOLF Mythic, SKELETON KING Mythic, HEADLESS HORSEMAN Secret, SPIDER QUEEN Secret, BONE DRAGON Ancient, VAMPIRE Divine, NIGHTMARE Divine",
    "Volcano": "LAVA BULL Mythic, VOLCANO TURTLE Mythic, LAVA TITAN Secret, FIRE DEMON Secret, DEMON BULL Ancient, HELLHOUND Ancient, MAGMA DRAGON Divine, DEMON KING Divine",
    "Sakura": "MOUNTAIN RAM Mythic, PAPER TIGER Secret, SAMURAI Secret, LUCKY CAT Ancient, HOARD DRAGON Ancient, KIRIN Divine, KITSUNE Divine, CLOUD DRAGON Ethereal",
    "Robot City": "UFO COW Secret, DRILL MOLE Secret, SAW MANTIS Ancient, ROCKET RHINO Ancient, MECHA GORILLA Divine, MECHA REX Divine, CLOCKWORK OWL Ethereal, LASER SHARK Ethereal",
    "Kingdom": "WAR BOAR Secret, FENRIR Ancient, UNICORN Ancient, WYVERN Divine, DRAGON Divine, CHICK EMPEROR Ethereal, DRAGON KNIGHT Ethereal, SHADOW DRAGON Cosmic",
    "Myth": "CENTAUR Ancient, GRIFFIN Ancient, MINOTAUR Divine, CERBERUS Divine, HYDRA Ethereal, PEGASUS Ethereal, THREEHEADED DRAGON Cosmic, THUNDER DRAGON Cosmic",
    "Alien Planet": "FLOAT BEAST Ancient, ALIEN HOUND Divine, HAMMER RAPTOR Divine, SIXARM APE Ethereal, NEBULA RAY Ethereal, ACID REX Cosmic, PLASMA DRAGON Cosmic, ANTENNA ELK Eternal",
    "Subzero": "FROST BAT Divine, CRYSTAL SCORPION Divine, FROST WOLF Ethereal, GLACIER BEHEMOTH Ethereal, GLACIER RHINO Cosmic, FROST SABERTOOTH Cosmic, FROST STALLION Eternal, BLIZZARD DRAGON Eternal, "
               "ICE SHARK Ascended, ICE WYRM Ascended, MAMMOTH TITAN Infinite, FROST HYDRA Infinite",
}
animal_list = [(name.rsplit(" ", 1)[0].replace(" ", ""), world, i, name.rsplit(" ", 1)[1])
               for world, names in ANIMALS.items() for i, name in enumerate(names.split(", "))]

spoken = {name.rsplit(" ", 1)[0].replace(" ", ""): name.rsplit(" ", 1)[0].title() for names in ANIMALS.values() for name in names.split(", ")}

def alike(a, b): return difflib.SequenceMatcher(None, a, b).ratio()

def base_of(animal):
    """What this animal earns a second at normal size without a type."""
    seen = aim.data["worth"].get(animal)
    return seen or next(WORLD_MONEY[world] * SLOTS[i] for name, world, i, _ in animal_list if name == animal)

def read_money(hsv):
    """What the reveal's money text can mean, as a list of amounts. The small letters after Q and S are not read."""
    text = read_text(hsv, (0.3, 0.66, 0.7, 0.80), (0.02, 0.07))
    start = next((i for i, p in enumerate(text) if p[0] == "$"), None)
    if start is None: return []
    digits, point = "", None
    for i in range(start + 1, len(text)):
        letter, _, x, _, tall = text[i]
        if not letter.isdigit():
            units = {"K": [1e3], "M": [1e6], "B": [1e9], "T": [1e12], "Q": [1e15, 1e18], "S": [1e21, 1e24]}.get(letter, [])
            return [int(digits) / 10 ** (len(digits) - point if point else 0) * u for u in units] if digits else []
        if digits and x - text[i-1][2] > 0.93 * tall: point = len(digits)      # the wider gap has the dot in it
        digits += letter
    return []

def read_hatch(hsv):
    """(size, mutation, animal, world) from the reveal screen. Each is None when not readable."""
    letters = GLYPHS[:26]
    word = "".join(p[0] for p in read_text(hsv, (0.2, 0.78, 0.8, 0.935), (0.03, 0.09), letters))
    size = max(SIZES, key=lambda s: alike(word, s)) if word else None
    if word and alike(word, size) < 0.7: size = None
    name = "".join(p[0] for p in read_text(hsv, (0.05, 0.08, 0.95, 0.262), (0.035, 0.09), letters))
    if len(name) < 3: return size, None, None, None
    best = max(((alike(name, m + a), m, a, world) for a, world, *_ in animal_list for m in MUTATIONS))
    if best[0] < 0.8: return size, None, None, None
    if size is None:
        # Normal ones have no word, but neither do big ones until it pops up a second later. The money tells.
        for amount in read_money(hsv):
            size = size or next((s for s in SIZES if abs(amount / (base_of(best[2]) * (SIZES[s] + MUTATIONS[best[1]])) - 1) < 0.015), None)
    return size, best[1], best[2], best[3]

# Chance of at least this size, and of each mutation, without luck. Both grow with a power of the luck,
# worked out from about 60 filmed hatches.
size_odds = dict(zip(SIZES, (1, 1/4, 1/10, 1/35, 1/180, 1/950, 1/3140)))
mutation_odds = dict(zip(MUTATIONS, (1, 1/10, 1/22, 1/30, 1/40)))

filmed = [(int(luck), list(SIZES)[int(got[0])], list(MUTATIONS)[int(got[1])]) for luck, got in (x.split(":") for x in (
    "72:21 96:40 128:00 144:14 240:10 288:10 300:30 432:00 576:00 576:31 600:10 600:22 600:21 864:20 "
    "900:02 900:20 1440:30 1500:20 1800:00 1920:31 2160:00 2160:20 2304:53 2916:24 3600:20 4800:20 "
    "5400:20 5400:24 5400:50 5760:20 5832:00 8640:42 9600:33 10368:00 10368:31 11520:20 13824:54 "
    "17280:20 17280:30 18000:02 19200:31 20736:53 24000:50 25920:64 27648:42 28800:54 31104:54 46080:53 "
    "57600:50 64800:60 69984:34 76800:30 81000:30 92160:43 93312:41 96000:30 96000:31 108000:30 "
    "108000:33 108000:41 194400:63 216000:52 233280:64 233280:64 ").split())]      # luck:size,mutation of hatches seen in videos and guides

def chances(odds, luck, power, spread, own, others):
    """{name: chance}: hatches at about the same luck, the player's own counting most, and a bit of the plain odds.

    Videos mostly show off the big ones, so a filmed hatch counts less the more it pays."""
    names = list(odds)
    least = np.minimum(1.0, np.array(list(odds.values())) * luck ** power)
    least[0] = 1.0
    total = 4 * (least - np.append(least[1:], 0.0)) + 0.15
    for at, got, counts in others + [(*o, 4.0) for o in own]:
        total[names.index(got)] += counts * np.exp(-0.5 * (np.log(at / luck) / spread) ** 2)
    return dict(zip(names, total / total.sum()))

def estimate(luck, world, rarity):
    """(size chances, mutation chances, what each animal it could be earns at size 1)."""
    past = aim.data["hatches"]
    sizes = chances(size_odds, luck, 0.15, 1.2, [(at, z) for at, z, _ in past if z], [(at, z, (SIZES[z] + MUTATIONS[m]) ** -0.5) for at, z, m in filmed])
    kinds = chances(mutation_odds, luck, 0.15, 3.0, [(at, m) for at, _, m in past], [(at, m, (SIZES[z] + MUTATIONS[m]) ** -0.5) for at, z, m in filmed])
    worth = lambda place: [base_of(name) for name, w, _, rare in animal_list if w == place and rare == rarity]
    # A world without this rarity was read wrong: then it is the best one.
    return sizes, kinds, worth(world) or worth(aim.data["best"])

def money(n):
    for unit, name in ((1e24, "Sp"), (1e21, "Sx"), (1e18, "Qi"), (1e15, "Qa"), (1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= unit:                            # three digits, cut off like the game does
            n = n / unit * (1 + 1e-9)
            digits = 2 if n < 10 else 1 if n < 100 else 0
            return f"${int(n * 10**digits) / 10**digits:g}{name}"
    return f"${n:.0f}"

hatch = {"at": 0.0, "world": None, "rarity": None, "floor": None, "luck": 0, "last": 0, "names": [], "taught": False, "by_bot": True,
         "lines": [("head", "Hatch estimate"), ("dim", "Shows after the next hit")]}

def hatch_start(now):
    hatch.update(at=now, world=last_shot["world"], rarity=last_shot["rarity"], floor=last_shot["floor"],
                 luck=0, last=0, names=[], taught=False, by_bot=True, lines=[("head", "Hit! Rolling the dice")])

def hatch_step(hsv, now):
    """One look at the dice or the reveal."""
    hatch["at"] = now
    luck = read_luck(hsv)
    if luck:
        if luck == hatch["last"] and luck > hatch["luck"]:       # seen twice, so not in the middle of a change
            hatch["luck"] = luck
            sizes, kinds, worth = estimate(luck, hatch["world"], hatch["rarity"])
            hatch["lines"] = [("head", f"Luck x{luck:,}")]
            best = sorted(sizes, key=lambda z: -sizes[z])[:3]
            for size in [z for z in SIZES if z in best]:
                # Money of this size without a mutation. Two animals can share a rarity, so name both amounts.
                pay = " or ".join(money(base * SIZES[size]) for base in worth[:2])
                hatch["lines"].append(("good" if size == best[0] else "text", f"{size.capitalize()} {sizes[size]:.0%}" + (f": {pay}" if pay else "")))
            rest = [z for z in SIZES if z not in best]
            hatch["lines"].append(("dim", ", ".join(f"{z.capitalize()} {sizes[z]:.0%}" for z in rest[:2])))
            hatch["lines"].append(("dim", ", ".join(f"{z.capitalize()} {sizes[z]:.0%}" for z in rest[2:])))
            hatch["lines"].append(("dim", f"{best[0].capitalize()} plain {kinds['']:.0%}, or with a type:"))
            for kind in list(kinds)[1:]:
                pay = " or ".join(money(base * (SIZES[best[0]] + MUTATIONS[kind])) for base in worth[:2])
                hatch["lines"].append(("text", f"{kind.capitalize()} {kinds[kind]:.0%}" + (f": {pay}" if pay else "")))
            hatch["lines"].append(("dim", f"Trained on {len(aim.data['hatches'])} of your hatches"))
        hatch["last"] = luck
        return
    size, kind, animal, world = read_hatch(hsv)
    if animal:
        read = (SIZES.get(size, 0), size, kind, animal, world)
        # Read twice the same. The game counts the size up, so a bigger one replaces what was learned a moment ago.
        old = hatch["taught"]
        if size and hatch["names"][-1:] == [read] and (not old or read[0] >= old[0]):
            if world == "Subzero":               # new world, its money is partly worked out: take what the game shows
                real = [m / (SIZES[size] + MUTATIONS[kind]) for m in read_money(hsv)]
                real = [m for m in real if 0.02 < abs(m / base_of(animal) - 1) and 0.3 < m / base_of(animal) < 3.3]
                if real: aim.data["worth"][animal] = real[0]; old = None
            if read != old: hatch_teach(*read[1:])
        hatch["names"].append(read)

def hatch_teach(size, kind, animal, world):
    """Learn the odds from this hatch, and show on the panel what that changed."""
    if hatch["taught"] and hatch["luck"] > 1: aim.data["hatches"].pop(); aim.data["score"].pop()
    hatch["taught"] = (SIZES[size], size, kind, animal, world)
    worth = base_of(animal) * (SIZES[size] + MUTATIONS[kind])
    full = " ".join(x.capitalize() for x in (kind, "" if size == "NORMAL" else size) if x)
    hatch["lines"] = hatch["lines"][:1] + [("good", f"Got {full} {spoken[animal]}".replace("  ", " ")), ("text", f"{money(worth)}/s")]
    if hatch["luck"] <= 1: return
    before = estimate(hatch["luck"], None, None)
    top = size in sorted(before[0], key=lambda z: -before[0][z])[:3]
    aim.data["score"] = (aim.data["score"] + [[top, round(before[1][kind], 2)]])[-50:]
    aim.data["hatches"] = (aim.data["hatches"] + [[hatch["luck"], size, kind]])[-300:]
    after = estimate(hatch["luck"], None, None)
    hatch["lines"] += [("dim", f"Training, hatch {len(aim.data['hatches'])}:"),
                       ("good", f"{size.capitalize()} {before[0][size]:.1%} \u2192 {after[0][size]:.1%}"),
                       ("good", f"{kind.capitalize() or 'Plain'} {before[1][kind]:.1%} \u2192 {after[1][kind]:.1%}"),
                       ("dim", f"Size in my top 3: {sum(hit for hit, _ in aim.data['score'])} of last {len(aim.data['score'])}")]

def hatch_ready(prompt_since, now):
    """The name shows first, the size and money about a second later. Wait for them, but not forever."""
    return bool(hatch["taught"]) or now - prompt_since > 3.0

def hatch_done():
    """Learn from what came out: the odds, and whether the shot was in the right world."""
    want, names, hatch["world"] = hatch["world"], hatch["names"], None
    if not want: return
    if not names:
        if hatch["by_bot"]: learn_shot(want, hatch["floor"], True)
        return
    animal = collections.Counter(n[3] for n in names).most_common(1)[0][0]
    _, size, kind, _, world = max((n for n in names if n[3] == animal), key=lambda n: n[0])
    if size and hatch["taught"] != (SIZES[size], size, kind, animal, world): hatch_teach(size, kind, animal, world)
    floor = hatch["floor"]
    if world != want and floor and not is_exact(want):
        # The name says it was another world: never shoot on that floor again while hunting here.
        look = [(floor[0] - 3) % 180, (floor[1] + 3) % 180, max(0, floor[2] - 12), min(255, floor[3] + 12)]
        aim.data["wrong"][want] = (aim.data["wrong"].get(want, []) + [look])[-6:]
    if hatch["by_bot"]: learn_shot(world, floor, True)
    aim.save()

by_hand = {"rarity": None, "at": 0.0}            # what the player last had under the crosshair

def hand_look(hsv, now):
    """Auto Farm is off: watch the player's own shots. Returns the panel lines."""
    if scope_active(hsv):
        hunt["world"] = read_world(hsv) or hunt["world"]
        hunt["want"] = cfg["worlds"][0] if len(cfg["worlds"]) == 1 else hunt["world"]
        knob, sign = scope_range(hsv), find_sign(hsv)
        hunt.update(sign=sign[1] if sign else None, travel="top" if knob is not None and knob <= 0.36 else "there", pos=[0.0, 0.0], goal=None)
        scan(hsv, now, cfg["rarities"])
        seen = find_rarity(hsv, RARITY_SHAPES)
        if seen and by_hand["rarity"] == seen and now - by_hand["at"] < 0.4 and on_animal(hsv): looks_memory.learn(hsv, seen)
        if seen: by_hand.update(rarity=seen, at=now, world=floor_world(hsv, hsv.shape[1]/2, find_feet(hsv) or 0.5) or hunt["world"])
        return [("text", aim_report(hsv))] + hatch["lines"]
    if hatching(hsv) or find_continue_prompt(hsv):
        if not hatch["world"] and now - hatch["at"] > 3 and read_luck(hsv):
            fresh = now - by_hand["at"] < 8
            hatch_start(now)
            hatch.update(world=fresh and by_hand["world"] or "unknown", rarity=by_hand["rarity"] if fresh else None, floor=None, by_bot=False)
        if hatch["world"]: hatch_step(hsv, now)
    elif hatch["world"] and now - hatch["at"] > 1: hatch_done()
    return hatch["lines"]

def farm_worker():
    last_click_t = 0.0
    need_equip, paw_t, paw_tries = False, 0.0, 0
    walk_t, caught_t, shot_t, sell_t, sell_at = 0.0, 0.0, 0.0, 0.0, None
    walk_kind = "start"                          # where the next walk starts from
    prompt_t = menu_look = 0.0
    selling = {"want": False, "from": 0.0, "at": 0.0, "asked": 0.0, "done": 0.0}
    while not stop_flag.is_set():
        with state_lock:
            on, teach, state["teach"] = state["farm_on"], state["teach"], None
        if teach:
            focus_roblox_window()
            place = None
            for _ in range(50):                  # a still picture gives no new frame for a moment
                shot, ox, oy = grab_frame()
                if shot is not None:
                    place = (ox, oy, shot.shape[1], shot.shape[0])
                    break
                time.sleep(0.02)
            text = teach_floor(cv2.cvtColor(shot, cv2.COLOR_BGR2HSV), cfg["worlds"], teach == "good") if shot is not None else "teach: can't see Roblox"
            until = time.time() + 2.5
            while time.time() < until and not stop_flag.is_set():     # say it over the game too
                with state_lock:
                    state["farm_phase"] = text
                    if place: state["panel"] = (time.time(), place, [("head", text)])
                time.sleep(0.1)
            continue
        if not on:
            _hold_w(False); walk_t, walk_kind = 0.0, "start"
            selling.update(want=False, at=0.0, asked=0.0)
            with state_lock:
                state["farm_phase"] = "idle"
                state["focused"] = False
            if cfg["show_boxes"]:
                shot = None
                if roblox_showing(): shot, ox, oy = grab_frame()
                if shot is not None:
                    lines = hand_look(cv2.cvtColor(shot, cv2.COLOR_BGR2HSV), time.time())
                    place = (ox, oy, shot.shape[1], shot.shape[0])
                    with state_lock:
                        state["panel"] = (time.time(), place, lines)
                        if hunt["scanned"] > time.time() - 0.2: state["scope"] = (time.time(), place)
                elif find_roblox_hwnd():         # covered or no new frame: keep showing the last thing read
                    with state_lock: state["panel"] = (time.time(), *state["panel"][1:])
            time.sleep(0.1 if hatch["world"] or time.time() - state["scope"][0] < 1 else 0.25); continue
        focused = focus_roblox_window()
        with state_lock: state["focused"] = focused
        if not focused and not cfg.get("ignore_focus"):
            _hold_w(False); walk_t = 0.0
            with state_lock: state.update(farm_phase="waiting: Roblox not open", panel=(0.0, (0, 0, 0, 0), None))
            time.sleep(0.4); continue
        shot, ox, oy = grab_frame()
        if shot is None: time.sleep(0.008); continue
        hsv = cv2.cvtColor(shot, cv2.COLOR_BGR2HSV)
        h, w = hsv.shape[:2]
        with state_lock:
            state["last_shot"] = shot
            state["last_hsv"]  = hsv

        now = time.time()
        def click_at(xy, label):
            nonlocal last_click_t
            if now - last_click_t < 0.35 or on_top_bar(xy[0] + ox, xy[1] + oy): return False
            _hold_w(False)
            human_move((xy[0] + ox, xy[1] + oy))
            time.sleep(0.05)
            hid_lclick()
            with state_lock:
                state["clicks"] += 1
                state["farm_phase"] = label
            last_click_t = now
            return True

        if last_shot["world"]:
            hit = hatching(hsv)
            if hit: hatch_start(now)
            elif now - last_shot["at"] > 2.5: learn_shot(last_shot["world"], last_shot["floor"], False)
            if hit or now - last_shot["at"] > 2.5: last_shot["world"] = None
        prompt = cfg["sub_continue"] and find_continue_prompt(hsv)
        prompt_t = (prompt_t or now) if prompt else 0.0
        if hatch["world"]:
            if prompt or hatching(hsv): hatch_step(hsv, now)
            elif now - hatch["at"] > 3: hatch_done()     # continued by hand
        if cfg["show_boxes"]:
            with state_lock: state["panel"] = (now, (ox, oy, w, h), hatch["lines"])
        walk_from, walk_t = walk_t, 0.0
        if now - menu_look > 0.4 or selling["at"]:       # the Sell Animals window
            menu_look = now
            button, close = find_sell_all(hsv), find_window_close(hsv)
            if button or close:
                _hold_key(None)
                if not selling["at"]:
                    selling["at"] = now
                    if nav["kind"] == "sell": walk_arrived(nav["seen"] + 1 if nav["seen"] else now)
                    start_walk(None)
                if now - selling["at"] > 10: selling["want"] = False      # the clicks do nothing, close it
                if button and button[0] == "sure" and selling["want"]:
                    # Only the answer to our own click, never one the player opened.
                    if selling["asked"] and now - selling["asked"] < 5 and click_at(button[1], "sell all: sure"):
                        selling.update(asked=0.0, want=False, done=now)
                elif button and button[0] == "all" and selling["want"]:
                    if now - selling["asked"] > 1.5 and click_at(button[1], "sell all"): selling["asked"] = now
                elif close and now - max(selling["done"], selling["at"]) > 0.9:      # sold, or nothing to sell
                    selling["want"] = False
                    click_at(close, "closing sell window")
                    walk_kind = walk_kind or "stand"
                time.sleep(0.1); continue
            selling.update(at=0.0, asked=0.0)
        if cfg["sub_sell"] and now - caught_t < 30:      # only offered right after a catch
            if now - sell_t < 6:
                yes = find_yes_button(hsv)
                if yes:
                    if click_at(yes, "sell: yes"): sell_t, need_equip = 0.0, False
                    time.sleep(0.4); continue
            else:
                sell = find_sell_button(hsv)
                still = sell and sell_at and abs(sell[0]-sell_at[0]) + abs(sell[1]-sell_at[1]) < 40
                sell_at = sell
                if sell:
                    if still and click_at(sell, "sell: worse animal"): sell_t, sell_at = now, None
                    time.sleep(0.1); continue
        if prompt:
            _hold_w(False)
            if hatch["world"] and not hatch_ready(prompt_t, now): time.sleep(0.05); continue
            hatch_done()
            if click_at((w//2, h//2), "continue"): need_equip, paw_t, paw_tries, caught_t, walk_kind = True, 0.0, 0, now, "hatch"
            time.sleep(0.15); continue
        if cfg["sub_shoot"] and scope_active(hsv):
            walk_arrived(now); walk_kind = None
            phase, fired = scope_step(hsv, cfg["rarities"], now, cfg["worlds"])
            with state_lock:
                state["farm_phase"] = phase
                state["clicks"] += fired
                if cfg["show_boxes"]: state.update(panel=(now, (ox, oy, w, h), (panel_lines(now) + hatch["lines"])[:10]), scope=(now, (ox, oy, w, h)))
            if fired: last_click_t = caught_t = shot_t = now
            time.sleep(0.6 if fired else 0.005); continue
        if hatching(hsv) or now - shot_t < 4:        # the bars take a moment to slide in after a shot
            _hold_w(False)
            if now - caught_t < 60: caught_t = now   # SELL? comes after the hatch
            with state_lock: state["farm_phase"] = "waiting for hatch"
            time.sleep(0.1); continue
        leave = find_leave_button(hsv)
        if leave:
            if click_at(leave, "leaving training area"):
                time.sleep(0.8)
                nav["side"] = -nav["side"]
                _hold_key("d" if nav["side"] > 0 else "a"); time.sleep(0.8)      # around it, not straight back in
                start_walk(None)
            time.sleep(0.1); continue
        equip = find_equip_best(hsv)
        if need_equip and equip and cfg["sub_equip"]:
            if click_at(equip, "equip"): need_equip, selling["want"] = False, cfg["sub_sell_all"]
            time.sleep(0.5); continue
        if equip:
            _hold_w(False)
            close = find_menu_close(hsv)
            if not (close and click_at(close, "closing pet menu")):
                with state_lock: state["farm_phase"] = "waiting: close the pet menu"
            time.sleep(0.8); continue
        if need_equip and cfg["sub_paw"]:
            if not paw_t:
                paw = find_paw_button(hsv)
                if paw and click_at(paw, "opening pet menu"): paw_t, paw_tries = now, paw_tries + 1
                time.sleep(0.15); continue
            if now - paw_t < 3:
                time.sleep(0.1); continue
            paw_t = 0.0                              # menu never showed, click again
            if paw_tries < 3: continue
            need_equip = False
        if selling["want"]:
            if nav["kind"] != "sell": start_walk("sell"); selling["from"] = now
            if nav["struggle"] < 5 and now - selling["from"] < 40:
                phase = walk_step(hsv, now)
                with state_lock: state["farm_phase"] = phase
                time.sleep(0.05); continue
            selling["want"] = False              # can't get there: hunt on, sell after the next catch
            routes.failed("sell"); start_walk(None); walk_kind = "stand"
        if cfg["sub_walk"]:
            walk_t = walk_from or now
            if nav["struggle"] >= 6 or now - walk_t > 90:        # tried many ways and never got closer
                with state_lock: state["farm_phase"] = "stuck: resetting character"
                reset_character()
                if nav["kind"]: routes.failed(nav["kind"])
                walk_t, walk_kind, nav["zoomed"], nav["struggle"] = 0.0, "reset", False, 0
                time.sleep(5); continue
            if walk_kind:
                start_walk(None if walk_kind == "start" else walk_kind); walk_kind = None
                time.sleep(0.1); continue
            phase = walk_step(hsv, now)
            with state_lock: state["farm_phase"] = phase
            time.sleep(0.05); continue
        time.sleep(0.15)

# ---------- UI ----------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# Glass: these colours are laid over the tinted see-through window, so black is clear glass.
BG        = "#000000"
CARD      = "#191926"
PILL      = "#34344c"
EDGE      = "#3d3d57"
ACCENT    = "#7c5cff"
STOP      = "#e0455f"
ON_GREEN  = "#3ddc84"
WARN      = "#ffb454"
DANGER    = "#ff6b81"
MUTED     = "#adadcb"
TEXT      = "#f7f6ff"
CROC      = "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"
UI_FONT   = "Segoe UI"
ICON_FONT = "Segoe MDL2 Assets"

def F(size, weight="normal"):
    return (UI_FONT, size, weight) if weight != "normal" else (UI_FONT, size)

def make_glass(hwnd, tint=0xEA1C1012):
    """Let the game shine through a window and round its corners. Tint is opacity, blue, green, red, None for corners only."""
    class Accent(ctypes.Structure): _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int), ("color", ctypes.c_uint), ("anim", ctypes.c_int)]
    class Data(ctypes.Structure): _fields_ = [("kind", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]
    frosted = False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            frosted = bool(winreg.QueryValueEx(k, "EnableTransparency")[0])
    except OSError: pass
    # With Windows' own transparency effects off the blurred kind turns solid, the plain see-through kind still works.
    accent = Accent(4 if frosted else 2, 2, tint or 0, 0)
    try:
        if tint is not None: user32.SetWindowCompositionAttribute(ctypes.c_void_p(hwnd), ctypes.byref(Data(19, ctypes.cast(ctypes.byref(accent), ctypes.c_void_p), ctypes.sizeof(accent))))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(ctypes.c_int(2)), 4)
    except (AttributeError, OSError): pass       # older Windows: a plain black window

def backing(widget):
    """The colour a widget is seen on."""
    while isinstance(widget, ctk.CTkFrame) and widget.cget("fg_color") == "transparent": widget = widget.master
    return widget.cget("fg_color") if isinstance(widget, (ctk.CTkFrame, ctk.CTk)) else BG

def rgb(color):
    return np.array([int(color[i:i+2], 16) for i in (1, 3, 5)], np.float32)

def bubble_png(w, h, box, radius, color, strength, light=0.0, ring=None):
    """A glossy glass pill as PNG bytes: lit from above, bright rim, soft glow at the bottom."""
    x0, y0, x1, y1 = box
    y, x = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
    radius = min(radius, (x1 - x0) / 2, (y1 - y0) / 2)
    dx = np.abs(x - (x0 + x1) / 2) - (x1 - x0) / 2 + radius
    dy = np.abs(y - (y0 + y1) / 2) - (y1 - y0) / 2 + radius
    far = np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - radius      # below zero is inside
    down = np.clip((y - y0) / (y1 - y0), 0, 1)
    shine = np.where(down < 0.48, 0.34 - 0.36 * down, 0.0) * np.clip(-(far + 1.5) / 1.5, 0, 1)
    shine = shine + 0.13 * np.clip((down - 0.62) / 0.38, 0, 1) + light
    rim = np.clip(1 - np.abs(far + 1.0), 0, 1) * (0.62 - 0.42 * down)
    if ring: shine = shine + ring[3] * np.exp(-((np.hypot(x - ring[0], y - ring[1]) - ring[2]) / 7) ** 2)
    white = np.clip(np.maximum(shine, rim), 0, 0.85)[..., None]
    body = rgb(color) * (1.08 - 0.30 * down)[..., None]
    paint = np.clip(body * (1 - white) + 255 * white, 0, 255)
    cover = np.clip(0.5 - far, 0, 1) * np.clip(np.maximum(strength, white[..., 0] * min(1, strength * 4)), 0, 1)
    return cv2.imencode(".png", np.dstack([paint[..., ::-1], cover * 255]).astype(np.uint8))[1].tobytes()

class Bubble(tk.Canvas):
    """Glossy glass button. It squishes under the click and springs back."""
    spring = (0.95, 0.975, 1.02, 1.035, 1.01, 0.99, 1.0)

    def __init__(self, parent, text="", command=None, fg_color=PILL, icon="", width=84, height=30, font=("Segoe UI", 12, "bold"),
                 corner_radius=99, anchor="center", clear=False, text_color=TEXT):
        self.scale = ctk.ScalingTracker.get_widget_scaling(parent)
        super().__init__(parent, width=round(width * self.scale), height=round(height * self.scale), bg=backing(parent), highlightthickness=0, bd=0,
                         cursor="hand2", takefocus=0)
        self.text, self.command, self.color, self.icon, self.anchor = text, command, fg_color, icon, anchor
        self.radius, self.clear, self.text_color = corner_radius * self.scale, clear, text_color
        self.font = (font[0], -round(font[1] * self.scale), *font[2:])
        self.icon_font = (ICON_FONT, -round((font[1] + 1) * self.scale))
        self.size, self.over, self.down, self.wave, self.play, self.pic, self.last = 1.0, False, False, None, None, None, None
        self.skin = self.create_image(0, 0, anchor="nw")
        self.mark, self.word = self.create_text(0, 0, text=icon, font=self.icon_font), self.create_text(0, 0, font=self.font)
        self.bind("<Configure>", lambda e: self.paint())
        self.bind("<Enter>", lambda e: self._hover(True)); self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<Button-1>", self._press); self.bind("<ButtonRelease-1>", self._release)

    def configure(self, **new):
        if "text" in new: self.text = new.pop("text")
        if "fg_color" in new: self.color = new.pop("fg_color")
        if "clear" in new: self.clear = new.pop("clear")
        if new: super().configure(**new)
        self.paint()

    def paint(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 8: return
        inset = 1 + 0.035 * min(w, 260) / 2, 1 + 0.04 * h / 2                 # room to grow past its own size
        grow = 1.0 - self.size
        box = inset[0] + grow * min(w, 260) / 2, inset[1] + grow * h / 2
        strength = (0.0 if self.clear and not self.over else 0.16 if self.clear else 0.92)
        look = (w, h, box, self.color, strength, self.over, self.wave)
        if look != self.last:
            self.last = look
            self.pic = tk.PhotoImage(master=self, data=bubble_png(w, h, (box[0], box[1], w - box[0], h - box[1]), self.radius,
                                                                  "#ffffff" if self.clear else self.color, strength, 0.08 if self.over else 0.0, self.wave))
            self.itemconfigure(self.skin, image=self.pic)
        middle, pad = h / 2 + (0.6 if self.size < 1 else 0), 14 * self.scale
        self.itemconfigure(self.word, text=self.text, fill=self.text_color)
        self.itemconfigure(self.mark, fill=self.text_color)
        if self.icon and self.text:
            self.coords(self.mark, pad + 7 * self.scale, middle); self.itemconfigure(self.word, anchor="w"); self.coords(self.word, pad + 26 * self.scale, middle)
        elif self.icon: self.coords(self.mark, w / 2, middle)
        elif self.anchor == "w": self.itemconfigure(self.word, anchor="w"); self.coords(self.word, pad, middle)
        else: self.coords(self.word, w / 2, middle)

    def _hover(self, over):
        self.over = over
        if not self.play: self.paint()

    def _press(self, event):
        self.down, self.size = True, 0.93
        if self.play: self.after_cancel(self.play); self.play = None
        self.wave = (event.x, event.y, 4.0, 0.35)
        self.paint()

    def _release(self, event):
        if not self.down: return
        self.down = False
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self._bounce(0, event.x, event.y)
        if inside and self.command: self.after(20, self.command)

    def _bounce(self, step, x, y):
        if step >= len(self.spring): self.wave, self.play, self.size = None, None, 1.0; self.paint(); return
        self.size = self.spring[step]
        part = (step + 1) / len(self.spring)
        self.wave = (x, y, 6 + part * max(40.0, self.winfo_width() * 0.7), 0.35 * (1 - part))
        self.paint()
        self.play = self.after(22, lambda: self._bounce(step + 1, x, y))

class Slider(tk.Canvas):
    """Mac style on/off switch with its label. The knob slides over."""
    def __init__(self, parent, text, on, command):
        self.scale = ctk.ScalingTracker.get_widget_scaling(parent)
        s = self.scale
        super().__init__(parent, width=round(250 * s), height=round(26 * s), bg=backing(parent), highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self.on, self.command, self.at, self.pics = on, command, float(on), []
        self.track, self.knob = self.create_image(0, round(3 * s), anchor="nw"), self.create_image(0, round(3 * s), anchor="nw")
        self.create_text(round(46 * s), round(13 * s), anchor="w", text=text, fill=TEXT, font=(UI_FONT, -round(12 * s)))
        self.bind("<Button-1>", self.flip)
        self.paint()

    def paint(self):
        s, w, h = self.scale, round(36 * self.scale), round(20 * self.scale)
        color = "#%02x%02x%02x" % tuple(int(v) for v in rgb(PILL) * (1 - self.at) + rgb(ACCENT) * self.at)
        stretch = 4 * s * (1 - abs(2 * self.at - 1))      # the knob gets longer on the way, like a drop
        left = 2 * s + self.at * (w - h)
        self.pics = [tk.PhotoImage(master=self, data=bubble_png(w, h, (0.5, 0.5, w - 0.5, h - 0.5), 99, color, 0.95)),
                     tk.PhotoImage(master=self, data=bubble_png(w, h, (max(1.5, left - stretch / 2), 2.0 * s, min(w - 1.5, left + h - 4 * s + stretch / 2), h - 2.0 * s), 99, "#f4f3ff", 1.0))]
        self.itemconfigure(self.track, image=self.pics[0]); self.itemconfigure(self.knob, image=self.pics[1])

    def flip(self, event=None):
        self.on = not self.on
        self.slide()
        self.command(self.on)

    def slide(self):
        goal = float(self.on)
        self.at = goal if abs(goal - self.at) < 0.04 else self.at + (goal - self.at) * 0.42
        self.paint()
        if self.at != goal: self.after(16, self.slide)

class Panel(tk.Toplevel):
    """Small fixed panel over the game, above the range number. Clicks go through it.

    It stays small and still on purpose: a see-through window over the whole game costs frames,
    and marks on the animals always trail behind the aim."""
    colors = {"head": "#c9b8ff", "text": "#f3f2ff", "dim": "#9a9abd", "good": "#3ddc84", "bad": "#ffb454"}

    def __init__(self, app):
        super().__init__(app, bg="#101018")
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.rows = [tk.Label(self, bg="#101018", font=(UI_FONT, 10, "bold"), anchor="w", padx=10) for _ in range(14)]
        self.lines, self.spot, self.hwnd, self.peeked = None, None, None, 0.0
        self.draw()

    def draw(self):
        with state_lock: at, place, lines = state["panel"]
        if not cfg["show_boxes"] or time.time() - at > 8.0: lines = None
        if lines != self.lines:                  # nothing is drawn while nothing changes
            if lines and self.lines and len(lines) != len(self.lines): self.spot = None
            for row, line in zip(self.rows, (lines or []) + [None] * len(self.rows)):
                if line: row.configure(text=line[1], fg=self.colors[line[0]]); row.pack(fill="x")
                else: row.pack_forget()
            if not lines: self.withdraw(); self.spot = None
            self.lines = lines
        if lines and place != self.spot:
            x, y, w, h = place
            self.update_idletasks()
            tall = min(PANEL_TALL, self.winfo_reqheight() + 4)
            left, bottom = panel_corner(w, h)
            state["panel_tall"] = tall
            self.geometry(f"{PANEL_WIDTH}x{tall}+{x + left}+{y + bottom - tall}")
            self.deiconify(); self.lift()
            self.update_idletasks()
            self.attributes("-alpha", 0.9)       # first, it resets the style below
            hwnd = self.hwnd = int(self.wm_frame(), 16)
            make_glass(hwnd, None)
            # see-through for the mouse, never the active window, not in the taskbar
            user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x20 | 0x80000 | 0x08000000 | 0x80)
            self.spot = place
        self.peek()
        self.after(120, self.draw)

    def peek(self):
        """Captures and screen shares see the panel, so a circle under it would be missed. While 2x Circle
        is on, leave captures for a blink every 2 seconds, and as long as a circle is under it."""
        now = time.time()
        off = bool(self.hwnd and self.lines and state["hover_on"]) and (now - self.peeked > 2 or now - state["under_panel"] < 0.6)
        if off == bool(state["panel_off"]): return
        if off:
            self.peeked = now
            if user32.SetWindowDisplayAffinity(self.hwnd, 0x11): state["panel_off"] = now
        else:
            state["panel_off"] = 0.0             # before it shows again, so no picture has it uncovered
            user32.SetWindowDisplayAffinity(self.hwnd, 0)

class Boxes(tk.Toplevel):
    """Boxes around the animals in the scope, and where the aim is going. Clicks go through it.

    Captures and screen shares do not see it: the bot would take its own boxes for animals."""
    paint = ("#3ddc84", "#ffffff", "#b9b9d6")     # looks picked, unknown, looks like another rarity
    clear = "#010203"

    def __init__(self, app):
        super().__init__(app, bg=self.clear)
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-transparentcolor", self.clear)
        self.canvas = tk.Canvas(self, bg=self.clear, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.items = [(self.canvas.create_rectangle(0, 0, 0, 0, width=2, state="hidden"),
                       self.canvas.create_text(0, 0, anchor="sw", font=(UI_FONT, 10, "bold"), state="hidden")) for _ in range(14)]
        self.line = self.canvas.create_line(0, 0, 0, 0, fill="#ffd166", width=2, dash=(6, 4), state="hidden")
        self.ring = self.canvas.create_oval(0, 0, 0, 0, outline="#ffd166", width=3, state="hidden")
        self.shown, self.spot, self.hidden_ok = [], None, None
        self.draw()

    def draw(self):
        at, place = state["scope"]
        if not cfg["show_boxes"] or time.time() - at > 0.5 or self.hidden_ok is False:
            if self.spot: self.withdraw(); self.spot, self.shown = None, []
            self.after(150, self.draw); return
        x, y, w, h = place
        half = int(h * 0.42)
        if place != self.spot:
            self.geometry(f"{2*half}x{2*half}+{x + w//2 - half}+{y + h//2 - half}")
            self.deiconify(); self.lift(); self.update_idletasks()
            hwnd = int(self.wm_frame(), 16)
            user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x20 | 0x80000 | 0x08000000 | 0x80)
            self.hidden_ok = bool(user32.SetWindowDisplayAffinity(hwnd, 0x11))      # old Windows cannot: then no boxes
            self.spot = place
        self.follow(time.time(), h)
        self.after(33, self.draw)

    def follow(self, now, h):
        """Move the boxes with the aim every frame. A box slides to its new place and stays a moment when missed."""
        fresh = [dict(a, seen=now) for a in list(hunt["animals"])] if now - hunt["scanned"] < 0.5 else []
        for a in fresh:
            old = next((o for o in self.shown if o.get("left", True) and abs(o["x"] - a["x"]) < 0.06*h and abs(o["y"] - a["y"]) < 0.06*h), None)
            if old:
                old["left"] = False
                a["box"] = tuple(0.5 * p + 0.5 * q for p, q in zip(old["box"], a["box"]))
        kept = [o for o in self.shown if o.get("left", True) and now - o["seen"] < 0.25]
        self.shown = (sorted(fresh, key=lambda a: a["rank"]) + kept)[:len(self.items)]
        half, (px, py) = h * 0.42, hunt["pos"]
        put = self.canvas
        for i, (box, text) in enumerate(self.items):
            a = self.shown[i] if i < len(self.shown) else None
            if a is None:
                put.itemconfigure(box, state="hidden"); put.itemconfigure(text, state="hidden"); continue
            x0, y0, x1, y1 = a["box"][0] - px + half, a["box"][1] - py + half, a["box"][2] - px + half, a["box"][3] - py + half
            put.coords(box, x0, y0, x1, y1); put.coords(text, x0, y0 - 2)
            put.itemconfigure(box, state="normal", outline=self.paint[a["rank"]], width=3 if a["rank"] == 0 else 2)
            put.itemconfigure(text, state="normal", fill=self.paint[a["rank"]], text=f"{a['name']} {a['sure']:.0%}" if a["name"] and a["sure"] > 0.3 else "?")
        goal = hunt["goal"]
        state_ = "normal" if goal else "hidden"
        if goal:
            gx, gy = goal[0] - px + half, goal[1] - py + half
            put.coords(self.line, half, half, gx, gy); put.coords(self.ring, gx - 9, gy - 9, gx + 9, gy + 9)
        put.itemconfigure(self.line, state=state_); put.itemconfigure(self.ring, state=state_)

class App(ctk.CTk):
    pages = (("Farm", "\uE768"), ("2x Circle", "\uE815"), ("Keys", "\uE765"))
    steps = (("sub_walk", "Walk to orange strip"), ("sub_shoot", "Shoot rarities in scope"),
             ("sub_continue", "Click to continue"), ("sub_paw", "Open pet menu"),
             ("sub_equip", "Equip best"), ("sub_sell", "Sell when SELL? pops up"), ("sub_sell_all", "Sell all at the stand"),
             ("ignore_focus", "Run in the background"), ("show_boxes", "Accuracy visuals"))

    def __init__(self):
        super().__init__()
        self.title("Cheating Chuds")
        self._iconbitmap_method_called = True    # keep customtkinter from putting its own icon back
        croc = cv2.imdecode(np.frombuffer(base64.b64decode(CROC), np.uint8), cv2.IMREAD_UNCHANGED)
        self.croc = {n: tk.PhotoImage(master=self, data=cv2.imencode(".png", cv2.resize(croc, (n, n), interpolation=cv2.INTER_AREA))[1].tobytes())
                     for n in (16, 32, 48, round(30 * ctk.ScalingTracker.get_widget_scaling(self)))}
        self.iconphoto(True, self.croc[48], self.croc[32], self.croc[16])
        self.overrideredirect(True)              # the title bar is drawn below
        self.geometry("800x460" + self._saved_spot())
        self.minsize(740, 440)
        self.attributes("-topmost", True)
        self.configure(fg_color=BG)
        self.big, self.grab = None, None
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(self, fg_color=BG, corner_radius=0, height=46)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew")
        bar.pack_propagate(False)
        face = tk.Label(bar, image=list(self.croc.values())[-1], bg=BG, bd=0)
        face.pack(side="left", padx=(14, 8), pady=(6, 0))
        name = ctk.CTkLabel(bar, text="Cheating Chuds", font=F(15, "bold"), text_color=TEXT)
        name.pack(side="left", pady=(6, 0))
        self.top_buttons = {}
        for icon, color, cmd in (("\uE8BB", STOP, self.on_close), ("\uE922", PILL, self.zoom), ("\uE921", PILL, self.shrink)):
            button = self.top_buttons[icon] = Bubble(bar, icon=icon, fg_color=color, command=cmd, width=30, height=30, font=(UI_FONT, 9))
            button.pack(side="right", padx=(0, 14 if cmd == self.on_close else 8), pady=(6, 0))
        self.status_pill = ctk.CTkLabel(bar, text="idle", fg_color=PILL, corner_radius=12, height=26,
                                        text_color=TEXT, font=F(12, "bold"))
        self.status_pill.pack(side="right", padx=(0, 14), pady=(6, 0))
        for part in (bar, face, name):
            part.bind("<Button-1>", self._grab); part.bind("<B1-Motion>", self._drag)
            part.bind("<Double-Button-1>", lambda e: self.zoom())

        side = ctk.CTkFrame(self, fg_color=BG, corner_radius=0, width=160)
        side.grid(row=1, column=0, sticky="ns", pady=(8, 0))
        side.pack_propagate(False)
        self.nav_rows = {}
        for name, icon in self.pages:
            self.nav_rows[name] = self._side_row(side, icon, name, lambda n=name: self.show(n))
        self.update_lbl = ctk.CTkLabel(side, text="", text_color=ON_GREEN, font=F(12, "bold"), height=16)
        self.update_lbl.pack(side="bottom", pady=(0, 10))
        for icon, text, cmd in (("\uE72C", "Reload", self.hard_reload), ("\uE722", "Snap", self.save_snap)):
            self._side_row(side, icon, text, cmd, side="bottom", pady=2)

        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.grid(row=1, column=1, sticky="nsew", padx=(8, 18), pady=(8, 12))
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(1, weight=1)
        self.frames = {}
        for name, _ in self.pages:
            self.frames[name] = ctk.CTkFrame(main, fg_color=BG)
            self.frames[name].grid(row=1, column=0, sticky="nsew")
        self._build_farm(self.frames["Farm"])
        self._build_circle(self.frames["2x Circle"])
        self._build_keys(self.frames["Keys"])
        self.error_lbl = ctk.CTkLabel(main, text="", text_color=DANGER, font=F(12), anchor="w", height=16)
        self.error_lbl.grid(row=2, column=0, sticky="ew")

        corner = tk.Label(self, text="\uE788", font=(ICON_FONT, 9), fg=MUTED, bg=BG, cursor="size_nw_se")
        corner.place(relx=1.0, rely=1.0, anchor="se", x=-3, y=-3)
        corner.bind("<Button-1>", self._grab); corner.bind("<B1-Motion>", self._stretch)
        self.hidden = False
        self.show("Farm")
        self.after(10, self._dress)
        self.overlay = Panel(self)
        self.boxes = Boxes(self)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.drawn = {}
        self.after(120, self.tick)

    def _saved_spot(self):
        """Where the window was last time, when that is still on a screen."""
        spot = cfg.get("window")
        if isinstance(spot, list) and len(spot) == 2 and all(isinstance(v, int) for v in spot):
            left, top, wide, high = [user32.GetSystemMetrics(k) for k in (76, 77, 78, 79)]
            if left <= spot[0] < left + wide - 200 and top <= spot[1] < top + high - 100:
                return f"+{spot[0]}+{spot[1]}"
        return "+40+40"

    # ---- the window itself ----
    def _dress(self):
        """Glass, and a place in the taskbar, which a window without the normal title bar does not get."""
        self.update_idletasks()
        self.hwnd = int(self.wm_frame(), 16)
        make_glass(self.hwnd)
        user32.ShowWindow(self.hwnd, 0)
        user32.SetWindowLongW(self.hwnd, -20, user32.GetWindowLongW(self.hwnd, -20) & ~0x80 | 0x40000)
        user32.SetWindowLongW(self.hwnd, -16, user32.GetWindowLongW(self.hwnd, -16) | 0x20000 | 0x80000)      # can be minimized
        api = ctypes.WinDLL("user32")            # Tk gives a window without title bar no icon, so hand it over
        api.CreateIconFromResourceEx.restype = ctypes.c_void_p
        api.SendMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
        croc = cv2.imdecode(np.frombuffer(base64.b64decode(CROC), np.uint8), cv2.IMREAD_UNCHANGED)
        for kind, n in ((0, 16), (1, 48)):
            png = cv2.imencode(".png", cv2.resize(croc, (n, n), interpolation=cv2.INTER_AREA))[1].tobytes()
            icon = api.CreateIconFromResourceEx(png, len(png), 1, 0x30000, n, n, 0)
            if icon: api.SendMessageW(self.hwnd, 0x80, kind, icon)
        user32.ShowWindow(self.hwnd, 5)

    def _grab(self, event):
        self.grab = event.x_root, event.y_root, self.winfo_x(), self.winfo_y(), self.winfo_width(), self.winfo_height()

    def _drag(self, event):
        if self.grab and not self.big:
            tk.Wm.geometry(self, f"+{self.grab[2] + event.x_root - self.grab[0]}+{self.grab[3] + event.y_root - self.grab[1]}")

    def _stretch(self, event):
        if not self.grab or self.big: return
        scale = ctk.ScalingTracker.get_window_scaling(self)
        wide = max(round(740 * scale), self.grab[4] + event.x_root - self.grab[0])
        tall = max(round(440 * scale), self.grab[5] + event.y_root - self.grab[1])
        tk.Wm.geometry(self, f"{wide}x{tall}")

    def shrink(self):
        user32.ShowWindow(self.hwnd, 6)

    def zoom(self):
        """Fill the screen without covering the taskbar, or go back."""
        if self.big: tk.Wm.geometry(self, self.big); self.big = None
        else:
            class Info(ctypes.Structure): _fields_ = [("size", wintypes.DWORD), ("whole", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
            api = ctypes.WinDLL("user32")
            api.MonitorFromWindow.restype = ctypes.c_void_p
            info = Info(size=ctypes.sizeof(Info))
            api.GetMonitorInfoW(ctypes.c_void_p(api.MonitorFromWindow(ctypes.c_void_p(self.hwnd), 2)), ctypes.byref(info))
            r = info.work
            self.big = f"{self.winfo_width()}x{self.winfo_height()}+{self.winfo_x()}+{self.winfo_y()}"
            tk.Wm.geometry(self, f"{r.right - r.left}x{r.bottom - r.top}+{r.left}+{r.top}")
        self.top_buttons["\uE922"].itemconfigure(self.top_buttons["\uE922"].mark, text="\uE923" if self.big else "\uE922")

    def show(self, page):
        self.frames[page].tkraise()
        for name, row in self.nav_rows.items(): row.configure(fg_color=ACCENT, clear=name != page)

    # ---- pieces ----
    def _side_row(self, parent, icon, text, cmd, **pack):
        row = Bubble(parent, text, cmd, icon=icon, clear=True, height=38, font=F(13), corner_radius=12)
        row.pack(**{"fill": "x", "padx": 10, "pady": 2, **pack})
        return row

    def _glass(self, parent):
        """A see-through card with light on its upper edge."""
        card = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=16, border_width=1, border_color=EDGE)
        tk.Frame(card, bg="#77779a", height=1).place(relx=0.03, y=0, relwidth=0.94)
        return card

    def _card(self, parent, title, **grid):
        card = self._glass(parent)
        card.grid(**{"sticky": "nsew", **grid})
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(head, text=title, font=F(14, "bold"), text_color=TEXT, height=20).pack(side="left")
        return card

    def _button(self, parent, text, cmd, accent=False, **look):
        return Bubble(parent, text, cmd, fg_color=ACCENT if accent else PILL, **{"font": F(12, "bold"), **look})

    # ---- pages ----
    def _build_farm(self, page):
        page.grid_columnconfigure((0, 1), weight=1, uniform="half")
        page.grid_rowconfigure(2, weight=1)
        card = self._glass(page)
        card.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.farm_btn = self._button(card, "Start", toggle_farm, accent=True, height=44, width=190, font=F(16, "bold"))
        self.farm_btn.pack(side="left", padx=12, pady=12)
        words = ctk.CTkFrame(card, fg_color="transparent")
        words.pack(side="left", fill="x", expand=True, padx=(4, 12))
        ctk.CTkLabel(words, text="Doing now", font=F(11), text_color=MUTED, height=16).pack(anchor="w")
        self.farm_phase_lbl = ctk.CTkLabel(words, text="idle", font=F(14, "bold"), text_color=TEXT, height=22)
        self.farm_phase_lbl.pack(anchor="w")

        self.chips, self.drops, self.panels, self.open_drop = {}, {}, {}, None
        for column, (title, names, key) in enumerate((("Rarities", RARITY_SHAPES, "rarities"),
                                                      ("Worlds", WORLD_SHAPES, "worlds"))):
            box = ctk.CTkFrame(page, fg_color="transparent")
            box.grid(row=1, column=column, sticky="ew", padx=((0, 6), (6, 0))[column], pady=10)
            box.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(box, text=title, font=F(12, "bold"), text_color=MUTED, height=18
                         ).grid(row=0, column=0, sticky="w", padx=4, pady=(0, 3))
            self.drops[key] = self._button(box, "", lambda k=key: self._drop(k), anchor="w", height=34,
                                           width=60, font=F(12), corner_radius=12)
            self.drops[key].grid(row=1, column=0, sticky="ew")
            panel = self.panels[key] = ctk.CTkFrame(page, fg_color=CARD, corner_radius=16,
                                                    border_width=1, border_color=ACCENT)
            panel.grid_columnconfigure(tuple(range(5)), weight=1, uniform="chip")
            for i, name in enumerate(names):
                chip = self._button(panel, name, lambda k=key, n=name: self._flip(k, n), width=50, font=F(12), height=28)
                chip.grid(row=i // 5, column=i % 5, sticky="ew", padx=(12 if i % 5 == 0 else 3, 12 if i % 5 == 4 else 3),
                          pady=(12 if i < 5 else 3, 3))
                self.chips[key, name] = chip
                self._paint(key, name)
        self._drop(None)
        self.bind("<Button-1>", self._click_away, add="+")

        card = self._card(page, "Steps", row=2, column=0, columnspan=2)
        box = ctk.CTkFrame(card, fg_color="transparent")
        box.pack(fill="x", padx=14)
        box.grid_columnconfigure((0, 1), weight=1, uniform="half")
        for i, (key, label) in enumerate(self.steps):
            Slider(box, label, cfg[key], lambda on, k=key: self._save(k, on)).grid(row=i % 5, column=i // 5, sticky="w", pady=2)

    def _drop(self, key):
        """Open this list, or close it when it is open already."""
        self.open_drop = None if key == self.open_drop else key
        for name, panel in self.panels.items():
            if name == self.open_drop:
                panel.grid(row=2, column=0, columnspan=2, sticky="nsew")
                panel.tkraise()
            else: panel.grid_forget()
        for name, button in self.drops.items():
            picked = ", ".join(cfg[name]) or ("best one" if name == "worlds" else "none, pick one")
            if len(picked) > 34: picked = f"{len(cfg[name])} picked"
            button.configure(text=("\u25B4  " if name == self.open_drop else "\u25BE  ") + picked)

    def _click_away(self, event):
        if self.open_drop is None: return
        inside = [str(self.panels[self.open_drop])] + [str(b) for b in self.drops.values()]
        if not str(event.widget).startswith(tuple(inside)): self._drop(None)

    def _flip(self, key, name):
        names = RARITY_SHAPES if key == "rarities" else WORLD_SHAPES
        self._save(key, [n for n in names if (n in cfg[key]) != (n == name)])
        self._paint(key, name)
        still, self.open_drop = self.open_drop, None
        self._drop(still)

    def _paint(self, key, name):
        on = name in cfg[key]
        self.chips[key, name].configure(fg_color=ACCENT if on else PILL)

    def _build_circle(self, page):
        page.grid_columnconfigure(0, weight=1)
        card = self._card(page, "Follow the purple 2x circle", row=0, column=0)
        self.hover_btn = self._button(card, "Start", toggle_hover, accent=True, height=48, font=F(16, "bold"))
        self.hover_btn.pack(fill="x", padx=14, pady=(4, 10))
        self.hover_state = ctk.CTkLabel(card, text="off", font=F(14, "bold"), text_color=MUTED)
        self.hover_state.pack(anchor="w", padx=16, pady=(0, 12))
        row = ctk.CTkFrame(page, fg_color=BG)
        row.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        row.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="stat")
        self.stats = []
        for i, name in enumerate(("Reached", "Missed", "One every", "Next in")):
            box = self._glass(row)
            box.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0 if i == 3 else 6))
            ctk.CTkLabel(box, text=name, font=F(11), text_color=MUTED).pack(anchor="w", padx=14, pady=(8, 0))
            self.stats.append(ctk.CTkLabel(box, text="-", font=F(20, "bold"), text_color=TEXT))
            self.stats[-1].pack(anchor="w", padx=14, pady=(0, 10))
        ctk.CTkLabel(page, text="Your auto clicker does the clicking.", font=F(12), text_color=MUTED
                     ).grid(row=2, column=0, sticky="w", padx=4, pady=(10, 0))

    def _build_keys(self, page):
        page.grid_columnconfigure(0, weight=1)
        self.key_labels = {}
        for i, (feat, label) in enumerate((("farm_key", "Auto Farm on / off"), ("hover_key", "2x circle on / off"),
                                            ("teach_key", "Teach floor (right)"), ("wrong_key", "Wrong floor (never shoot)"))):
            card = self._glass(page)
            card.grid(row=i, column=0, sticky="ew", pady=(0, 8))
            ctk.CTkLabel(card, text=label, text_color=TEXT, font=F(14, "bold")).pack(side="left", padx=16, pady=12)
            self._button(card, "Clear", lambda f=feat: self.clear_key(f)).pack(side="right", padx=(6, 14))
            self._button(card, "Change", lambda f=feat: self.start_rebind(f), accent=True).pack(side="right", padx=6)
            self.key_labels[feat] = ctk.CTkLabel(card, text=cfg[feat] or "none", fg_color=PILL, corner_radius=8,
                                                 width=90, height=30, text_color=TEXT, font=F(12, "bold"))
            self.key_labels[feat].pack(side="right", padx=6)
        self.rebind_lbl = ctk.CTkLabel(page, text="It learns floors by itself from its shots. These two keys are only for correcting it.",
                                       text_color=MUTED, font=F(12))
        self.rebind_lbl.configure(justify="left")
        self.rebind_lbl.grid(row=4, column=0, sticky="w", padx=4)

    # ---- actions ----
    def _save(self, key, val):
        cfg[key] = val; save_cfg(cfg)
    def clear_key(self, feat):
        cfg[feat] = ""; save_cfg(cfg); rebuild_hotkeys()
        self.key_labels[feat].configure(text="none")
    def start_rebind(self, feat):
        with _listener_lock:
            if _hotkey_mode["rebinding"]: return    # already waiting
            _hotkey_mode["rebinding"] = True
        self.rebind_lbl.configure(text="Press any key or mouse button now...")
        listeners = {}
        done = {"v": False}
        def finish(s):
            if done["v"]: return
            done["v"] = True
            with _listener_lock:
                _hotkey_mode["rebinding"] = False
            cfg[feat] = s; save_cfg(cfg); rebuild_hotkeys()
            self.key_labels[feat].configure(text=s)
            self.rebind_lbl.configure(text=f"Saved: {s}")
            for l in listeners.values():
                try: l.stop()
                except Exception: pass
        def on_k(k):
            finish(_key_str_from_pynput(k))
            return False
        def on_m(x, y, b, pressed):
            if not pressed: return
            finish(_mouse_str(b))
            return False
        kl = kb.Listener(on_press=on_k); ml = ms.Listener(on_click=on_m)
        listeners["k"] = kl; listeners["m"] = ml
        kl.start(); ml.start()

    def save_snap(self):
        import datetime
        d = os.path.join(HERE, "debug")
        os.makedirs(d, exist_ok=True)
        ts = datetime.datetime.now().strftime("%H%M%S")
        with state_lock:
            bgr = state["last_shot"]
        if bgr is None: return
        cv2.imwrite(os.path.join(d, f"shot_{ts}.png"), bgr)

    def hard_reload(self):
        import subprocess
        cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
        subprocess.Popen(cmd, creationflags=0x00000010,   # CREATE_NEW_CONSOLE
                         env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        self.on_close()

    def on_close(self):
        stop_flag.set()
        _hold_w(False)
        if not self.big and not user32.IsIconic(self.hwnd): self._save("window", [self.winfo_x(), self.winfo_y()])
        self.destroy()

    def _put(self, widget, **new):
        """Change a widget only when something is different: every change redraws it."""
        if self.drawn.get(widget) != new:
            self.drawn[widget] = new
            widget.configure(**new)

    def tick(self):
        with state_lock:
            hov = state["hover_on"]; farm = state["farm_on"]
            foc = state["focused"]; det = state["detected"]
            ph = state["farm_phase"]
            clks = state["clicks"]; err = state["error"]
        for btn, on in ((self.farm_btn, farm), (self.hover_btn, hov)):
            self._put(btn, text="Stop" if on else "Start", fg_color=STOP if on else ACCENT)
        self._put(self.farm_phase_lbl, text=ph, text_color=TEXT if farm else MUTED)
        if not hov: text, color = "off", MUTED
        elif not foc: text, color = "can't find Roblox, open the game", WARN
        elif det: text, color = "on the circle", ON_GREEN
        else: text, color = "watching for the next one", TEXT
        self._put(self.hover_state, text=text, text_color=color)
        for label, value in zip(self.stats, coach.stats(time.time())): self._put(label, text=value)
        self._put(self.error_lbl, text=err)
        self._put(self.update_lbl, text="Update available" if state["update"] else "")
        running = hov or farm
        self._put(self.status_pill, text=f"running, {clks} clicks" if running else "idle",
                                   fg_color=ACCENT if running else PILL)
        if running != self.hidden:
            # The window stays on top of the game, so keep it out of the bot's own pictures while it runs.
            self.hidden = running
            user32.SetWindowDisplayAffinity(int(self.wm_frame(), 16), 0x11 if running else 0)
        self.after(120, self.tick)

def keep_running(worker):
    """Restart a worker that crashed and show why, instead of dying silently."""
    import traceback
    while not stop_flag.is_set():
        try:
            worker()
        except Exception as e:
            _hold_w(False)
            with state_lock: state["error"] = f"{type(e).__name__}: {e}"[:90]
            with open(os.path.join(HERE, "error.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S\n") + traceback.format_exc() + "\n")
            time.sleep(2)

def is_newer(online, running):
    """True when Reload would bring different code."""
    clean = lambda code: code.replace(b"\r\n", b"\n").strip()
    return b"class App" in online and clean(online) != clean(running)

def update_worker():
    """Look every two minutes where Reload downloads from."""
    import urllib.request
    with open(os.path.abspath(__file__), "rb") as f: running = f.read()
    while not stop_flag.is_set():
        try:
            request = urllib.request.Request(update_url, headers={"User-Agent": "ClickBot"})
            with urllib.request.urlopen(request, timeout=10) as r: online = r.read()
            with state_lock: state["update"] = is_newer(online, running)
        except OSError: pass                     # offline, try again later
        stop_flag.wait(120)

update_url = "https://raw.githubusercontent.com/B0LLASS/ClickBot/main/click_bot.py"

def main():
    rebuild_hotkeys()
    cv2.setNumThreads(2)                         # leave the processor to the game
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000)     # below normal
    threading.Thread(target=keep_running, args=(hotkey_worker,), daemon=True).start()
    threading.Thread(target=keep_running, args=(hover_worker,), daemon=True).start()
    threading.Thread(target=keep_running, args=(farm_worker,), daemon=True).start()
    threading.Thread(target=keep_running, args=(update_worker,), daemon=True).start()
    if not getattr(sys, "frozen", False):        # run by python: do not share python's place and icon in the taskbar
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CheatingChuds")
    App().mainloop()
    stop_flag.set()

if __name__ == "__main__":
    main()
