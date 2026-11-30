# yt-dlp Studio

A local browser front-end and Ubuntu desktop app for [yt-dlp](https://github.com/yt-dlp/yt-dlp). The page is only the interface: `server.py` runs the official `yt-dlp_linux` binary, streams its progress, merges or extracts media with ffmpeg, and serves the finished files from `downloads/`.

> **This is not a hosted service.** GitHub Pages cannot run `server.py` or yt-dlp. Clone the repository and run it on your own machine.

## Quick start

```bash
git clone https://github.com/MadanaSnake/yt-dlp-studio.git
cd yt-dlp-studio
./start.sh
```

Open **http://127.0.0.1:8765**.

On first run, `start.sh` calls `setup.sh`, which downloads the official yt-dlp Linux x86_64 binary (~40 MB), verifies its SHA-256, and makes it executable. You can also run `./setup.sh` yourself, or pass server options through `start.sh`.

Opening `index.html` directly with `file://` will not work — browsers cannot launch yt-dlp. The page detects that and shows the command to run instead.

## Ubuntu desktop app

On Ubuntu, install a native window and an app-grid entry:

```bash
./install-desktop.sh
```

Then open **yt-dlp Studio** from the app grid. The native window uses GTK/WebKit, starts the local server if needed, and reuses one already running on port 8765. If it started the server, closing the window stops it again; an active download asks for confirmation before being cancelled.

The installer needs `python3-gi` and the WebKit2 GTK runtime (`gir1.2-webkit2-4.1` on current Ubuntu, `gir1.2-webkit2-4.0` on 22.04). It checks for them and prints the `apt` command if they are missing.

To remove the app-grid entry and launcher:

```bash
./install-desktop.sh --uninstall
```

## Requirements

- Linux x86_64 for the downloaded standalone binary
- Python 3.10 or newer
- `curl` and `sha256sum` for the one-time setup
- `ffmpeg` for merging separate video/audio streams, audio conversion, and subtitle embedding (optional for basic downloads)
- For the Ubuntu desktop window: `python3-gi` and `gir1.2-webkit2-4.1` (or `gir1.2-webkit2-4.0` on Ubuntu 22.04)

## What it does

- **Analyze** a video or playlist URL before downloading: title, thumbnail, duration, uploader, and available heights.
- **Video** at the best available quality, a listed height, or a custom height from 144 to 4320 pixels.
- **Audio** extraction to MP3, M4A, Opus, FLAC, WAV, or the original stream.
- **Playlists** into their own subfolder, using yt-dlp's playlist metadata.
- **English subtitles** embedded when ffmpeg is available.
- **Live progress**: percentage, speed, ETA, size, current stage, and the raw yt-dlp log.
- **Cancel** a running download and open or browse finished files from the library.

## Files

| Path | Purpose |
| --- | --- |
| `index.html` | The Studio interface (HTML, CSS, JS in one file). |
| `server.py` | Local HTTP server and yt-dlp job runner. Python standard library only. |
| `app.py` | Optional native GTK/WebKit window for Ubuntu. |
| `install-desktop.sh` | Installs or removes the Ubuntu app-grid entry. |
| `assets/yt-dlp-studio.svg` | Desktop icon. |
| `start.sh` | Launcher; downloads the binary through `setup.sh` if needed. |
| `setup.sh` | Downloads and verifies the official yt-dlp binary. |
| `yt-dlp_linux` | Generated locally by `setup.sh`; not committed. |
| `downloads/` | Finished media. Hidden `.job-*` folders are temporary staging areas. |

## Notes

- The server binds `127.0.0.1` by default. Do not expose it on a public interface: it can write files and run yt-dlp on request.
- Output names follow `Title [id].ext`; playlists follow `Playlist/001 - Title [id].ext`.
- The expected binary is the official yt-dlp 2026.11.23 Linux x86_64 build, SHA-256 `249ddb058234276bc449b9cd9492aad9f133bda5923c61a9e39983ae114ef17d`.

## If a site is unreachable

An error such as `[Errno 101] Network is unreachable` or `Failed to establish a new connection` is a network-level failure, not a bad link. yt-dlp never reached the host, so no format or download option can fix it.

1. Test the host from the same machine: `curl -I 'https://example.com'`.
2. If the site opens in your browser but yt-dlp cannot reach it, your ISP or network is probably blocking it. Use a trusted VPN, or run the server through a proxy:

   ```bash
   HTTPS_PROXY=http://127.0.0.1:8080 ./start.sh
   ```

3. If the network has broken IPv6 routing, force IPv4:

   ```bash
   ./start.sh --force-ipv4
   ```

4. A proxy that refuses the connection will show `Unable to connect to proxy`; check its address/port, or unset `HTTPS_PROXY` and `HTTP_PROXY` before starting.

## Credits

**[yt-dlp](https://github.com/yt-dlp/yt-dlp)** is created by the yt-dlp contributors and released under the [Unlicense](https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE) (public domain). It does all of the extraction and downloading. This project is an independent interface for it, not an official yt-dlp project, and is not affiliated with or endorsed by the yt-dlp maintainers.

The downloaded binary is the unmodified official Linux x86_64 release. See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) for version, source, checksum, and licensing details.

## License

The original Studio front-end and server code in this repository is licensed under the [MIT License](LICENSE).

yt-dlp itself is separate software under the Unlicense; the MIT license here does not apply to it.

## API

`GET /api/health`, `GET /api/jobs`, `GET /api/jobs/<id>`, `GET /api/files`

`POST /api/info` `{url, playlist}` · `POST /api/download` `{url, mode, height, audio_format, subtitles, playlist}` · `POST /api/jobs/<id>/cancel`

Static routes are limited to `/`, `/index.html`, and `/downloads/*`.
