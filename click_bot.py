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
RARITY_RANGES = {
    "Common":    (np.array([0, 0, 200]),    np.array([180, 30, 255])),   # white/gray
    "Uncommon":  (np.array([40, 150, 150]), np.array([75, 255, 255])),   # green
    "Rare":      (np.array([95, 180, 180]), np.array([115, 255, 255])),  # blue
    "Epic":      (np.array([125, 150, 150]), np.array([150, 255, 255])), # purple
    "Legendary": (np.array([20, 180, 200]), np.array([35, 255, 255])),   # yellow/gold
    "Mythic":    (np.array([0, 180, 180]),  np.array([10, 255, 255])),   # red
    "Secret":    (np.array([0, 0, 0]),      np.array([0, 0, 0])),        # rainbow, skip
    "Ancient":   (np.array([13, 75, 150]), np.array([22, 200, 235])),    # tan
    "Divine":    (np.array([155, 45, 190]), np.array([168, 140, 255])),  # pink
    "Ethereal":  (np.array([128, 55, 190]), np.array([137, 135, 255])),  # lavender
    "Cosmic":    (np.array([80, 150, 180]), np.array([95, 255, 255])),   # cyan/teal
    "Eternal":   (np.array([110, 180, 150]), np.array([125, 255, 255])), # deep blue
    "Ascended":  (np.array([85, 50, 220]),  np.array([105, 180, 255])),  # ice blue
    "Infinite":  (np.array([170, 180, 100]), np.array([180, 255, 200])), # dark red
}
ORANGE_STRIP = (np.array([13, 120, 195]), np.array([26, 255, 255]))
EQUIP_GREEN  = (np.array([42, 110, 150]), np.array([62, 255, 255]))
PAW_ORANGE   = (np.array([15, 160, 200]), np.array([30, 255, 255]))
PAW_BLUE     = (np.array([100, 200, 180]), np.array([115, 255, 255]))

def find_purple_circle(hsv):
    LOW  = np.array([125,  70,  70])
    HIGH = np.array([160, 255, 255])
    m = cv2.inRange(hsv, LOW, HIGH)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN,  np.ones((3,3), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5,5), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_a = None, 0
    for c in cnts:
        a = cv2.contourArea(c)
        if a < 300 or a > 80000: continue
        p = cv2.arcLength(c, True)
        if p == 0: continue
        if 4*np.pi*a/(p*p) < 0.45: continue
        x, y, bw, bh = cv2.boundingRect(c)
        if bh == 0 or bw == 0: continue
        if not (0.75 < bw/bh < 1.35): continue
        if a / (bw*bh) < 0.55: continue
        if a > best_a:
            M = cv2.moments(c)
            if M["m00"] == 0: continue
            best_a = a
            best = (int(M["m10"]/M["m00"]), int(M["m01"]/M["m00"]))
    return best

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
            return (y + bh/2) / h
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

def floor_hue(hsv, top, bottom):
    """Main floor colour between two heights (0 to 1), or None if there is no clear one."""
    h, w = hsv.shape[:2]
    band = hsv[int(h*top):int(h*bottom), int(w*0.34):int(w*0.66)].reshape(-1, 3)
    hues = band[(band[:, 1] > 60) & (band[:, 2] > 60)][:, 0]
    if len(hues) < 0.3 * max(1, len(band)): return None
    count = np.bincount(hues, minlength=180)
    near = sum(np.roll(count, k) for k in range(-4, 5))
    best = int(near.argmax())
    return best if near[best] > 0.35 * len(band) else None

def on_floor(patch, hue):
    """Share of a patch that has this floor colour."""
    if patch.size == 0: return 0.0
    off = np.abs((patch[..., 0].astype(int) - hue + 90) % 180 - 90)
    return float(((off <= 7) & (patch[..., 1] > 60)).mean())

def find_rarity(hsv, enabled):
    # The game labels only the animal under the crosshair, just above centre.
    h, w = hsv.shape[:2]
    x0, x1 = int(w*0.465), int(w*0.535)
    roi = hsv[int(h*0.40):int(h*0.492), x0:x1]
    dark = (roi[..., 2] < 50).astype(np.uint8)
    outlined = cv2.dilate(dark, np.ones((9, 9), np.uint8))
    mid = roi.shape[1] // 2
    best, best_n = None, 0
    for name, (low, high) in RARITY_RANGES.items():
        if not high.any(): continue                  # Secret = rainbow, skip
        m = cv2.inRange(roi, low, high) & (outlined * 255)
        left, right = cv2.countNonZero(m[:, :mid]), cv2.countNonZero(m[:, mid:])
        if min(left, right) > 120 * (w / 1920) ** 2 and left + right > best_n:
            best, best_n = name, left + right
    return best if best in enabled else None

# ---------- config ----------
DEFAULT_CFG = {
    "hover_key":    "",
    "farm_key":     "",
    "sub_shoot":    True,
    "sub_continue": True,
    "sub_paw":      True,
    "sub_equip":    True,
    "sub_walk":     True,
    "sub_sell":     True,
    "ignore_focus": False,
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

# ---------- workers ----------
def hover_worker():
    prev, stable = None, 0
    while not stop_flag.is_set():
        with state_lock:
            on = state["hover_on"]
        if not on:
            with state_lock:
                state["focused"] = False
                state["detected"] = False
            time.sleep(0.1); continue
        focused = focus_roblox_window()
        with state_lock: state["focused"] = focused
        if not focused:
            with state_lock: state["detected"] = False
            time.sleep(0.2); continue
        shot, ox, oy = grab_frame()
        if shot is None: time.sleep(0.15); continue
        hsv = cv2.cvtColor(shot, cv2.COLOR_BGR2HSV)
        with state_lock:
            state["last_shot"] = shot
            state["last_hsv"]  = hsv
        if modal_open(hsv):
            with state_lock: state["detected"] = False
            time.sleep(0.15); continue
        hit = find_purple_circle(hsv)
        with state_lock: state["detected"] = hit is not None
        if hit is None: stable = 0
        elif prev is None: stable = 1
        elif abs(hit[0]-prev[0]) < 60 and abs(hit[1]-prev[1]) < 60: stable += 1
        else: stable = 1
        prev = hit
        if hit: hit = (hit[0] + ox, hit[1] + oy)
        if hit and stable >= 2:
            cx, cy = cursor()
            if abs(cx - hit[0]) > 25 or abs(cy - hit[1]) > 25:
                human_move((hit[0] + random.randint(-3, 3),
                            hit[1] + random.randint(-3, 3)))
            else:
                hid_move(1, 0); time.sleep(0.01); hid_move(-1, 0)
        time.sleep(0.15)

def _hold_key(key):
    """Hold W or S, or nothing."""
    if walk_held["on"] and walk_held["key"] != key:
        kbd.release(walk_held["key"]); walk_held["on"] = False
    if key and not walk_held["on"]:
        kbd.press(key); walk_held.update(on=True, key=key)

def _hold_w(on): _hold_key("w" if on else None)

nav = {"seen": 0.0, "off": 0.0, "turns": 0, "near": False}

def turn_camera(direction, seconds):
    k = KbKey.right if direction > 0 else KbKey.left
    kbd.press(k); time.sleep(seconds); kbd.release(k)

def reset_character():
    """Roblox's own shortcut: menu, Reset Character, confirm."""
    _hold_w(False)
    if not roblox_focused(): return
    for key, wait in ((KbKey.esc, 0.6), ("r", 0.5), (KbKey.enter, 0.5)):
        kbd.press(key); time.sleep(0.06); kbd.release(key); time.sleep(wait)
    nav.update(seen=0.0, off=0.0, turns=0, near=False)

def walk_step(hsv, now):
    """Walk onto the orange ledge, which opens the scope. Returns the phase."""
    w = hsv.shape[1]
    strip = find_orange_strip(hsv)
    if strip:
        off = strip[0] / w - 0.5
        near = strip[1] > hsv.shape[0] * 0.6
        nav.update(seen=now, off=off, turns=0, near=near)
        if abs(off) > 0.06 and strip[1] < hsv.shape[0] * 0.82: turn_camera(off, min(0.25, abs(off) * 0.6))
        _hold_w(near or abs(off) < 0.3)
        return "walk: to orange strip"
    if now - nav["seen"] < (5.0 if nav["near"] else 2.0) and (nav["near"] or abs(nav["off"]) < 0.3):
        # The ledge slides under the character just before the scope opens.
        _hold_w(True)
        return "walk: stepping on"
    nav["turns"] += 1
    if nav["turns"] % 30 == 0:
        _hold_w(True); time.sleep(0.8)           # full circle, nothing seen: move on
    _hold_w(False)
    turn_camera(nav["off"] or 1, 0.12)
    return "search: looking for strip"

sign_heights = (0.40, 0.36, 0.32)   # where to hold the MAX RANGE sign; smaller aims lower
WALL_BELOW_SIGN = 0.08              # the range wall meets the floor this far under its sign
look_points = (0.0, 0.3, -0.3)      # where to look, in scope widths from the start
scope_side = 360

def new_hunt():
    return {"mode": "probe", "wait": 0.0, "gain": 1.0, "probe": 30, "still": None,
            "pos": [0.0, 0.0], "targets": [], "look": 0, "seen": None, "shots": 0, "skip": 0.0,
            "travel": "up", "world": None, "since": 0.0, "last": 0.0, "knob": 0.0,
            "glide": None, "sign": None, "floor": None}

hunt = new_hunt()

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
    m = cv2.dilate(m, np.ones((9, 9), np.uint8))
    if m.mean() > 0.5: return []                 # the whole view moved, not the animals
    n, _, stats, centres = cv2.connectedComponentsWithStats(m)
    c = scope_side / 2
    found = [((x - c) * scale, (y - c) * scale, (st[1] + st[3] - 4 - c) * scale) for (x, y), st in zip(centres[1:], stats[1:])
             if st[cv2.CC_STAT_AREA] > 120]
    return sorted(found, key=lambda t: t[0]**2 + t[1]**2)[:6]

def scope_move(dx, dy):
    """Start a smooth glide by this many real screen pixels."""
    hunt["glide"] = [dx, dy]

def glide_step(height):
    """One small part of the glide: quick at first, easing to a stop."""
    dx, dy = hunt["glide"]
    left = (dx*dx + dy*dy) ** 0.5
    step = min(left, max(4.0, min(left * 0.3, height * 0.05)))
    mx, my = [round(v * step / max(left, 1e-6) / hunt["gain"]) for v in (dx, dy)]
    if mx or my:
        hid_move(mx, my)
        mx, my = mx * hunt["gain"], my * hunt["gain"]
        hunt["pos"][0] += mx; hunt["pos"][1] += my
        if hunt["sign"] is not None: hunt["sign"] -= my / height
        hunt["glide"] = [dx - mx, dy - my]
        return True
    hunt["glide"] = None
    return False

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
            # shortcut: the last worlds have no range wall, add new ones here
            hunt.update(travel="there" if here in ("Alien Planet", "Subzero") else "top", knob=knob, since=now)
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

def in_world(hsv):
    """True when what is under the crosshair can be hit and stands on the wanted floor."""
    if hunt["travel"] == "top" and (hunt["sign"] is None or hunt["sign"] + WALL_BELOW_SIGN > 0.51):
        return False                             # may be standing behind the range wall
    if hunt["floor"] is None: return False
    h, w = hsv.shape[:2]
    beside = [hsv[int(h*0.52):int(h*0.60), int(w*a):int(w*b)] for a, b in ((0.42, 0.47), (0.53, 0.58))]
    return max(on_floor(p, hunt["floor"]) for p in beside) > 0.3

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
    label = f"scope: checking {hunt['world'] or 'animals'}"

    sign = max_range_height(hsv) if hunt["glide"] is None else None
    if sign is not None: hunt["sign"] = sign
    name = find_rarity(hsv, rarities) if now >= hunt["skip"] else None
    if name and in_world(hsv):
        if hunt["glide"]:                        # passing over a good one: stop on it
            hunt.update(glide=None, seen=None, wait=now + 0.04)
            return f"locking on:{name}", False
        if now < hunt["wait"]: return f"locking on:{name}", False
        if hunt["seen"] == name:
            hunt["seen"] = None
            hunt["shots"] += 1
            if hunt["shots"] >= 3:               # shots are not landing, try another animal
                hunt.update(shots=0, skip=now + 1.0, mode="look", targets=[])
            hid_lclick()
            return f"shoot:{name}", True
        hunt["seen"] = name
        return f"locking on:{name}", False
    if hunt["seen"]: hunt.update(seen=None, mode="look", targets=[])   # it walked off, find it again
    if hunt["glide"]:
        if glide_step(h): return label, False
        hunt["wait"] = now + 0.05
    if now < hunt["wait"]: return label, False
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
        if moved > 6 and sure > 0.05:
            hunt.update(gain=moved / hunt["probe"], pos=[moved, 0.0], mode="point")
        elif hunt["probe"] < 200:
            hunt.update(probe=hunt["probe"] * 2, mode="probe")
        else:
            hunt.update(gain=1.0, mode="point")
    elif mode == "point":
        x = look_points[hunt["look"] % len(look_points)] * scope_side * scale - hunt["pos"][0]
        turn = hunt["look"] // len(look_points) % len(sign_heights)
        if hunt["travel"] == "there":            # no wall here, look slightly down into the world
            y = (0.03, 0.07, 0.11)[turn] * h - hunt["pos"][1]
        elif hunt["sign"] is not None:
            y = (hunt["sign"] - sign_heights[turn]) * h
        else:                                    # sign not found yet, look around for it
            y = (0.0, 0.10, -0.10)[hunt["look"] % 3] * h - hunt["pos"][1]
            x = -hunt["pos"][0]
        scope_move(x, float(np.clip(y, -0.25*h, 0.25*h)))
        hunt.update(look=hunt["look"] + 1, mode="look")
    elif mode == "look":
        near = 0.54 if hunt["travel"] == "there" else (hunt["sign"] or 0.40) + WALL_BELOW_SIGN + 0.05
        hue = floor_hue(hsv, near, near + 0.06)
        if hue is not None: hunt["floor"] = hue
        hunt.update(still=view, mode="spot", wait=now + 0.10)
    elif mode == "spot":
        x, y = hunt["pos"]
        wall = -0.5*h if hunt["travel"] == "there" or hunt["sign"] is None \
               else (hunt["sign"] + WALL_BELOW_SIGN - 0.5) * h
        good = []
        for a, b, feet in moving_animals(hunt["still"], view, scale):
            cx, fy = int(hsv.shape[1]/2 + a), int(h/2 + feet)
            under = hsv[max(0, fy):fy + int(h*0.03), max(0, cx - int(h*0.04)):cx + int(h*0.04)]
            if feet > wall and hunt["floor"] is not None and on_floor(under, hunt["floor"]) > 0.4:
                good.append((x + a, y + b))
        hunt.update(targets=good, mode="visit")
    if hunt["mode"] == "visit":
        if not hunt["targets"]:
            hunt["mode"] = "point"
        else:
            x, y = hunt["targets"].pop(0)
            scope_move(x - hunt["pos"][0], y - hunt["pos"][1])
    return label, False

def farm_worker():
    last_click_t = 0.0
    need_equip, paw_t = False, 0.0
    walk_t, caught_t, sell_t, sell_at = 0.0, 0.0, 0.0, None
    while not stop_flag.is_set():
        with state_lock:
            on = state["farm_on"]
        if not on:
            _hold_w(False); walk_t = 0.0
            with state_lock:
                state["farm_phase"] = "idle"
                state["focused"] = False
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
            if click_at((w//2, h//2), "continue"): need_equip, paw_t, caught_t = True, 0.0, now
            time.sleep(0.15); continue
        if cfg["sub_shoot"] and scope_active(hsv):
            phase, fired = scope_step(hsv, cfg["rarities"], now, cfg["worlds"])
            with state_lock:
                state["farm_phase"] = phase
                state["clicks"] += fired
            if fired: last_click_t = caught_t = now
            time.sleep(0.6 if fired else 0.005); continue
        leave = find_leave_button(hsv)
        if leave:
            if click_at(leave, "leaving training area"):
                time.sleep(0.8)
                turn_camera(nav["off"] or 1, 0.4)    # face away, or W walks straight back in
                nav.update(seen=0.0, turns=0, near=False)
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
                walk_t = 0.0
                time.sleep(5); continue
            phase = walk_step(hsv, now)
            with state_lock: state["farm_phase"] = phase
            time.sleep(0.05); continue
        time.sleep(0.15)

# ---------- UI ----------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# macOS Big-Sur palette
BG        = "#1c1c1e"
CARD      = "#2c2c2e"
PILL      = "#3a3a3c"
ACCENT    = "#0a84ff"
ON_GREEN  = "#30d158"
WARN      = "#ff9f0a"
DANGER    = "#ff453a"
MUTED     = "#8e8e93"
TEXT      = "#f2f2f7"
UI_FONT   = "Segoe UI"
MONO_FONT = "Consolas"

def F(size, weight="normal"):
    return (UI_FONT, size, weight) if weight != "normal" else (UI_FONT, size)

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Cheating Chuds")
        self.geometry("400x640+40+40")
        self.attributes("-topmost", True)
        self.configure(fg_color=BG)

        # title bar: traffic lights + name + status pill
        header = ctk.CTkFrame(self, fg_color=BG, corner_radius=0, height=38)
        header.pack(fill="x", padx=12, pady=(10, 4))
        ctk.CTkLabel(header, text="Cheating Chuds",
                     font=F(14, "bold"), text_color=TEXT).pack(side="left", padx=4)
        self.status_pill = ctk.CTkLabel(header, text="  idle  ",
                                        fg_color=PILL, corner_radius=12,
                                        text_color=TEXT, font=F(11, "bold"))
        self.status_pill.pack(side="right")

        # segmented control
        self.tabs = ctk.CTkTabview(self,
            fg_color=BG, border_color=BG,
            segmented_button_fg_color=CARD,
            segmented_button_selected_color=ACCENT,
            segmented_button_selected_hover_color=ACCENT,
            segmented_button_unselected_color=CARD,
            segmented_button_unselected_hover_color=PILL,
            text_color=TEXT, corner_radius=14)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(2, 8))
        self.tabs.add("Main"); self.tabs.add("Farm"); self.tabs.add("Keys")
        self._build_main(self.tabs.tab("Main"))
        self._build_farm(self.tabs.tab("Farm"))
        self._build_keys(self.tabs.tab("Keys"))

        footer = ctk.CTkFrame(self, fg_color=BG, height=40)
        footer.pack(fill="x", padx=12, pady=(0, 10))
        self._icon_btn(footer, "Snap",   self.save_snap).pack(side="left")
        self._icon_btn(footer, "Reload", self.hard_reload).pack(side="left", padx=6)
        self.error_lbl = ctk.CTkLabel(footer, text="", text_color=DANGER, font=F(11),
                                      wraplength=180, justify="left")
        self.error_lbl.pack(side="left", padx=4)

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(120, self.tick)

    # small pill button helper
    def _icon_btn(self, parent, text, cmd, accent=False):
        return ctk.CTkButton(parent, text=text, command=cmd,
            fg_color=ACCENT if accent else PILL,
            hover_color=ACCENT if accent else "#48484a",
            text_color=TEXT, corner_radius=10, height=28, width=86,
            font=F(11, "bold"))

    def _section(self, parent, title):
        ctk.CTkLabel(parent, text=title.upper(),
                     font=F(10, "bold"), text_color=MUTED
                     ).pack(anchor="w", padx=10, pady=(10, 4))
        card = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14)
        card.pack(fill="x", padx=4, pady=(0, 6))
        return card

    def _big_toggle(self, parent, cmd):
        return ctk.CTkButton(parent, text="OFF", command=cmd,
            fg_color=PILL, hover_color="#48484a",
            text_color=TEXT, corner_radius=12, height=52,
            font=F(17, "bold"))

    def _build_main(self, root):
        card = self._section(root, "2× Purple Hover")
        self.hover_btn = self._big_toggle(card, self.btn_hover)
        self.hover_btn.pack(fill="x", padx=12, pady=12)
        self.hover_state = ctk.CTkLabel(card, text="waiting",
                                        text_color=MUTED, font=F(11))
        self.hover_state.pack(pady=(0, 12))

    def _build_farm(self, tab):
        root = self.farm_scroll = ctk.CTkScrollableFrame(tab, fg_color=BG, scrollbar_button_color=PILL)
        root.pack(fill="both", expand=True)
        card = self._section(root, "Auto Farm")
        self.farm_btn = self._big_toggle(card, self.btn_farm)
        self.farm_btn.pack(fill="x", padx=12, pady=(12, 8))
        self.farm_phase_lbl = ctk.CTkLabel(card, text="idle",
            fg_color=PILL, corner_radius=10, height=28,
            text_color=ACCENT, font=F(12, "bold"))
        self.farm_phase_lbl.pack(fill="x", padx=12, pady=(0, 12))

        box = self._section(root, "Sub-features")
        self.ignore_focus_var = ctk.BooleanVar(value=cfg.get("ignore_focus", False))
        ctk.CTkCheckBox(box, text="Run when Roblox not focused (debug)",
            variable=self.ignore_focus_var, text_color=TEXT, font=F(11),
            fg_color=ACCENT, hover_color=ACCENT,
            command=lambda: self._save_sub("ignore_focus", self.ignore_focus_var.get())
            ).pack(anchor="w", padx=14, pady=(10, 4))
        self.sub_vars = {}
        for key, label in [("sub_walk","Walk to orange strip"),
                           ("sub_shoot","Shoot rarities in scope"),
                           ("sub_continue","Click to Continue / Skip"),
                           ("sub_paw","Click paw button"),
                           ("sub_equip","Click Equip Best"),
                           ("sub_sell","Sell when SELL? pops up")]:
            v = ctk.BooleanVar(value=cfg[key])
            self.sub_vars[key] = v
            ctk.CTkCheckBox(box, text=label, variable=v,
                text_color=TEXT, font=F(11),
                fg_color=ACCENT, hover_color=ACCENT,
                command=lambda k=key, vv=v: self._save_sub(k, vv.get())
                ).pack(anchor="w", padx=14, pady=2)
        ctk.CTkLabel(box, text="", height=4).pack()

        self.rare_vars = self._tick_list(root, "Target rarities", RARITY_RANGES, "rarities")
        self.world_vars = self._tick_list(root, "Worlds (none ticked = best one)", WORLD_SHAPES, "worlds")

    def _tick_list(self, root, title, names, key):
        box = ctk.CTkFrame(self._section(root, title), fg_color=CARD)
        box.pack(fill="x", padx=8, pady=8)
        box.grid_columnconfigure((0, 1), weight=1)
        ticks = {n: ctk.BooleanVar(value=(n in cfg[key])) for n in names}
        for i, name in enumerate(names):
            ctk.CTkCheckBox(box, text=name, variable=ticks[name],
                text_color=TEXT, font=F(11),
                fg_color=ACCENT, hover_color=ACCENT,
                command=lambda: self._save_sub(key, [n for n, v in ticks.items() if v.get()])
                ).grid(row=i//2, column=i%2, sticky="w", padx=8, pady=3)
        return ticks

    def _build_keys(self, root):
        ctk.CTkLabel(root, text="Click Rebind, then press any key or mouse button.",
                     text_color=MUTED, font=F(11)).pack(pady=(14, 8))
        self.key_labels = {}
        for feat, label in [("hover_key", "2× Purple Hover"),
                            ("farm_key",  "Auto Farm")]:
            row = ctk.CTkFrame(root, fg_color=CARD, corner_radius=12)
            row.pack(fill="x", padx=4, pady=6)
            row.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(row, text=label, text_color=TEXT,
                         font=F(12, "bold")).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 4))
            lbl = ctk.CTkLabel(row, text=cfg[feat] or "—",
                               fg_color=PILL, corner_radius=8, width=84, height=24,
                               text_color=TEXT, font=(MONO_FONT, 11))
            lbl.grid(row=0, column=1, columnspan=2, sticky="e", padx=12, pady=(12, 4))
            self.key_labels[feat] = lbl
            self._icon_btn(row, "Rebind", lambda f=feat: self.start_rebind(f), accent=True
                ).grid(row=1, column=2, padx=(4, 12), pady=(4, 12))
            self._icon_btn(row, "Clear",  lambda f=feat: self.clear_key(f)
                ).grid(row=1, column=1, pady=(4, 12))
        self.rebind_lbl = ctk.CTkLabel(root, text="", text_color=WARN, font=F(11))
        self.rebind_lbl.pack(pady=10)

    # ---- actions ----
    def btn_hover(self):
        toggle_hover()
    def btn_farm(self):
        toggle_farm()
    def _save_sub(self, key, val):
        cfg[key] = val; save_cfg(cfg)
    def clear_key(self, feat):
        cfg[feat] = ""; save_cfg(cfg); rebuild_hotkeys()
        self.key_labels[feat].configure(text="—")
    def start_rebind(self, feat):
        with _listener_lock:
            if _hotkey_mode["rebinding"]: return    # already waiting
            _hotkey_mode["rebinding"] = True
        self.rebind_lbl.configure(text=f"press any key or mouse button for {feat}...")
        listeners = {}
        done = {"v": False}
        def finish(s):
            if done["v"]: return
            done["v"] = True
            with _listener_lock:
                _hotkey_mode["rebinding"] = False
            cfg[feat] = s; save_cfg(cfg); rebuild_hotkeys()
            self.key_labels[feat].configure(text=s)
            self.rebind_lbl.configure(text=f"bound to {feat}: {s}")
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
            bgr = state["last_shot"]; hsv = state["last_hsv"]
        if bgr is None: return
        cv2.imwrite(os.path.join(d, f"shot_{ts}.png"), bgr)
        for name, (low, high) in RARITY_RANGES.items():
            cv2.imwrite(os.path.join(d, f"mask_{name}_{ts}.png"),
                        cv2.inRange(hsv, low, high))

    def hard_reload(self):
        import subprocess
        cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
        subprocess.Popen(cmd, creationflags=0x00000010,   # CREATE_NEW_CONSOLE
                         env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
        self.on_close()

    def on_close(self):
        stop_flag.set()
        _hold_w(False)
        self.destroy()

    def tick(self):
        with state_lock:
            hov = state["hover_on"]; farm = state["farm_on"]
            foc = state["focused"]; det = state["detected"]
            ph = state["farm_phase"]
            clks = state["clicks"]; err = state["error"]
        self.hover_btn.configure(
            text="ON" if hov else "OFF",
            fg_color="#16a34a" if hov else PILL)
        self.farm_btn.configure(
            text="ON" if farm else "OFF",
            fg_color="#16a34a" if farm else PILL)
        if hov:
            if not foc:
                self.hover_state.configure(text="can't find Roblox, open the game", text_color="#888")
            elif det:
                self.hover_state.configure(text="hovering purple button", text_color="#39d353")
            else:
                self.hover_state.configure(text="armed, scanning", text_color="#2aa0ff")
        else:
            self.hover_state.configure(text="off", text_color="#777")
        color = "#39d353" if any(w in ph for w in ("walk","equip","paw","continue","shoot")) \
                else "#f0a030" if "search" in ph or "scan" in ph \
                else "#ff5555" if "no roblox" in ph \
                else "#2aa0ff"
        self.farm_phase_lbl.configure(text=f"{ph}   ({clks} clicks)", text_color=color)
        self.error_lbl.configure(text=err)
        running = hov or farm
        self.status_pill.configure(
            text="running" if running else "idle",
            fg_color="#16a34a" if running else "#2a2a33")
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

def main():
    rebuild_hotkeys()
    kb.Listener(on_press=on_key).start()
    ms.Listener(on_click=on_click).start()
    threading.Thread(target=keep_running, args=(hover_worker,), daemon=True).start()
    threading.Thread(target=keep_running, args=(farm_worker,), daemon=True).start()
    App().mainloop()
    stop_flag.set()

if __name__ == "__main__":
    main()
