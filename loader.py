import os
import sys
import traceback
import urllib.request
import tempfile
import runpy

UPDATE_URL = "https://raw.githubusercontent.com/B0LLASS/ClickBot/main/click_bot.py"

# Ensure PyInstaller bundles every runtime dep click_bot.py needs.
import numpy, cv2, bettercam, customtkinter, psutil           # noqa: F401
import pynput, pynput.keyboard, pynput.mouse                  # noqa: F401
import comtypes                                               # noqa: F401
import ctypes, ctypes.wintypes                                # noqa: F401
import json, time, threading, random                          # noqa: F401
import tkinter                                                # noqa: F401

def app_dir():
    base = os.environ.get("APPDATA") or tempfile.gettempdir()
    d = os.path.join(base, "ClickBot")
    os.makedirs(d, exist_ok=True)
    return d

def fetch_latest(dest):
    try:
        req = urllib.request.Request(UPDATE_URL, headers={"User-Agent": "ClickBot"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read()
        compile(data, dest, "exec")   # keep the last good copy if a push is broken
        tmp = dest + ".new"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
        return True
    except Exception:
        traceback.print_exc()
        return False

def run_script(path):
    os.chdir(os.path.dirname(path))
    sys.argv = [path]
    runpy.run_path(path, run_name="__main__")

def main():
    exe_dir = os.path.dirname(os.path.abspath(sys.argv[0] or __file__))
    local = os.path.join(exe_dir, "click_bot.py")
    if os.path.exists(local):
        # dev mode: edit next to loader.py, no update
        run_script(local); return
    cached = os.path.join(app_dir(), "click_bot.py")
    fetched = fetch_latest(cached)
    if not os.path.exists(cached):
        msg = ("Could not fetch click_bot.py and no cached copy found.\n"
               f"URL: {UPDATE_URL}\n"
               "Check your internet, then try again.")
        try:
            import tkinter.messagebox as mb
            mb.showerror("Cheating Chuds", msg)
        except Exception:
            print(msg); input("Press Enter to exit...")
        return
    run_script(cached)

if __name__ == "__main__":
    main()
