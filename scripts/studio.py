"""Launch Resume Studio.

    python scripts/studio.py --window                                 # native window (what Resume Studio.exe does)
    python scripts/studio.py                                          # in the browser
    python scripts/studio.py --data path/to/resume.yaml --port 9000 --no-browser

The data file defaults to <skill>/data/resume.yaml (git-ignored), with everything else of the user's beside it.
Only one UI runs per data file: launching again brings the existing one to front.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.request
import webbrowser

import _bootstrap
from _bootstrap import LOCAL, PREFS_DIR, ROOT, reexec_in_venv, resolve_data, splash_done

ICON = ROOT / "assets" / "icon.ico"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--window", action="store_true", help="open a native window instead of the browser")
    return ap.parse_args()


def show_startup_error(exc: BaseException) -> None:
    """Window launches have no console: show the error instead of vanishing."""
    import traceback
    import tkinter as tk
    from tkinter import messagebox

    splash_done()   # the launcher's startup window gives way to the error
    log = LOCAL / "last-error.txt"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(traceback.format_exception(exc)), encoding="utf-8")
    tk.Tk().withdraw()
    from _bootstrap import _t
    messagebox.showerror("Resume Studio", _t("Couldn't start: {error}\n\nDetails: {log}", error=exc, log=log))


def set_app_id() -> None:
    """Own taskbar button and icon, instead of being grouped under pythonw.exe."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RuiquanQiao.ResumeStudio")


def focus_existing(url: str) -> None:
    try:
        req = urllib.request.Request(url + "api/focus", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=2).read()
    except OSError:
        webbrowser.open(url)


def give_way(url: str, still_there) -> bool:
    """Ask the browser-served instance at `url` to stop; True once it has (it answers within a second or two)."""
    import time
    try:
        req = urllib.request.Request(url + "api/yield", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        if not json.loads(urllib.request.urlopen(req, timeout=5).read() or b"{}").get("ok"):
            return False
    except (OSError, ValueError):
        return not still_there()
    end = time.monotonic() + 20   # local: its chats and watchers close, then the port is free
    while time.monotonic() < end:
        if not still_there():
            return True
        time.sleep(0.2)
    return False


def settle_data(data, running_instance):
    """Data an older version left loose in the skill's folder (resume.yaml, resume-studio-data/, exports/ among the
    code) moves into <skill>/data/ before the window opens on it. Not while a window has it open (that one keeps it;
    the next start moves it), and not when the move fails: then it stays where it is, and still opens."""
    from resume.datafolder import move_home
    from resume.service import Studio

    if data != _bootstrap.LEGACY_DATA or _bootstrap.DEFAULT_DATA.exists():
        return data
    store = Studio(data).store
    if running_instance(store.cache_dir / "server.json", {"app": "resume-studio", "data": str(store.path)}):
        return data
    try:
        new = move_home(data, _bootstrap.DATA_HOME)
    except (OSError, ValueError) as e:
        print(f"  the data stays in {data.parent}: moving it into {_bootstrap.DATA_HOME} failed ({e})")
        return data
    print(f"  the data moved into its own folder: {_bootstrap.DATA_HOME}")
    return new


def main() -> None:
    args = parse_args()
    reexec_in_venv(windowed=args.window, detach=args.window)

    from core.server import running_instance
    from resume.app import create_app
    from resume.service import Studio

    data = resolve_data(args.data)
    if not args.data and not os.environ.get("RESUME_STUDIO_DATA"):
        data = settle_data(data, running_instance)
    probe = Studio(data)
    state_file = probe.store.cache_dir / "server.json"
    expect = {"app": "resume-studio", "data": str(probe.store.path)}
    url = running_instance(state_file, expect)
    if url and args.window and not running_instance(state_file, {**expect, "window": True}):
        # the exe always opens its own window: one served to a browser on this data file gives way to it
        url = None if give_way(url, lambda: running_instance(state_file, expect)) else url
    if url:
        print(f"  already running: {url}")
        print(f"  UI running at {url}")
        if not args.no_browser:
            splash_done()   # the launcher hands the foreground over, so the open window can come to front
            focus_existing(url)
        return

    existed = probe.store.exists()
    inst = create_app(data, window=args.window, prefs_dir=PREFS_DIR)
    if not existed:
        print(f"  created a new data file: {inst.studio.store.path}")
    print(f"  Resume Studio  data: {inst.studio.store.path}")

    current = {"state": state_file}   # follows the data file when the user opens another one

    def write_state(url: str) -> None:
        inst.url["url"] = url
        current["state"].parent.mkdir(parents=True, exist_ok=True)
        current["state"].write_text(json.dumps({"url": url, "pid": os.getpid()}), encoding="utf-8")

    def cleanup() -> None:
        inst.shutdown()   # chats, watchers, and career-ops' web interface if it was started
        try:
            current["state"].unlink()
        except OSError:
            pass

    def switched(old, new) -> None:
        try:
            current["state"].unlink()
        except OSError:
            pass
        current["state"] = new.store.cache_dir / "server.json"
        write_state(inst.url["url"])

    inst.switched["fn"] = switched

    if not args.window:
        inst.app.serve(port=args.port, open_browser=not args.no_browser, on_ready=write_state, on_exit=cleanup)
        return

    import webview

    set_app_id()
    httpd, url = inst.app.start_background(port=args.port)
    write_state(url)
    # 760 wide: half of a 2560 screen at 150 %, or of a 1920 one at 125 %, so the window snaps to half a screen
    # (it was 1100, wider than half: snapped, it ran under the window beside it, 2026-11-11). web/style.css's
    # narrow layout takes over below 1100.
    # hidden until the page has drawn its first screen (/api/drawn), so it never opens as an empty frame; until
    # then the launcher's startup window is up (what Electron apps call ready-to-show)
    window = webview.create_window("Resume Studio", url, width=1480, height=920, min_size=(760, 560),
                                   background_color="#F3F4F6", text_select=True, hidden=True)
    import _titlebar
    _titlebar.attach(window, inst.titlebar, log=LOCAL / "titlebar-error.txt")

    revealed = threading.Lock()

    def reveal() -> None:
        if not revealed.acquire(blocking=False):
            return
        splash_done()
        window.show()

    def reveal_after(seconds: float) -> None:
        t = threading.Timer(seconds, reveal)
        t.daemon = True     # never keeps a closed window's process alive
        t.start()

    inst.ready["fn"] = reveal
    # a page that never says so (an error in it) must not keep the window hidden
    window.events.loaded += lambda: reveal_after(8)
    reveal_after(40)

    def bring_to_front() -> None:
        window.restore()
        window.show()
        window.on_top = True
        window.on_top = False

    inst.focus["fn"] = bring_to_front

    def flash() -> None:
        # like other Windows apps that finish work in the background: the taskbar button flashes until the window is in front
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
        try:
            hwnd = window.native.Handle.ToInt64()
        except Exception:   # the form's handle is read off its own thread; the title finds it otherwise
            hwnd = ctypes.windll.user32.FindWindowW(None, "Resume Studio")
        if not hwnd:
            return
        FLASHW_ALL, FLASHW_TIMERNOFG = 0x3, 0xC
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, FLASHW_ALL | FLASHW_TIMERNOFG, 0, 0)
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))

    inst.attention["fn"] = flash

    def pick(kind: str, start: str, name: str = ""):
        # Windows uses `directory` only until the user has picked once; then it reopens at the last folder
        yaml = ("YAML (*.yaml;*.yml)",)
        if kind in ("save", "zip"):
            r = window.create_file_dialog(webview.FileDialog.SAVE, directory=os.path.normpath(start),
                                          save_filename=name if kind == "zip" else "resume.yaml",
                                          file_types=("ZIP (*.zip)",) if kind == "zip" else yaml)
            return [r] if isinstance(r, str) else list(r or [])
        dialog = webview.FileDialog.FOLDER if kind == "folder" else webview.FileDialog.OPEN
        return window.create_file_dialog(dialog, directory=os.path.normpath(start), allow_multiple=kind == "files",
                                         file_types=yaml if kind == "yaml" else ()) or []

    inst.dialog["fn"] = pick
    try:
        # keep WebView2's profile (localStorage etc.) inside the skill folder, not in AppData
        webview.start(private_mode=False, storage_path=str(LOCAL / "webview"), icon=str(ICON))
    finally:
        httpd.stop()
        cleanup()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if "--window" not in sys.argv:
            raise
        show_startup_error(exc)
        sys.exit(1)
    sys.exit(0)
