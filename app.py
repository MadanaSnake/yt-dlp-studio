#!/usr/bin/env python3
"""yt-dlp Studio as a native GTK/WebKit window."""
from __future__ import annotations

import atexit
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk

WEBKIT_VERSION = ""
for _version in ("4.1", "4.0"):
    try:
        gi.require_version("WebKit2", _version)
        from gi.repository import WebKit2
        WEBKIT_VERSION = _version
        break
    except (ValueError, ImportError):
        WebKit2 = None

if not WEBKIT_VERSION:
    raise SystemExit("WebKit2 GTK is missing. Install gir1.2-webkit2-4.1 (or gir1.2-webkit2-4.0).")

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 8765
BASE = f"http://{HOST}:{PORT}"
HEALTH = f"{BASE}/api/health"
ICON = ROOT / "assets" / "yt-dlp-studio.svg"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "yt-dlp-studio"
LOG = CACHE / "server.log"

server_proc: subprocess.Popen | None = None


def healthy(timeout: float = 0.8) -> bool:
    try:
        with urllib.request.urlopen(HEALTH, timeout=timeout) as response:
            payload = json.load(response)
        return payload.get("ok") is True
    except (OSError, ValueError, urllib.error.URLError):
        return False


def log_tail() -> str:
    try:
        lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "No server log was written."
    return "\n".join(lines[-18:]) or "No server log was written."


def stop_server() -> None:
    global server_proc
    proc, server_proc = server_proc, None
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass


def start_server() -> bool:
    """Start the local server if needed. Returns True when this app owns it."""
    global server_proc
    if healthy():
        return False
    binary = ROOT / "yt-dlp_linux"
    if not binary.is_file():
        raise RuntimeError(
            "The yt-dlp binary is missing.\n\n"
            f"Run {ROOT / 'setup.sh'} once, then open the app again."
        )

    CACHE.mkdir(parents=True, exist_ok=True)
    try:
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            LOG.unlink()
    except OSError:
        pass

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    with LOG.open("ab") as log:
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "server.py"), "--port", str(PORT)],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
    server_proc = proc

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if healthy():
            return True
        if proc.poll() is not None:
            break
        time.sleep(0.25)

    tail = log_tail()
    stop_server()
    raise RuntimeError("The local server did not start.\n\n" + tail)


def error_dialog(message: str) -> None:
    print(message, file=sys.stderr)
    dialog = Gtk.MessageDialog(
        transient_for=None,
        flags=0,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE,
        text="yt-dlp Studio could not start",
    )
    dialog.format_secondary_text(message)
    dialog.run()
    dialog.destroy()


def active_jobs() -> list[dict]:
    try:
        with urllib.request.urlopen(f"{BASE}/api/jobs", timeout=1.5) as response:
            jobs = json.load(response).get("jobs", [])
    except (OSError, ValueError, urllib.error.URLError):
        return []
    return [job for job in jobs if job.get("status") in ("queued", "running")]


def cancel_jobs(jobs: list[dict]) -> None:
    for job in jobs:
        request = urllib.request.Request(
            f"{BASE}/api/jobs/{job['id']}/cancel",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=2):
                pass
        except (OSError, ValueError, urllib.error.URLError):
            pass


def on_delete(window, _event):
    if server_proc is None:
        return False
    jobs = active_jobs()
    if not jobs:
        return False

    dialog = Gtk.MessageDialog(
        transient_for=window,
        flags=0,
        message_type=Gtk.MessageType.QUESTION,
        buttons=Gtk.ButtonsType.NONE,
        text="A download is still running",
    )
    dialog.format_secondary_text("Closing the window will cancel the active download.")
    dialog.add_button("Keep downloading", Gtk.ResponseType.CANCEL)
    dialog.add_button("Cancel and quit", Gtk.ResponseType.OK)
    response = dialog.run()
    dialog.destroy()
    if response != Gtk.ResponseType.OK:
        return True

    cancel_jobs(jobs)
    time.sleep(0.35)
    return False


def open_external(uri: str) -> None:
    try:
        Gio.AppInfo.launch_default_for_uri(uri, None)
    except GLib.Error as exc:
        print(f"Could not open {uri}: {exc}", file=sys.stderr)


def on_create(_view, action):
    uri = action.get_request().get_uri()
    if uri:
        open_external(uri)
    return None


def on_decide_policy(_view, decision, decision_type):
    if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
        return False
    uri = decision.get_navigation_action().get_request().get_uri() or ""
    if uri.startswith(("http://", "https://")) and not (uri == BASE or uri.startswith(BASE + "/")):
        open_external(uri)
        decision.ignore()
        return True
    return False


def on_destroy(*_args) -> None:
    stop_server()
    Gtk.main_quit()


def on_signal(_signum, _frame) -> None:
    stop_server()
    GLib.idle_add(Gtk.main_quit)


def main() -> int:
    if "--check" in sys.argv:
        print(
            f"GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()} "
            f"/ WebKit2 {WEBKIT_VERSION}"
        )
        return 0

    try:
        initialized, _ = Gtk.init_check(sys.argv)
    except Exception as exc:
        print(f"Could not initialize GTK: {exc}", file=sys.stderr)
        return 1
    if not initialized:
        print("No graphical display is available.", file=sys.stderr)
        return 1

    GLib.set_prgname("yt-dlp-studio")
    GLib.set_application_name("yt-dlp Studio")
    try:
        Gdk.set_program_class("yt-dlp-studio")
    except Exception:
        pass

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    atexit.register(stop_server)

    try:
        start_server()
    except Exception as exc:
        error_dialog(str(exc))
        return 1

    window = Gtk.Window(title="yt-dlp Studio")
    window.set_default_size(1240, 860)
    window.set_size_request(760, 560)
    window.set_position(Gtk.WindowPosition.CENTER)
    if ICON.is_file():
        try:
            window.set_icon_from_file(str(ICON))
        except Exception:
            pass

    webview = WebKit2.WebView()
    settings = webview.get_settings()
    settings.set_javascript_can_open_windows_automatically(False)
    settings.set_enable_developer_extras(False)
    try:
        background = Gdk.RGBA()
        background.parse("#0a0e13")
        webview.set_background_color(background)
    except Exception:
        pass
    webview.connect("create", on_create)
    webview.connect("decide-policy", on_decide_policy)

    window.add(webview)
    window.connect("delete-event", on_delete)
    window.connect("destroy", on_destroy)
    window.show_all()
    webview.load_uri(BASE)

    Gtk.main()
    stop_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
