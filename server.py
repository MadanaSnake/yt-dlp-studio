#!/usr/bin/env python3
"""yt-dlp Studio: a tiny local web front-end for the bundled yt-dlp binary."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent
BIN = ROOT / "yt-dlp_linux"
DOWNLOADS = ROOT / "downloads"
DOWNLOADS.mkdir(parents=True, exist_ok=True)

FFMPEG = shutil.which("ffmpeg")
JOBS: dict[str, dict] = {}
# RLock: public_job() is sometimes called while the jobs table is locked.
JOBS_LOCK = threading.RLock()
MAX_ACTIVE = 2
MAX_JOBS_KEPT = 60
FORCE_IPV4 = False

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")

MEDIA_EXT = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv",
    ".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav", ".aac", ".alac",
}
AUDIO_FORMATS = {"mp3", "m4a", "opus", "flac", "wav", "best"}

PROGRESS_TEMPLATE = (
    "download:__PROGRESS__%(progress._percent_str)s|%(progress.downloaded_bytes)s|"
    "%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|"
    "%(progress._speed_str)s|%(progress._eta_str)s"
)
SINGLE_TEMPLATE = "%(title).180B [%(id)s].%(ext)s"
PLAYLIST_TEMPLATE = "%(playlist_title,playlist_id)s/%(playlist_index)03d - %(title).150B [%(id)s].%(ext)s"

for _ext, _type in {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
    ".mkv": "video/x-matroska", ".mov": "video/quicktime", ".flv": "video/x-flv",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".opus": "audio/ogg",
    ".ogg": "audio/ogg", ".flac": "audio/flac", ".wav": "audio/wav",
}.items():
    mimetypes.add_type(_type, _ext)


def detect_version() -> str:
    if not BIN.exists():
        return "missing"
    try:
        out = subprocess.run([str(BIN), "--version"], capture_output=True, text=True, timeout=30)
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


VERSION = detect_version()


def json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def valid_url(raw: str) -> bool:
    try:
        p = urlparse(raw.strip())
    except Exception:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc)


def set_job(job: dict, **fields) -> None:
    with JOBS_LOCK:
        job.update(fields)


def append_log(job: dict, text: str) -> None:
    with JOBS_LOCK:
        log = job["log"]
        log.append(text)
        if len(log) > 240:
            del log[: len(log) - 240]


def public_job(job: dict) -> dict:
    keys = (
        "id", "status", "percent", "downloaded", "total", "speed", "eta",
        "stage", "filename", "file", "files", "error", "created", "finished", "mode",
    )
    with JOBS_LOCK:
        data = {k: job.get(k) for k in keys}
        data["log"] = list(job.get("log", []))
        return data


def active_count() -> int:
    with JOBS_LOCK:
        return sum(1 for j in JOBS.values() if j.get("status") in ("queued", "running"))


def public_file(path: Path) -> dict:
    st = path.stat()
    rel = path.relative_to(ROOT).as_posix()
    return {
        "name": path.name,
        "path": rel,
        "url": "/" + quote(rel),
        "size": st.st_size,
        "mtime": st.st_mtime,
    }


def list_downloads(limit: int = 40) -> list[dict]:
    items = []
    for path in DOWNLOADS.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(DOWNLOADS).parts
        if any(part.startswith(".job-") for part in rel_parts):
            continue
        if path.name.endswith((".part", ".ytdl")):
            continue
        try:
            items.append(public_file(path))
        except OSError:
            continue
    items.sort(key=lambda item: item["mtime"], reverse=True)
    return items[:limit]


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for index in range(1, 1000):
        candidate = path.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{stem} ({uuid.uuid4().hex[:6]}){suffix}")


def promote_files(job_dir: Path) -> list[dict]:
    moved: list[Path] = []
    for src in sorted(job_dir.rglob("*")):
        if not src.is_file() or src.name.endswith((".part", ".ytdl")):
            continue
        rel = src.relative_to(job_dir)
        dest = DOWNLOADS / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest = unique_path(dest)
        shutil.move(str(src), str(dest))
        moved.append(dest)
    shutil.rmtree(job_dir, ignore_errors=True)
    return [public_file(p) for p in moved if p.exists()]


def parse_int(value: str) -> int:
    try:
        return int(float(str(value).strip()))
    except Exception:
        return 0


def handle_output(job: dict, raw_line: str) -> None:
    line = ANSI_RE.sub("", raw_line).rstrip()
    if not line:
        return

    if "__PROGRESS__" in line:
        payload = line.split("__PROGRESS__", 1)[1]
        parts = payload.split("|")
        while len(parts) < 6:
            parts.append("")
        percent_text = parts[0].strip().replace("%", "")
        try:
            percent = max(0.0, min(100.0, float(percent_text)))
        except ValueError:
            percent = job.get("percent", 0.0)
        job["percent"] = percent
        job["downloaded"] = parse_int(parts[1])
        job["total"] = parse_int(parts[2]) or parse_int(parts[3])
        job["speed"] = parts[4].strip() or "—"
        job["eta"] = parts[5].strip() or "—"
        job["stage"] = "Downloading"
        return

    append_log(job, line)

    if line.startswith("[download] Destination:"):
        job["filename"] = line.split("Destination:", 1)[1].strip()
    elif "[Merger]" in line:
        job["stage"] = "Merging"
    elif "[ExtractAudio]" in line:
        job["stage"] = "Extracting audio"
    elif "[EmbedSubtitle]" in line:
        job["stage"] = "Embedding subtitles"
    elif "[Metadata]" in line:
        job["stage"] = "Writing metadata"
    elif "[Fixup" in line:
        job["stage"] = "Fixing container"
    elif line.startswith("[download] 100%"):
        job["stage"] = "Finalizing"


def build_command(job: dict, job_dir: Path) -> list[str]:
    cmd = [
        str(BIN),
        "--newline",
        "--no-colors",
        "--no-warnings",
        "--socket-timeout", "20",
        "--concurrent-fragments", "4",
        "--progress-template", PROGRESS_TEMPLATE,
        "-P", str(job_dir),
        "-o", PLAYLIST_TEMPLATE if job.get("playlist") else SINGLE_TEMPLATE,
    ]
    cmd.append("--yes-playlist" if job.get("playlist") else "--no-playlist")
    if FORCE_IPV4:
        cmd.append("--force-ipv4")

    if job.get("mode") == "audio":
        cmd += ["-x", "--audio-format", job.get("audio_format") or "mp3"]
        if job.get("audio_format") != "best":
            cmd += ["--audio-quality", "0"]
    else:
        height = job.get("height")
        if FFMPEG:
            selector = f"bv*[height<={height}]+ba/b[height<={height}]/b" if height else "bv*+ba/b"
        else:
            selector = f"b[height<={height}]/b" if height else "b"
        cmd += ["-f", selector]

    if job.get("subtitles") and job.get("mode") == "video":
        cmd += ["--write-subs", "--sub-langs", "en.*", "--embed-subs"]

    cmd.append(job["url"])
    return cmd


def error_message(job: dict, fallback: str) -> str:
    with JOBS_LOCK:
        tail = [line for line in job.get("log", []) if "__PROGRESS__" not in line]
    for line in reversed(tail):
        clean = line.strip()
        if clean.upper().startswith("ERROR:"):
            return clean[6:].strip()
    return tail[-1].strip() if tail else fallback


def run_job(job: dict) -> None:
    job_dir = DOWNLOADS / (".job-" + job["id"])
    job_dir.mkdir(parents=True, exist_ok=True)
    try:
        if job.get("cancel"):
            set_job(job, status="cancelled", stage="Cancelled")
            append_log(job, "Cancelled before starting.")
            return

        cmd = build_command(job, job_dir)
        set_job(job, status="running", stage="Starting", started=time.time())
        append_log(job, "Starting yt-dlp…")
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            start_new_session=True,
        )
        with JOBS_LOCK:
            job["proc"] = proc
            cancelled = bool(job.get("cancel"))
        if cancelled:
            cancel_job(job)

        assert proc.stdout is not None
        for line in proc.stdout:
            handle_output(job, line)
        returncode = proc.wait()

        if job.get("cancel"):
            set_job(job, status="cancelled", stage="Cancelled", eta="")
            append_log(job, "Cancelled by user.")
            return

        if returncode != 0:
            message = error_message(job, f"yt-dlp exited with code {returncode}")
            set_job(job, status="error", stage="Failed", error=message, eta="")
            append_log(job, "Failed: " + message)
            return

        moved = promote_files(job_dir)
        if not moved:
            raise RuntimeError("The download finished but produced no file.")
        media = [item for item in moved if Path(item["path"]).suffix.lower() in MEDIA_EXT]
        primary = max(media or moved, key=lambda item: item["size"])
        set_job(
            job,
            status="done",
            percent=100.0,
            stage="Complete",
            eta="",
            filename=primary["name"],
            file=primary["path"],
            files=moved,
            error="",
        )
        append_log(job, "Saved: " + primary["path"])
    except Exception as exc:
        set_job(job, status="error", stage="Failed", error=str(exc), eta="")
        append_log(job, "Failed: " + str(exc))
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)
        with JOBS_LOCK:
            job["proc"] = None
            job["finished"] = time.time()


def cancel_job(job: dict) -> None:
    set_job(job, cancel=True, stage="Cancelling")
    with JOBS_LOCK:
        proc = job.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except Exception:
                pass


def curate_info(data: dict) -> dict:
    if data.get("_type") == "playlist":
        entries = [e for e in (data.get("entries") or []) if isinstance(e, dict)]
        return {
            "kind": "playlist",
            "title": data.get("title") or "Playlist",
            "uploader": data.get("uploader") or data.get("channel") or "",
            "count": data.get("playlist_count") or len(entries),
            "webpage_url": data.get("webpage_url") or "",
            "thumbnail": next((e.get("thumbnail") for e in entries if e.get("thumbnail")), None),
            "entries": [
                {"title": e.get("title") or "Untitled", "duration": e.get("duration")}
                for e in entries[:40]
            ],
        }

    formats = [f for f in (data.get("formats") or []) if isinstance(f, dict)]
    heights = set()
    for fmt in formats:
        height = fmt.get("height")
        if height and fmt.get("vcodec") not in (None, "none"):
            try:
                heights.add(int(height))
            except (TypeError, ValueError):
                pass
    thumb = data.get("thumbnail")
    if not thumb:
        thumbs = [t.get("url") for t in (data.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
        thumb = thumbs[-1] if thumbs else None
    return {
        "kind": "video",
        "title": data.get("title") or "Untitled",
        "uploader": data.get("uploader") or data.get("channel") or "",
        "duration": data.get("duration"),
        "thumbnail": thumb,
        "webpage_url": data.get("webpage_url") or "",
        "extractor": data.get("extractor_key") or data.get("extractor") or "",
        "height": data.get("height"),
        "heights": sorted(heights, reverse=True),
        "is_live": data.get("is_live") or False,
    }


def fetch_info(url: str, playlist: bool) -> dict:
    cmd = [str(BIN), "-J", "--no-warnings", "--no-colors", "--socket-timeout", "20"]
    cmd.append("--flat-playlist" if playlist else "--no-playlist")
    if FORCE_IPV4:
        cmd.append("--force-ipv4")
    cmd.append(url)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("yt-dlp timed out while analyzing this link.")
    if proc.returncode != 0:
        lines = [ln.strip() for ln in (proc.stderr or proc.stdout).splitlines() if ln.strip()]
        message = next((ln for ln in reversed(lines) if ln.upper().startswith("ERROR:")), None)
        if message:
            message = message[6:].strip()
        else:
            message = lines[-1] if lines else "yt-dlp could not read this link."
        raise RuntimeError(message)
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError("yt-dlp returned an unexpected response.")
    return curate_info(data)


class StudioHandler(SimpleHTTPRequestHandler):
    server_version = "yt-dlp-studio/1.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        return

    def send_json(self, payload: dict, status: int = 200) -> None:
        body = json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length < 1 or length > 20000:
            raise ValueError("Empty or oversized request body.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise ValueError("Malformed JSON body.")
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    def serve_file(self, path: Path, head: bool = False) -> None:
        try:
            size = path.stat().st_size
        except (OSError, ValueError):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        start, end = 0, size - 1
        status = 200
        header = self.headers.get("Range")
        if header:
            match = RANGE_RE.fullmatch(header.strip())
            if match:
                first, last = match.groups()
                if first:
                    start = int(first)
                if last:
                    end = int(last)
                if not first and last:
                    start = max(0, size - int(last))
                    end = size - 1
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                status = 206
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if head:
            return
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_HEAD(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self.serve_file(ROOT / "index.html", head=True)
        elif path.startswith("/downloads/"):
            target = self.resolve_download(path)
            if target is None:
                self.send_error(404)
            else:
                self.serve_file(target, head=True)
        else:
            self.send_error(404)

    def resolve_download(self, url_path: str) -> Path | None:
        rel = unquote(url_path[len("/downloads/"):])
        if not rel or rel.startswith(".job-"):
            return None
        try:
            root = DOWNLOADS.resolve()
            target = (DOWNLOADS / rel).resolve()
            relative = target.relative_to(root)
            if any(part.startswith(".job-") for part in relative.parts):
                return None
            if not target.is_file():
                return None
        except (OSError, ValueError):
            return None
        return target

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self.send_json({
                "ok": True,
                "version": VERSION,
                "ffmpeg": bool(FFMPEG),
                "force_ipv4": FORCE_IPV4,
                "active": active_count(),
                "downloads": str(DOWNLOADS),
            })
            return
        if path == "/api/jobs":
            with JOBS_LOCK:
                jobs = sorted(JOBS.values(), key=lambda j: j.get("created", 0), reverse=True)
                payload = [public_job(j) for j in jobs[:12]]
            self.send_json({"jobs": payload})
            return
        if path.startswith("/api/jobs/"):
            job = JOBS.get(path.rsplit("/", 1)[-1])
            if job is None:
                self.send_json({"error": "Job not found."}, 404)
            else:
                self.send_json(public_job(job))
            return
        if path == "/api/files":
            self.send_json({"files": list_downloads()})
            return
        if path in ("/", "/index.html"):
            self.serve_file(ROOT / "index.html")
            return
        if path.startswith("/downloads/"):
            target = self.resolve_download(path)
            if target is None:
                self.send_error(404)
            else:
                self.serve_file(target)
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        self.send_error(404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            body = self.read_body()
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
            return

        if path == "/api/info":
            url = str(body.get("url") or "").strip()
            if not valid_url(url):
                self.send_json({"error": "Enter a valid http(s) URL."}, 400)
                return
            try:
                info = fetch_info(url, bool(body.get("playlist")))
            except RuntimeError as exc:
                self.send_json({"error": str(exc)}, 502)
                return
            except Exception as exc:
                self.send_json({"error": f"Could not analyze the link: {exc}"}, 500)
                return
            self.send_json(info)
            return

        if path == "/api/download":
            url = str(body.get("url") or "").strip()
            if not valid_url(url):
                self.send_json({"error": "Enter a valid http(s) URL."}, 400)
                return
            mode = body.get("mode") or "video"
            if mode not in ("video", "audio"):
                self.send_json({"error": "Unknown mode."}, 400)
                return
            subtitles = bool(body.get("subtitles"))
            if mode == "audio" and not FFMPEG:
                self.send_json({"error": "ffmpeg is required for audio extraction. Install it first."}, 400)
                return
            if subtitles and not FFMPEG:
                self.send_json({"error": "ffmpeg is required to embed subtitles."}, 400)
                return
            height = body.get("height")
            if height not in (None, ""):
                try:
                    height = int(height)
                except (TypeError, ValueError):
                    self.send_json({"error": "Invalid resolution."}, 400)
                    return
                if height < 144 or height > 4320:
                    self.send_json({"error": "Resolution must be between 144 and 4320 pixels."}, 400)
                    return
            else:
                height = None
            audio_format = str(body.get("audio_format") or "mp3")
            if audio_format not in AUDIO_FORMATS:
                self.send_json({"error": "Unsupported audio format."}, 400)
                return
            if active_count() >= MAX_ACTIVE:
                self.send_json({"error": "Two downloads are already running. Wait for one to finish."}, 429)
                return

            job_id = uuid.uuid4().hex[:12]
            job = {
                "id": job_id,
                "url": url,
                "mode": mode,
                "height": height,
                "audio_format": audio_format,
                "subtitles": subtitles,
                "playlist": bool(body.get("playlist")),
                "status": "queued",
                "stage": "Queued",
                "percent": 0.0,
                "downloaded": 0,
                "total": 0,
                "speed": "",
                "eta": "",
                "filename": "",
                "file": "",
                "files": [],
                "error": "",
                "log": [],
                "created": time.time(),
                "finished": None,
                "proc": None,
                "cancel": False,
            }
            with JOBS_LOCK:
                JOBS[job_id] = job
                if len(JOBS) > MAX_JOBS_KEPT:
                    for old_id, old_job in sorted(JOBS.items(), key=lambda item: item[1].get("created", 0)):
                        if old_job.get("status") not in ("queued", "running") and old_id != job_id:
                            del JOBS[old_id]
                            if len(JOBS) <= MAX_JOBS_KEPT:
                                break
            thread = threading.Thread(target=run_job, args=(job,), daemon=True)
            thread.start()
            self.send_json({"id": job_id}, 202)
            return

        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            job_id = path[len("/api/jobs/"):-len("/cancel")]
            job = JOBS.get(job_id)
            if job is None:
                self.send_json({"error": "Job not found."}, 404)
                return
            if job.get("status") in ("queued", "running"):
                cancel_job(job)
            self.send_json({"ok": True, "status": job.get("status")})
            return

        self.send_error(404)


def main() -> None:
    parser = argparse.ArgumentParser(description="Local web front-end for yt-dlp.")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="port (default: 8765)")
    parser.add_argument("--force-ipv4", action="store_true", help="make yt-dlp use IPv4 only (helps on broken IPv6 networks)")
    args = parser.parse_args()
    global FORCE_IPV4
    FORCE_IPV4 = args.force_ipv4

    if not BIN.exists():
        print(f"warning: {BIN.name} is missing from {ROOT}")
    try:
        server = ThreadingHTTPServer((args.host, args.port), StudioHandler)
    except OSError as exc:
        print(f"Could not start on {args.host}:{args.port}: {exc}")
        print("Try another port, for example: python3 server.py --port 8766")
        raise SystemExit(1)
    server.daemon_threads = True
    print(f"yt-dlp Studio  ·  http://{args.host}:{args.port}")
    print(f"binary: {BIN.name} ({VERSION})  ·  ffmpeg: {'yes' if FFMPEG else 'NO'}")
    print(f"files:  {DOWNLOADS}")
    print("press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()