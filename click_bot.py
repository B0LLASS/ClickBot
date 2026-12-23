import os
import sys
import base64
import json
import time
import threading
import random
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
    cx, cy = start
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)
        bx, by = _bez(start, c1, c2, target, t)
        bx += random.uniform(-0.4, 0.4); by += random.uniform(-0.4, 0.4)
        hid_move(int(bx) - cx, int(by) - cy)
        cx, cy = int(bx), int(by)
        time.sleep(duration / steps)
    tx, ty = cursor()
    hid_move(target[0] - tx, target[1] - ty)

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

def find_equip_best(hsv):
    # A green pill with white text and a dark frame. The grass floor has neither.
    h, w = hsv.shape[:2]
    green = cv2.inRange(hsv, *EQUIP_GREEN)
    cnts, _ = cv2.findContours(green, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        if not (w*0.08 < bw < w*0.45 and 3 < bw/bh < 9): continue
        if cv2.contourArea(c) < 0.85 * bw * bh: continue
        inner = hsv[y:y+bh, x:x+bw]
        text = ((inner[..., 1] < 40) & (inner[..., 2] > 220)).mean()
        g = max(4, bh // 12)
        rim = np.concatenate([hsv[max(0, y-g):y, x:x+bw].reshape(-1, 3),
                              hsv[y+bh:y+bh+g, x:x+bw].reshape(-1, 3)])
        if 0.06 < text < 0.4 and len(rim) and (rim[:, 2] < 90).mean() > 0.6:
            return (x + bw//2, y + bh//2)
    return None

def find_menu_close(hsv):
    # Red ">" tab on the left edge of the pet menu. SELL buttons are further right.
    h, w = hsv.shape[:2]
    x0, y0 = int(w*0.63), int(h*0.42)
    roi = hsv[y0:int(h*0.58), x0:int(w*0.72)]
    red = ((roi[..., 0] <= 8) | (roi[..., 0] >= 172)) & (roi[..., 1] > 130) & (roi[..., 2] > 150)
    cnts, _ = cv2.findContours(red.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        if not (w*0.025 < bw < w*0.06 and 0.7 < bw/bh < 1.4): continue
        if cv2.contourArea(c) > 0.75 * bw * bh:
            return (x0 + x + bw//2, y0 + y + bh//2)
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
    h, w = hsv.shape[:2]
    red = ((hsv[..., 0] <= 8) | (hsv[..., 0] >= 172)) & (hsv[..., 1] > 120) & (hsv[..., 2] > 150)
    cnts, _ = cv2.findContours(red.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in cnts:
        (cx, cy), (a, b), angle = cv2.minAreaRect(c)
        if a < b: a, b, angle = b, a, angle - 90
        if angle < -45: angle += 180
        if not (w*0.05 < a < w*wide and 2 < a/b < 4.5 and abs(angle) < 30): continue
        if cv2.contourArea(cv2.convexHull(c)) < 0.85 * a * b: continue
        if reads(hsv, name, cx, cy, a, b, angle)[0] > 0.6: return int(cx), int(cy)
    return None

def find_sell_button(hsv): return find_red_button(hsv, "SELL?", 0.25)

def find_leave_button(hsv):
    """Shows while standing in the training area."""
    return find_red_button(hsv, "LEAVE", 0.35)

def find_yes_button(hsv):
    """The green YES tile. Its text splits the green into a strip above and one below."""
    h, w = hsv.shape[:2]
    green = cv2.inRange(hsv, np.array([40, 120, 130]), np.array([65, 255, 255]))
    n, _, stats, _ = cv2.connectedComponentsWithStats(green)
    strips = [st[:4] for st in stats[1:] if w*0.015 < st[2] < w*0.12 and st[3] < st[2] and st[4] > 100]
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
    h, w = hsv.shape[:2]
    orange = cv2.inRange(hsv, *PAW_ORANGE)
    blue   = cv2.inRange(hsv, *PAW_BLUE)
    # paw = small orange square containing blue paw-shape inside
    cnts, _ = cv2.findContours(orange, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_a = None, 0
    for c in cnts:
        a = cv2.contourArea(c)
        if not 1500 < a * (1920 / w) ** 2 < 20000: continue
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

def find_orange_strip(hsv):
    # Up close the ledge is several times bigger, so look again at smaller sizes.
    for width, least in ((960, 0.083), (480, 0.4), (240, 0.4)):
        hit = strip_at(hsv, width, least)
        if hit and (width == 960 or hit[1] > hsv.shape[0] * 0.48): return hit
    return None

def strip_at(hsv, sw, least):
    """Centre of the orange ledge: orange floor, white glow, then green grass."""
    h, w = hsv.shape[:2]
    sh = sw * 9 // 16
    small = cv2.resize(hsv, (sw, sh), interpolation=cv2.INTER_NEAREST)
    orange = cv2.inRange(small, *ORANGE_STRIP) > 0
    glow = (small[..., 1] < 110) & (small[..., 2] > 235)
    grass = cv2.inRange(small, np.array([42, 140, 150]), np.array([65, 255, 255])) > 0
    def above(m, near, far):
        out = np.zeros_like(m)
        for d in range(near, far, 2): out[d:] |= m[:-d]
        return out
    edge = glow & above(orange, 2, 14)
    under = np.zeros_like(edge)
    for d in range(2, 24, 2): under[:-d] |= grass[d:]
    edge &= under
    edge[:int(sh*0.35)] = False                 # sky, signs and trees
    edge[:, :int(sw*0.073)] = False                         # shop and index buttons
    m = cv2.dilate(edge.astype(np.uint8), np.ones((15, 141), np.uint8))
    n, labels = cv2.connectedComponents(m)       # joins pieces split by players
    labels[~edge] = 0
    sizes = np.bincount(labels.ravel(), minlength=n)[1:]
    if not len(sizes) or sizes.max() < 60: return None
    ys, xs = np.nonzero(labels == 1 + sizes.argmax())
    left, right = np.percentile(xs, [2, 98])
    if right - left < sw * least: return None
    bend = np.abs(ys - np.polyval(np.polyfit(xs, ys, 1), xs))
    if np.percentile(bend, 80) > 6: return None    # fences are scattered, the ledge is straight
    return (int((left + right) / 2 * w/sw), int(np.median(ys) * h/sh))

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

FLOOR_LOOKS = {              # hue and saturation limits of floors that look alike
    "Kingdom": (80, 95, 185, 255),
    "Myth":    (80, 95, 40, 184),
    "Alien Planet": (138, 150, 110, 195),     # in reach only: behind the range wall it is 205 and up
}
exact_looks = ("Alien Planet",)               # the look alone tells what can be hit, from any angle

def floor_look(world):
    return aim.data["floors"].get(world) or FLOOR_LOOKS.get(world)

def is_exact(world):
    return world in exact_looks or world in aim.data["floors"]

def matches_look(hue, sat, look):
    low, high, pale, strong = look            # low can be above high: reds go around the hue circle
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
    "boxes":      (0.0, (0, 0, 0, 0), []),
    "clicks":     0,
    "detected":   False,
    "error":      "",
}
state_lock = threading.Lock()
stop_flag  = threading.Event()
cfg        = load_cfg()
walk_held  = {"on": False, "key": "w"}   # the W or S key being held

_cam = None
_cam_lock = threading.Lock()

def grab_frame():
    """Roblox window contents plus its screen offset, or (None, 0, 0)."""
    global _cam
    hwnd = user32.GetForegroundWindow() if roblox_focused() else find_roblox_hwnd()
    if not hwnd: return None, 0, 0
    rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    l, t = origin.x, origin.y
    r, b = l + rect.right, t + rect.bottom
    if rect.right < 400 or rect.bottom < 300: return None, 0, 0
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

def on_key(k):
    s = _key_str_from_pynput(k)
    with _listener_lock:
        if _hotkey_mode["rebinding"]: return
        cb = _hotkey_mode["keys"].get(s)
    if cb: cb()

def on_click(x, y, button, pressed):
    if not pressed: return
    s = _mouse_str(button)
    with _listener_lock:
        if _hotkey_mode["rebinding"]: return
        cb = _hotkey_mode["keys"].get(s)
    if cb: cb()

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
        spot = coach.step(now, found, ((cx - ox) / h, (cy - oy) / h), w / h)
        with state_lock:
            state["detected"] = spot is not None
        if spot:
            hit = int(spot[0] * h) + ox, int(spot[1] * h) + oy
            if abs(cx - hit[0]) > 25 or abs(cy - hit[1]) > 25:
                human_move((hit[0] + random.randint(-3, 3),
                            hit[1] + random.randint(-3, 3)))
            else:
                hid_move(1, 0); time.sleep(0.01); hid_move(-1, 0)
        time.sleep(0.04)

def _hold_key(key):
    """Hold W or S, or nothing."""
    if walk_held["on"] and walk_held["key"] != key:
        kbd.release(walk_held["key"]); walk_held["on"] = False
    if key and not walk_held["on"]:
        kbd.press(key); walk_held.update(on=True, key=key)

def _hold_w(on): _hold_key("w" if on else None)

nav = {"seen": 0.0, "off": 0.0, "turns": 0, "near": False,
       "kind": None, "turned": 0.0, "found": None, "sure": 0, "tried": None}

class Routes:
    """Remembers how far to turn to face the ledge, for each place a walk starts from.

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

    def failed(self, kind, turned):
        """The walk did not get there: drop the learned way, or avoid what looked like the ledge."""
        if not self.data.pop(kind, None) and turned is not None:
            self.data["not " + kind] = (self.data.get("not " + kind, []) + [round(turned, 2)])[-3:]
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

def reset_character():
    """Roblox's own shortcut: menu, Reset Character, confirm."""
    _hold_w(False)
    if not roblox_focused(): return
    for key, wait in ((KbKey.esc, 0.6), ("r", 0.5), (KbKey.enter, 0.5)):
        kbd.press(key); time.sleep(0.06); kbd.release(key); time.sleep(wait)

def start_walk(kind):
    """A new walk to the ledge: face where it was the last times, without moving."""
    _hold_w(False)
    nav.update(seen=0.0, turns=0, near=False, kind=kind, turned=0.0, found=None, sure=0, tried=None)
    turn(routes.get(kind) or 0.0)

def walk_arrived(now):
    """The scope opened. When that came from this walk, remember the way."""
    if nav["kind"] and nav["found"] is not None and now - nav["seen"] < 8:
        routes.learn(nav["kind"], nav["found"])
    nav.update(kind=None, found=None, sure=0)

def walk_step(hsv, now):
    """Walk onto the orange ledge, which opens the scope. Returns the phase."""
    h, w = hsv.shape[:2]
    strip = find_orange_strip(hsv)
    known = routes.get(nav["kind"])
    if strip and nav["kind"] and nav["turns"] < 30 and nav["found"] is None:
        # Pen signs look like the ledge too. Skip what is not where the ledge was the last times,
        # and what turned out wrong before. After a full circle anything goes.
        side = nav["turned"] + (strip[0]/w - 0.5) * 0.6
        if known is not None: wrong = abs(side - known) > 0.6
        else: wrong = any(abs(side - bad) < 0.35 for bad in routes.data.get("not " + nav["kind"], []))
        if wrong: strip = None
    if strip:
        off = strip[0] / w - 0.5
        under = strip[1] > h * 0.82              # at the feet, turning does not help any more
        nav.update(seen=now, off=off, turns=0, near=strip[1] > h * 0.6, sure=nav["sure"] + 1)
        if abs(off) > 0.06 and not under: turn(float(np.sign(off)) * min(0.25, abs(off) * 0.6))
        go = nav["sure"] >= 3 and (under or abs(off) < 0.15)       # face it first, then walk
        if go and nav["found"] is None: nav["found"] = nav["tried"] = nav["turned"]
        _hold_w(go)
        return "walk: to orange strip" if go else "turning to orange strip"
    if nav["found"] is not None and now - nav["seen"] < (5.0 if nav["near"] else 2.0):
        # The ledge slides under the character just before the scope opens.
        _hold_w(True)
        return "walk: stepping on"
    nav["turns"] += 1; nav["sure"] = 0; nav["found"] = None
    if nav["turns"] % 30 == 0:
        _hold_w(True); time.sleep(0.8)           # full circle, nothing seen: move on
    _hold_w(False)
    turn(0.12 if (known or nav["off"] or 1) > 0 else -0.12)
    return "search: looking for strip"

look_sides = (0.0, 0.16, -0.16, 0.32, -0.32)   # where to look, in view heights beside the sign
look_depths = (0.25, 0.55, 0.05)               # how deep into the world, from the range wall

class AimMemory:
    """What was learned about aiming: mouse sensitivity, and where animals were met."""
    def __init__(self, path):
        self.path, self.data = path, {"gain": None, "met": [], "floors": {}, "wrong": {}}
        try:
            with open(path, encoding="utf-8") as f: self.data.update(json.load(f))
        except Exception: pass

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
            "checked": [], "blind": 0, "fresh": True, "stale": 0, "empty": 0, "boxes": [], "read": None}

hunt = new_hunt()

def on_animal(hsv):
    """False when there is bare floor right under the crosshair: the aim landed beside the animal."""
    feet = find_feet(hsv)
    return feet is None or feet > 0.505

def mark_checked(now, keep, h):
    """The animal under the crosshair was looked at: leave it alone for a while."""
    text = "checked: " + (hunt["read"] or "no label")
    x, y = hunt["pos"]
    near = 0.06 * h
    hunt["checked"] = [c for c in hunt["checked"] if now < c["until"]
                       and not (abs(c["x"] - x) < near and abs(c["y"] - y) < near)][-20:]
    hunt["checked"].append({"x": x, "y": y, "at": now, "until": now + keep, "text": text})
    for box in hunt["boxes"]:
        if abs(box["x"] - x) < near and abs(box["y"] - y) < near: box.update(kind="checked", text=text, x=x, y=y)

def not_checked(animals, now, h):
    """Drop the animals that were looked at already.

    Animals walk, so each remembered one claims the closest animal it could have become,
    and only that one. Its place is then updated, which follows it around."""
    hunt["checked"] = [c for c in hunt["checked"] if now < c["until"]]
    pairs = []
    for i, c in enumerate(hunt["checked"]):
        reach = min(0.2, 0.05 + 0.1 * (now - c["at"])) * h
        for j, a in enumerate(animals):
            if abs(a[0] - c["x"]) < reach and abs(a[1] - c["y"]) < 0.07 * h:
                pairs.append((abs(a[0] - c["x"]) + abs(a[1] - c["y"]), i, j))
    old, used = set(), set()
    for _, i, j in sorted(pairs):
        if i in used or j in old: continue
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

def scope_move(dx, dy):
    """Start a smooth glide by this many real screen pixels."""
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
    """A few small mouse steps of the glide: quick at first, easing to a stop.

    Several steps per look keep it smooth but get there before the animal walks off."""
    for k in range(5):
        dx, dy = hunt["glide"]
        left = (dx*dx + dy*dy) ** 0.5
        step = min(left, max(5.0, min(left * 0.25, height * 0.025)))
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

def feet_ok(hsv, x, feet):
    """True when something at x with its feet at this height (0 to 1) stands on the wanted floor."""
    look = floor_look(hunt["want"])
    if not is_exact(hunt["want"]):
        floor = hunt["floor"]
        if floor is None or hunt["travel"] == "top" and hunt["sign"] is None: return False
        base = hunt["sign"] if hunt["travel"] == "top" else 0.0
        if not base + floor[2] < feet < base + floor[3]: return False
        if look is None: return True
    # Seen from the side the floors are slanted, so check the floor right beside the feet.
    for patch in floor_beside(hsv, x, feet):
        good = matches_look(patch[:, 0], patch[:, 1], look).mean()
        bad = max([matches_look(patch[:, 0], patch[:, 1], w).mean() for w in aim.data["wrong"].get(hunt["want"], [])], default=0.0)
        if good > 0.4 and good > bad: return True
    return False

def floor_beside(hsv, x, feet):
    """The floor left and right of the feet, as lists of pixels."""
    h, w = hsv.shape[:2]
    y0, y1 = int(h * (feet - 0.005)), int(h * (feet + 0.02))
    sides = [hsv[y0:y1, int(max(0, x + w*a)):int(max(0, x + w*b))].reshape(-1, 3) for a, b in ((-0.06, -0.02), (0.02, 0.06))]
    return [p for p in sides if len(p)]

def floor_world(hsv, x, feet):
    """Name of the world whose floor is beside these feet, or None when it looks like none we know."""
    best = (0.4, None)
    for world in set(FLOOR_LOOKS) | set(aim.data["floors"]):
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

def find_feet(hsv):
    """Where the animal under the crosshair ends and bare floor starts (0 to 1), or None.

    Works on animals standing still. Needs 3% of floor in a row, so gaps between legs do not count."""
    h, w = hsv.shape[:2]
    clear = 0
    for y in np.arange(0.50, 0.72, 0.01):
        rows = hsv[int(h*y):int(h*(y+0.01)), int(w*0.43):int(w*0.57)].astype(int)
        n = rows.shape[1]
        under = rows[:, int(n*0.42):int(n*0.58)]
        bare = False
        for a, b in ((0.0, 0.22), (0.78, 1.0)):
            floor = np.median(rows[:, int(n*a):int(n*b)].reshape(-1, 3), axis=0)
            hue = np.abs((under[..., 0] - floor[0] + 90) % 180 - 90)
            bare = bare or ((hue <= 9) & (np.abs(under[..., 1] - floor[1]) <= 50)).mean() > 0.6
        clear = clear + 1 if bare else 0
        if clear == 3: return y - 0.02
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

def why_not(hsv):
    """Why the animal under the crosshair must not be shot, or None when it is good."""
    if is_exact(hunt["want"]):
        feet = find_feet(hsv)
        if feet is None: return "feet not found"
        return None if feet_ok(hsv, hsv.shape[1] / 2, feet) else f"not on {hunt['want']} floor in reach"
    if hunt["floor"] is None: return "floor not found"
    if hunt["travel"] == "top" and hunt["sign"] is None: return "range sign not found"
    feet = find_feet(hsv)
    if feet is None: return "feet not found"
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

def boxes_on_screen(hsv, now, rarities):
    """Boxes to draw over the game: (kind, text, left, top, right, bottom)."""
    h, w = hsv.shape[:2]
    items = [("info", aim_report(hsv), w/2, h*0.90, w/2, h*0.90)]
    for box in hunt["boxes"]:
        x, y = w/2 + box["x"] - hunt["pos"][0], h/2 + box["y"] - hunt["pos"][1]
        if now - box["at"] < 2.0 and np.hypot(x - w/2, y - h/2) < 0.46 * h:
            items.append((box["kind"], box["text"], x - box["w"]/2, y - box["h"]/2, x + box["w"]/2, y + box["h"]/2))
    if hunt["read"]:
        picked = hunt["read"].rsplit(" ", 1)[0] in rarities
        r = 0.06 * h
        items.append(("hit" if picked else "read", hunt["read"], w/2 - r, h/2 - r, w/2 + r, h/2 + r))
    return items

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
    h = hsv.shape[0]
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
    if hunt["glide"] is None: hunt["from"] = None
    ready = now >= hunt["skip"] and hunt["mode"] not in ("probe", "measure")
    seen = find_rarity(hsv, RARITY_SHAPES) if ready else None
    hunt["read"] = f"{seen} {picked_chance(rarities)}%" if seen else None
    if seen in rarities:
        if not hunt["hold"] or hunt["glide"]:    # stop here, even in the middle of a glide
            hunt.update(hold=hunt["hold"] or now, glide=None, wait=now + 0.03, seen=None, mode="visit", feet=0.0, tries=0)
            return f"locking on:{seen}", False
        if hunt["floor"] is None: update_floor(hsv, worlds)
        why = why_not(hsv)
        if why is None and now >= hunt["wait"]:
            if hunt["seen"] == seen:
                hunt.update(seen=None, hold=0.0)
                hunt["shots"] += 1
                if hunt["sign"] is not None and hunt["side"] is not None: aim.met(-hunt["side"], 0.5 - hunt["sign"])
                if hunt["shots"] >= 3:           # shots are not landing, try another animal
                    hunt.update(shots=0, skip=now + 1.0, mode="look", targets=[], feet=None)
                hid_lclick()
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
            mark_checked(now, 6.0, h)
            hunt.update(mode="visit", tries=9, feet=None, targets=not_checked(hunt["targets"], now, h))
    elif hunt["hold"] and now - hunt["hold"] > 1.5:
        hunt.update(hold=0.0, seen=None)
    if hunt["glide"]:
        if glide_step(h): return label, False
        hunt["wait"] = now + 0.05
        if hunt["fresh"]: hunt.update(came=now, fresh=False)     # once per animal, not on every small follow
    if now < hunt["wait"]: return label, False
    if hunt["hold"] and seen in rarities and hunt["mode"] in ("point", "look", "spot"):
        hunt["mode"] = "visit"                   # a picked one is right here, do not look elsewhere
        return f"locking on:{seen}", False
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
        hunt["boxes"] = []
        for a, b, feet, wide, tall in moving_animals(hunt["still"], view, scale):
            if feet_ok(hsv, hsv.shape[1]/2 + a, 0.5 + feet/h):
                good.append((x + a, y + b, (feet - b) / h))
            hunt["boxes"].append({"x": x + a, "y": y + b, "w": wide, "h": tall, "at": now, "text": "not checked", "kind": "new"})
            if not good or good[-1][:2] != (x + a, y + b):
                here = floor_world(hsv, hsv.shape[1]/2 + a, 0.5 + feet/h)
                hunt["boxes"][-1].update(kind="far", text=here if here and here != hunt["want"] else "too far")
        fresh = not_checked(good, now, h)
        for box in hunt["boxes"]:
            for c in hunt["checked"]:
                if (c["x"], c["y"]) == (box["x"], box["y"]): box.update(kind="checked", text=c["text"])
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
        hunt["tries"] = 9
        if on_animal(hsv): mark_checked(now, 1.5, h)      # nothing to read here, come back later
    if hunt["mode"] == "visit":
        if not hunt["targets"]:
            hunt["mode"] = "point"
        else:
            x, y, hunt["feet"] = hunt["targets"].pop(0)
            hunt.update(tries=0, fresh=True)
            scope_move(x - hunt["pos"][0], y - hunt["pos"][1])
    return label, False

def farm_worker():
    last_click_t = 0.0
    need_equip, paw_t = False, 0.0
    walk_t, caught_t, shot_t, sell_t, sell_at = 0.0, 0.0, 0.0, 0.0, None
    walk_kind = None                             # where the next walk starts from
    last_idle = None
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
                    if place: state["boxes"] = (time.time(), place, [("info", text, place[2]/2, place[3]*0.90, place[2]/2, place[3]*0.90)])
                time.sleep(0.1)
            continue
        if not on:
            _hold_w(False); walk_t = 0.0
            with state_lock:
                state["farm_phase"] = "idle"
                state["focused"] = False
            if cfg["show_boxes"] and roblox_focused():       # aiming by hand: still say what it thinks
                shot, ox, oy = grab_frame()
                if shot is not None:
                    hsv = cv2.cvtColor(shot, cv2.COLOR_BGR2HSV)
                    last_idle = None
                    if scope_active(hsv):
                        hunt["world"] = read_world(hsv) or hunt["world"]
                        hunt["want"] = cfg["worlds"][0] if len(cfg["worlds"]) == 1 else hunt["world"]
                        h, w = hsv.shape[:2]
                        last_idle = ((ox, oy, w, h), [("info", aim_report(hsv), w/2, h*0.90, w/2, h*0.90)])
                if last_idle:
                    with state_lock: state["boxes"] = (time.time(), *last_idle)
            time.sleep(0.15); continue
        focused = focus_roblox_window()
        with state_lock: state["focused"] = focused
        if not focused and not cfg.get("ignore_focus"):
            _hold_w(False); walk_t = 0.0
            with state_lock: state["farm_phase"] = "waiting: Roblox not open"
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
            if now - last_click_t < 0.35: return False
            _hold_w(False)
            human_move((xy[0] + ox, xy[1] + oy))
            time.sleep(0.05)
            hid_lclick()
            with state_lock:
                state["clicks"] += 1
                state["farm_phase"] = label
            last_click_t = now
            return True

        walk_from, walk_t = walk_t, 0.0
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
        if cfg["sub_continue"] and find_continue_prompt(hsv):
            _hold_w(False)
            if click_at((w//2, h//2), "continue"): need_equip, paw_t, caught_t, walk_kind = True, 0.0, now, "hatch"
            time.sleep(0.15); continue
        if cfg["sub_shoot"] and scope_active(hsv):
            walk_arrived(now); walk_kind = None
            phase, fired = scope_step(hsv, cfg["rarities"], now, cfg["worlds"])
            with state_lock:
                state["farm_phase"] = phase
                state["clicks"] += fired
                if cfg["show_boxes"]: state["boxes"] = (now, (ox, oy, w, h), boxes_on_screen(hsv, now, cfg["rarities"]))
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
                turn_camera(nav["off"] or 1, 0.4)    # face away, or W walks straight back in
                nav.update(seen=0.0, turns=0, near=False, kind=None, found=None, sure=0)
            time.sleep(0.1); continue
        equip = find_equip_best(hsv)
        if need_equip and equip and cfg["sub_equip"]:
            if click_at(equip, "equip"): need_equip = False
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
                if paw and click_at(paw, "opening pet menu"): paw_t = now
                time.sleep(0.15); continue
            if now - paw_t < 3:
                time.sleep(0.1); continue
            need_equip = False                       # menu never showed, do not click again
        if cfg["sub_walk"]:
            walk_t = walk_from or now
            if now - walk_t > 15:
                with state_lock: state["farm_phase"] = "stuck: resetting character"
                reset_character()
                if nav["kind"]: routes.failed(nav["kind"], nav["tried"])
                walk_t, walk_kind = 0.0, "reset"
                time.sleep(5); continue
            if walk_kind:
                with state_lock: state["farm_phase"] = "turning to where the strip was"
                start_walk(walk_kind); walk_kind = None
                time.sleep(0.1); continue
            phase = walk_step(hsv, now)
            with state_lock: state["farm_phase"] = phase
            time.sleep(0.05); continue
        time.sleep(0.15)

# ---------- UI ----------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# Dark navy and purple
BG        = "#0d0d1a"
SIDE      = "#121225"
CARD      = "#17172c"
PILL      = "#24243f"
EDGE      = "#2a2a4a"
ACCENT    = "#7c5cff"
HOVER     = "#6a49f2"
STOP      = "#d9485f"
ON_GREEN  = "#3ddc84"
WARN      = "#ffb454"
DANGER    = "#ff6b81"
MUTED     = "#9a9abd"
TEXT      = "#f3f2ff"
UI_FONT   = "Segoe UI"
ICON_FONT = "Segoe MDL2 Assets"

def F(size, weight="normal"):
    return (UI_FONT, size, weight) if weight != "normal" else (UI_FONT, size)

class Overlay(tk.Toplevel):
    """Boxes drawn over the game. Clicks go through it and the bot's own pictures leave it out."""
    colors = {"new": "#ffffff", "far": "#8a8aa0", "checked": "#ff6b81", "info": "#c9b8ff", "read": "#ffb454", "hit": "#3ddc84"}

    def __init__(self, app):
        super().__init__(app)
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True, "-transparentcolor", "#010203")
        self.canvas = tk.Canvas(self, bg="#010203", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.hwnd, self.hidden, self.shown, self.place_now = 0, True, False, None
        self.draw()

    def open(self, place):
        x, y, w, h = place
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.deiconify()
        self.update_idletasks()
        self.hwnd = int(self.wm_frame(), 16)
        # see-through for the mouse, never the active window, not in the taskbar
        user32.SetWindowLongW(self.hwnd, -20, user32.GetWindowLongW(self.hwnd, -20) | 0x20 | 0x80000 | 0x08000000 | 0x80)
        # Without hiding from capture the bot would see its own boxes, so then draw nothing.
        self.hidden = bool(user32.SetWindowDisplayAffinity(self.hwnd, 0x11))
        self.place_now = place

    def draw(self):
        with state_lock: at, place, items = state["boxes"]
        want = self.hidden and cfg["show_boxes"] and time.time() - at < 0.4
        if want and (not self.shown or place != self.place_now): self.open(place)
        if not want and self.shown: self.withdraw()
        self.shown = want
        if want and self.hidden:
            self.canvas.delete("all")
            for kind, text, left, top, right, bottom in items:
                color = self.colors[kind]
                info = kind == "info"            # a line of text, no box
                if not info: self.canvas.create_rectangle(left, top, right, bottom, outline=color, width=3 if kind == "hit" else 2)
                label = self.canvas.create_text(left + 4, top - 10, text=text, fill=color, anchor="center" if info else "w",
                                                font=(UI_FONT, 14 if info else 11, "bold"))
                self.canvas.create_rectangle(*self.canvas.bbox(label), fill="#101018", outline="")
                self.canvas.tag_raise(label)
        self.after(40, self.draw)

class App(ctk.CTk):
    pages = (("Farm", "\uE768"), ("2x Circle", "\uE815"), ("Keys", "\uE765"))
    steps = (("sub_walk", "Walk to orange strip"), ("sub_shoot", "Shoot rarities in scope"),
             ("sub_continue", "Click to continue"), ("sub_paw", "Open pet menu"),
             ("sub_equip", "Equip best"), ("sub_sell", "Sell when SELL? pops up"),
             ("ignore_focus", "Run in the background"), ("show_boxes", "Accuracy visuals"))

    def __init__(self):
        super().__init__()
        self.title("Cheating Chuds")
        self.geometry("800x420" + self._saved_spot())
        self.minsize(740, 400)
        self.attributes("-topmost", True)
        self.configure(fg_color=BG)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        side = ctk.CTkFrame(self, fg_color=SIDE, corner_radius=0, width=150)
        side.grid(row=0, column=0, sticky="ns")
        side.pack_propagate(False)
        ctk.CTkLabel(side, text="Cheating Chuds", font=F(16, "bold"), text_color=TEXT
                     ).pack(anchor="w", padx=16, pady=(18, 16))
        self.nav_rows = {}
        for name, icon in self.pages:
            self.nav_rows[name] = self._side_row(side, icon, name, lambda n=name: self.show(n))
        self.update_lbl = ctk.CTkLabel(side, text="", text_color=ON_GREEN, font=F(12, "bold"), height=16)
        self.update_lbl.pack(side="bottom", pady=(0, 10))
        for icon, text, cmd in (("\uE72C", "Reload", self.hard_reload), ("\uE722", "Snap", self.save_snap)):
            self._side_row(side, icon, text, cmd, side="bottom", pady=2)

        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew", padx=18, pady=(14, 12))
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(main, fg_color=BG)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.page_title = ctk.CTkLabel(top, text="", font=F(20, "bold"), text_color=TEXT)
        self.page_title.pack(side="left")
        self.status_pill = ctk.CTkLabel(top, text="idle", fg_color=PILL, corner_radius=12, height=26,
                                        text_color=TEXT, font=F(12, "bold"))
        self.status_pill.pack(side="right")
        self.frames = {}
        for name, _ in self.pages:
            self.frames[name] = ctk.CTkFrame(main, fg_color=BG)
            self.frames[name].grid(row=1, column=0, sticky="nsew")
        self._build_farm(self.frames["Farm"])
        self._build_circle(self.frames["2x Circle"])
        self._build_keys(self.frames["Keys"])
        self.error_lbl = ctk.CTkLabel(main, text="", text_color=DANGER, font=F(12), anchor="w", height=16)
        self.error_lbl.grid(row=2, column=0, sticky="ew")

        self.hidden = False
        self.show("Farm")
        self.overlay = Overlay(self)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(120, self.tick)

    def _saved_spot(self):
        """Where the window was last time, when that is still on a screen."""
        spot = cfg.get("window")
        if isinstance(spot, list) and len(spot) == 2 and all(isinstance(v, int) for v in spot):
            left, top, wide, high = [user32.GetSystemMetrics(k) for k in (76, 77, 78, 79)]
            if left <= spot[0] < left + wide - 200 and top <= spot[1] < top + high - 100:
                return f"+{spot[0]}+{spot[1]}"
        return "+40+40"

    def show(self, page):
        self.frames[page].tkraise()
        self.page_title.configure(text=page)
        for name, parts in self.nav_rows.items():
            for part in parts: part.configure(fg_color=ACCENT if name == page else "transparent")

    # ---- pieces ----
    def _side_row(self, parent, icon, text, cmd, **pack):
        row = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=10, height=38, cursor="hand2")
        row.pack(**{"fill": "x", "padx": 10, "pady": 2, **pack})
        row.pack_propagate(False)
        mark = ctk.CTkLabel(row, text=icon, font=(ICON_FONT, 14), text_color=TEXT, width=20)
        mark.pack(side="left", padx=(12, 10))
        label = ctk.CTkLabel(row, text=text, font=F(13), text_color=TEXT)
        label.pack(side="left")
        for part in (row, mark, label): part.bind("<Button-1>", lambda e: cmd())
        return (row,)

    def _card(self, parent, title, **grid):
        card = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14, border_width=1, border_color=EDGE)
        card.grid(**{"sticky": "nsew", **grid})
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(head, text=title, font=F(14, "bold"), text_color=TEXT, height=20).pack(side="left")
        return card

    def _button(self, parent, text, cmd, accent=False, **size):
        return ctk.CTkButton(parent, text=text, command=cmd, fg_color=ACCENT if accent else PILL,
                             hover_color=HOVER if accent else EDGE, text_color=TEXT,
                             **{"corner_radius": 10, "height": 30, "width": 84, "font": F(12, "bold"), **size})

    # ---- pages ----
    def _build_farm(self, page):
        page.grid_columnconfigure((0, 1), weight=1, uniform="half")
        page.grid_rowconfigure(2, weight=1)
        card = ctk.CTkFrame(page, fg_color=CARD, corner_radius=14, border_width=1, border_color=EDGE)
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
                                           width=60, font=F(12), border_width=1, border_color=EDGE)
            self.drops[key].grid(row=1, column=0, sticky="ew")
            panel = self.panels[key] = ctk.CTkFrame(page, fg_color=CARD, corner_radius=14,
                                                    border_width=1, border_color=ACCENT)
            panel.grid_columnconfigure(tuple(range(5)), weight=1, uniform="chip")
            for i, name in enumerate(names):
                chip = self._button(panel, name, lambda k=key, n=name: self._flip(k, n), width=50, font=F(12),
                                    corner_radius=6)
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
            on = ctk.BooleanVar(value=cfg[key])
            ctk.CTkSwitch(box, text=label, variable=on, font=F(12), text_color=TEXT, progress_color=ACCENT,
                          fg_color=PILL, button_color=TEXT, button_hover_color=TEXT, height=24,
                          command=lambda k=key, v=on: self._save(k, v.get())
                          ).grid(row=i % 4, column=i // 4, sticky="w", pady=3)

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
        self.chips[key, name].configure(fg_color=ACCENT if on else PILL, hover_color=HOVER if on else EDGE)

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
            box = ctk.CTkFrame(row, fg_color=CARD, corner_radius=14, border_width=1, border_color=EDGE)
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
            card = ctk.CTkFrame(page, fg_color=CARD, corner_radius=14, border_width=1, border_color=EDGE)
            card.grid(row=i, column=0, sticky="ew", pady=(0, 8))
            ctk.CTkLabel(card, text=label, text_color=TEXT, font=F(14, "bold")).pack(side="left", padx=16, pady=12)
            self._button(card, "Clear", lambda f=feat: self.clear_key(f)).pack(side="right", padx=(6, 14))
            self._button(card, "Change", lambda f=feat: self.start_rebind(f), accent=True).pack(side="right", padx=6)
            self.key_labels[feat] = ctk.CTkLabel(card, text=cfg[feat] or "none", fg_color=PILL, corner_radius=8,
                                                 width=90, height=30, text_color=TEXT, font=F(12, "bold"))
            self.key_labels[feat].pack(side="right", padx=6)
        self.rebind_lbl = ctk.CTkLabel(page, text="Teach: scope in with one world picked, put the crosshair on bare floor, press the key.",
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
        if self.state() == "normal": self._save("window", [self.winfo_x(), self.winfo_y()])
        self.destroy()

    def tick(self):
        with state_lock:
            hov = state["hover_on"]; farm = state["farm_on"]
            foc = state["focused"]; det = state["detected"]
            ph = state["farm_phase"]
            clks = state["clicks"]; err = state["error"]
        for btn, on in ((self.farm_btn, farm), (self.hover_btn, hov)):
            btn.configure(text="Stop" if on else "Start", fg_color=STOP if on else ACCENT,
                          hover_color="#c23b51" if on else HOVER)
        self.farm_phase_lbl.configure(text=ph, text_color=TEXT if farm else MUTED)
        if not hov: text, color = "off", MUTED
        elif not foc: text, color = "can't find Roblox, open the game", WARN
        elif det: text, color = "on the circle", ON_GREEN
        else: text, color = "watching for the next one", TEXT
        self.hover_state.configure(text=text, text_color=color)
        for label, value in zip(self.stats, coach.stats(time.time())): label.configure(text=value)
        self.error_lbl.configure(text=err)
        self.update_lbl.configure(text="Update available" if state["update"] else "")
        running = hov or farm
        self.status_pill.configure(text=f"running, {clks} clicks" if running else "idle",
                                   fg_color=ACCENT if running else PILL)
        if running != self.hidden:
            # The window stays on top of the game, so keep it out of the bot's own pictures while it runs.
            self.hidden = running
            user32.SetWindowDisplayAffinity(user32.GetParent(self.winfo_id()), 0x11 if running else 0)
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
    kb.Listener(on_press=on_key).start()
    ms.Listener(on_click=on_click).start()
    threading.Thread(target=keep_running, args=(hover_worker,), daemon=True).start()
    threading.Thread(target=keep_running, args=(farm_worker,), daemon=True).start()
    threading.Thread(target=keep_running, args=(update_worker,), daemon=True).start()
    App().mainloop()
    stop_flag.set()

if __name__ == "__main__":
    main()
