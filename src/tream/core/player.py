import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable
import uuid
from tream.core.config import is_termux
from tream.utils.cache import buffer_to_vlc_caching_ms
from tream.utils.logging import get_console, get_logger

PLAYER_CANDIDATES = ["mpv", "vlc"]


def detect_player(preference: str | None = None) -> str:
    """Detect available media player (mpv or vlc), respecting preferences."""
    pref_clean = preference.strip().lower() if preference else ""

    # On Android/Termux without an X11/Wayland display, hand off via Android `am start`
    # to mpv-android / VLC instead of opening a web browser via `termux-open-url`.
    if is_termux() and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        if pref_clean == "termux-open-url" and shutil.which("termux-open-url"):
            return "termux-open-url"
        if preference and Path(preference).is_file():
            return preference
        if shutil.which("am"):
            return "android:vlc" if pref_clean == "vlc" else "android:mpv"
        if shutil.which("termux-open-url"):
            return "termux-open-url"

    if preference:
        if shutil.which(pref_clean) or (sys.platform == "win32" and shutil.which(f"{pref_clean}.exe")):
            return pref_clean
        if Path(preference).is_file():
            return preference

    for p in PLAYER_CANDIDATES:
        if shutil.which(p) or (sys.platform == "win32" and shutil.which(f"{p}.exe")):
            return p

    if is_termux():
        for termux_cmd in ["mpv", "termux-open-url"]:
            if shutil.which(termux_cmd):
                return termux_cmd

    raise FileNotFoundError(
        "No media player found. Please install MPV (recommended) or VLC and ensure it is in your PATH."
    )


# Keys accepted in the terminal while playback is running (mirrored to MPV via IPC).
_KEY_COMMANDS: dict[str, list[str]] = {
    "n": ["playlist-next", "force"],
    "p": ["playlist-prev", "force"],
    "q": ["quit"],
    " ": ["cycle", "pause"],
    "\x1b[C": ["seek", "5"],      # right arrow
    "\x1b[D": ["seek", "-5"],     # left arrow
    "\x1b[A": ["seek", "60"],     # up arrow
    "\x1b[B": ["seek", "-60"],    # down arrow
}


def terminal_key_command(key: str) -> list[str] | None:
    """Map a terminal keypress to an MPV IPC command (None when ignored)."""
    if len(key) == 1:
        key = key.lower()
    return _KEY_COMMANDS.get(key)


class MPVIPCClient:
    """Persistent JSON IPC client for MPV across Unix domain sockets and Windows named pipes."""

    def __init__(self, ipc_path: str) -> None:
        self.ipc_path = ipc_path
        self._sock: socket.socket | None = None
        self._req_id: int = 0
        self._rx_buf: bytes = b""

    def connect(self) -> bool:
        if sys.platform == "win32":
            return True
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.8)
            sock.connect(self.ipc_path)
            self._sock = sock
            return True
        except Exception:
            self._sock = None
            return False

    def close(self) -> None:
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self._rx_buf = b""

    def get_time_pos(self) -> float | None:
        """Query MPV for current playback position in seconds."""
        value = self._get_property("time-pos")
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def get_duration(self) -> float | None:
        """Query MPV for media duration in seconds."""
        value = self._get_property("duration")
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def get_playlist_pos(self) -> int | None:
        """Query MPV for the index of the playlist entry being played."""
        value = self._get_property("playlist-pos")
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _request(self, command: list[Any], timeout: float = 0.6) -> dict[str, Any] | None:
        """Send an IPC command with a request_id and wait for the matching reply (skipping events)."""
        self._req_id += 1
        req_id = self._req_id
        payload = json.dumps({"command": command, "request_id": req_id}) + "\n"

        if sys.platform == "win32":
            try:
                with open(self.ipc_path, "r+b", buffering=0) as pipe:
                    pipe.write(payload.encode("utf-8"))
                    deadline = time.monotonic() + timeout
                    while time.monotonic() < deadline:
                        line = pipe.readline().decode("utf-8", errors="ignore").strip()
                        if not line:
                            break
                        try:
                            data = json.loads(line)
                        except Exception:
                            continue
                        if isinstance(data, dict) and data.get("request_id") == req_id:
                            return data
            except Exception:
                return None
            return None

        if not self._sock and not self.connect():
            return None
        try:
            assert self._sock is not None
            self._sock.sendall(payload.encode("utf-8"))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                while b"\n" in self._rx_buf:
                    raw_line, self._rx_buf = self._rx_buf.split(b"\n", 1)
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(data, dict) and data.get("request_id") == req_id:
                        return data
                chunk = self._sock.recv(4096)
                if not chunk:
                    self.close()
                    return None
                self._rx_buf += chunk
        except Exception:
            self.close()
            return None
        return None

    def _get_property(self, name: str) -> Any:
        """Query MPV for a property value; returns raw data or None."""
        data = self._request(["get_property", name])
        if data and data.get("error") == "success" and data.get("data") is not None:
            return data["data"]
        return None

    def get_property(self, name: str) -> Any:
        """Query MPV for an arbitrary property value; returns raw data or None."""
        return self._get_property(name)

    def send_command(self, *args: str) -> bool:
        """Send a command to MPV over IPC and return True when MPV accepts it."""
        data = self._request(list(args))
        if data is None:
            return False
        return data.get("error") == "success"


class _TerminalKeyListener(threading.Thread):
    """Forward terminal keypresses to the running MPV process over IPC.

    Lets the user press n (next episode), p (previous), q (quit), space
    (pause) and arrow keys (seek) in the terminal while the player runs.
    A dedicated IPC connection is used so position polling does not
    interleave with control commands.
    """

    def __init__(self, ipc_path: str, stop_event: threading.Event) -> None:
        super().__init__(daemon=True, name="tream-key-listener")
        self.ipc_path = ipc_path
        self.stop_event = stop_event
        self.logger = get_logger()
        self._ipc = MPVIPCClient(ipc_path)

    def run(self) -> None:
        try:
            if sys.platform == "win32":
                self._run_windows()
            else:
                self._run_unix()
        except Exception as err:
            self.logger.debug("Terminal key listener stopped: %s", err)
        finally:
            self._ipc.close()

    def _run_unix(self) -> None:
        import os
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        try:
            old_settings = termios.tcgetattr(fd)
        except Exception:
            return

        def _read_key() -> str:
            try:
                char = os.read(fd, 1)
            except OSError:
                return ""
            key = char.decode("utf-8", errors="ignore")
            if key != "\x1b":
                return key
            # Escape sequence (arrow keys): ESC [ A/B/C/D
            for _ in range(2):
                ready, _, _ = select.select([fd], [], [], 0.02)
                if not ready:
                    break
                tail = os.read(fd, 1).decode("utf-8", errors="ignore")
                key += tail
                if tail.isalpha():
                    break
            return key

        try:
            tty.setcbreak(fd)
            while not self.stop_event.is_set():
                ready, _, _ = select.select([fd], [], [], 0.2)
                if not ready:
                    continue
                key = _read_key()
                if key:
                    self._handle(key)
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
            except Exception:
                pass

    def _run_windows(self) -> None:
        import msvcrt

        arrow_map = {
            "H": "\x1b[A",
            "P": "\x1b[B",
            "M": "\x1b[C",
            "K": "\x1b[D",
        }
        while not self.stop_event.is_set():
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                if key in ("\x00", "\xe0"):  # special-key prefix
                    ext = msvcrt.getwch()
                    mapped = arrow_map.get(ext)
                    if mapped:
                        self._handle(mapped)
                    continue
                self._handle(key)
            else:
                self.stop_event.wait(0.15)

    def _handle(self, key: str) -> None:
        command = terminal_key_command(key)
        if command:
            self.logger.debug("Terminal key %r -> mpv %s", key, " ".join(command))
            self._ipc.send_command(*command)


class PlayerRunner:
    """Manages spawning player process, buffer flags, IPC tracking, and resume."""

    def __init__(
        self,
        player_binary: str,
        buffer_bytes: int,
        title: str = "",
        resume_seconds: float = 0.0,
        subtitle_file: Path | None = None,
        verbose: bool = False,
        playlist_start: int = 0,
        subtitle_fetcher: Callable[[], Path | None] | None = None,
    ) -> None:
        self.player_binary = player_binary
        self.buffer_bytes = buffer_bytes
        self.title = title
        self.resume_seconds = max(0.0, resume_seconds)
        self.subtitle_file = subtitle_file
        self.subtitle_fetcher = subtitle_fetcher
        self.verbose = verbose
        self.playlist_start = max(0, playlist_start)
        self.last_position = self.resume_seconds
        self.last_duration = 0.0
        self.last_playlist_pos: int | None = None
        self.logger = get_logger()

    @staticmethod
    def _unwrap_playlist_url(stream_url: str, is_playlist: bool, start_index: int = 0) -> str:
        if not is_playlist:
            return stream_url
        try:
            urls = [
                line.strip()
                for line in Path(stream_url).read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
            if urls:
                idx = max(0, min(start_index, len(urls) - 1))
                return urls[idx]
        except OSError:
            pass
        return stream_url

    def play(self, stream_url: str, is_playlist: bool = False) -> float:
        """Launch media player and block until playback ends, returning final position."""
        if self.player_binary.startswith("android:"):
            target = self._unwrap_playlist_url(stream_url, is_playlist, self.playlist_start)
            return self._play_android_intent(target, preferred=self.player_binary.split(":", 1)[1])

        player_name = Path(self.player_binary).stem.lower()

        if "mpv" in player_name:
            return self._play_mpv(stream_url, is_playlist)
        elif "vlc" in player_name:
            return self._play_vlc(stream_url, is_playlist)
        else:
            target = (
                self._unwrap_playlist_url(stream_url, is_playlist, self.playlist_start)
                if player_name == "termux-open-url"
                else stream_url
            )
            cmd = [self.player_binary, target]
            proc = subprocess.Popen(cmd)
            proc.wait()
            return 0.0

    def _play_android_intent(self, stream_url: str, preferred: str = "mpv") -> float:
        """Launch mpv-android or VLC for Android directly via `am start`."""
        console = get_console()
        console.print(f"[bold green]Playing:[/bold green] {self.title or 'Stream'}")

        mpv_target = ("is.xyz.mpv/.MPVActivity", True)
        vlc_target = ("org.videolan.vlc/org.videolan.vlc.gui.video.VideoPlayerActivity", False)
        targets = [vlc_target, mpv_target] if preferred == "vlc" else [mpv_target, vlc_target]

        for component, supports_title in targets:
            cmd = [
                "am",
                "start",
                "--user",
                "0",
                "-a",
                "android.intent.action.VIEW",
                "-d",
                stream_url,
            ]
            if supports_title and self.title:
                cmd.extend(["-e", "title", self.title])
            cmd.extend(["-n", component])

            self.logger.debug("Launching Android intent: %s", " ".join(cmd))
            res = subprocess.run(cmd, capture_output=True, text=True)
            combined = f"{res.stdout}\n{res.stderr}".lower()
            if res.returncode == 0 and "error:" not in combined:
                console.print("[dim]Keep tream open while watching on Android (Quit stops TorrServer).[/dim]")
                return 0.0

        if shutil.which("termux-open-url"):
            subprocess.Popen(["termux-open-url", stream_url]).wait()
        else:
            console.print("[red]Could not launch mpv-android or VLC for Android.[/red]")
        return 0.0

    def _play_mpv(self, stream_url: str, is_playlist: bool) -> float:
        unique_id = uuid.uuid4().hex[:8]
        if sys.platform == "win32":
            ipc_target = rf"\\.\pipe\tream_mpv_{unique_id}"
        else:
            ipc_target = str(Path(tempfile.gettempdir()) / f"tream_mpv_{unique_id}.sock")

        cmd: list[str] = [
            self.player_binary,
            "--ytdl=no",
            "--cache=yes",
            "--cache-pause-initial=no",
            "--cache-pause-wait=6",
            f"--demuxer-max-bytes={self.buffer_bytes}",
            f"--demuxer-max-back-bytes={self.buffer_bytes}",
            f"--input-ipc-server={ipc_target}",
        ]

        if not self.verbose:
            # Hide noisy configuration warnings, tone-mapping errors, and profile notices
            cmd.extend([
                "--msg-level=all=no",
                "--really-quiet",
                "--terminal=no",
            ])
        else:
            cmd.append("--msg-level=ipc=no")

        if self.title:
            cmd.append(f"--title=tream - {self.title}")

        if self.resume_seconds > 0:
            cmd.append(f"--start={int(self.resume_seconds)}")

        if self.subtitle_file and self.subtitle_file.is_file():
            cmd.append(f"--sub-file={self.subtitle_file}")

        if is_playlist:
            if self.playlist_start > 0:
                cmd.append(f"--playlist-start={self.playlist_start}")
            cmd.append(f"--playlist={stream_url}")
        else:
            cmd.append(stream_url)

        self.logger.debug("Launching MPV: %s", " ".join(cmd))

        # Show clean status to the user
        console = get_console()
        console.print(f"[bold green]Playing:[/bold green] {self.title or 'Stream'}")
        if sys.stdin.isatty():
            console.print(
                "[dim]Keys: n=next | p=prev | q=quit | space=pause | arrows=seek[/dim]"
            )

        creation_kwargs: dict[str, Any] = {}
        if not self.verbose:
            creation_kwargs["stdout"] = subprocess.DEVNULL
            creation_kwargs["stderr"] = subprocess.DEVNULL

        proc = subprocess.Popen(cmd, **creation_kwargs)

        ipc_client = MPVIPCClient(ipc_target)
        stop_polling = threading.Event()

        def _poll_position() -> None:
            if stop_polling.wait(1.0):
                return
            while not stop_polling.is_set():
                pos = ipc_client.get_time_pos()
                if pos is not None and pos > 0:
                    self.last_position = pos
                pl_pos = ipc_client.get_playlist_pos()
                if pl_pos is not None:
                    if self.last_playlist_pos is not None and pl_pos != self.last_playlist_pos:
                        self.last_duration = 0.0
                    self.last_playlist_pos = pl_pos
                if self.last_duration <= 0:
                    dur = ipc_client.get_duration()
                    if dur is not None and dur > 0:
                        self.last_duration = dur
                if stop_polling.wait(1.5):
                    break

        poller = threading.Thread(target=_poll_position, daemon=True)
        poller.start()

        if self.subtitle_file is None and self.subtitle_fetcher is not None:
            fetcher = self.subtitle_fetcher

            def _load_subs_async() -> None:
                try:
                    sub_path = fetcher()
                except Exception:
                    return
                if not sub_path or not sub_path.is_file() or stop_polling.is_set():
                    return
                sub_ipc = MPVIPCClient(ipc_target)
                try:
                    # Wait for MPV to finish opening the stream before calling sub-add;
                    # otherwise MPV rejects sub-add while the file is still demuxing.
                    deadline = time.monotonic() + 45.0
                    loaded = False
                    while not stop_polling.is_set() and time.monotonic() < deadline:
                        if sys.platform == "win32" or sub_ipc.connect():
                            tracks = sub_ipc.get_property("track-list/count")
                            if isinstance(tracks, int) and tracks > 0:
                                loaded = True
                                break
                        stop_polling.wait(0.25)
                    if not loaded or stop_polling.is_set():
                        return
                    has_sub = sub_ipc.get_property("sid")
                    mode = "cached" if isinstance(has_sub, int) and has_sub >= 1 else "select"
                    sub_ipc.send_command("sub-add", str(sub_path), mode)
                finally:
                    sub_ipc.close()

            threading.Thread(target=_load_subs_async, daemon=True).start()

        # Live controls from the terminal: n=next, p=previous, q=quit, space=pause, arrows=seek
        key_listener: _TerminalKeyListener | None = None
        if sys.stdin.isatty():
            key_listener = _TerminalKeyListener(ipc_target, stop_polling)
            key_listener.start()

        try:
            proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        finally:
            stop_polling.set()
            if key_listener is not None:
                key_listener.join(timeout=0.5)
            final_pos = ipc_client.get_time_pos()
            if final_pos is not None and final_pos > 0:
                self.last_position = final_pos
            final_pl = ipc_client.get_playlist_pos()
            if final_pl is not None:
                self.last_playlist_pos = final_pl
            ipc_client.close()

            if sys.platform != "win32":
                try:
                    Path(ipc_target).unlink(missing_ok=True)
                except Exception:
                    pass

        return self.last_position

    def _play_vlc(self, stream_url: str, is_playlist: bool) -> float:
        caching_ms = buffer_to_vlc_caching_ms(self.buffer_bytes)

        temp_m3u: Path | None = None
        target_path = stream_url

        if is_playlist or not stream_url.startswith("http"):
            target_path = stream_url
        else:
            temp_dir = Path(tempfile.gettempdir())
            temp_m3u = temp_dir / f"tream_vlc_{uuid.uuid4().hex[:8]}.m3u"
            content = f"#EXTM3U\n#EXTINF:-1,{self.title or 'tream stream'}\n{stream_url}\n"
            temp_m3u.write_text(content, encoding="utf-8")
            target_path = str(temp_m3u)

        cmd: list[str] = [
            self.player_binary,
            f"--file-caching={caching_ms}",
            f"--network-caching={caching_ms}",
            f"--sout-mux-caching={caching_ms}",
        ]

        if not self.verbose:
            cmd.extend(["--quiet"])

        if self.resume_seconds > 0:
            cmd.append(f"--start-time={int(self.resume_seconds)}")

        if self.subtitle_file and self.subtitle_file.is_file():
            cmd.append(f"--sub-file={self.subtitle_file}")

        cmd.append(target_path)

        self.logger.debug("Launching VLC: %s", " ".join(cmd))

        console = get_console()
        console.print(f"[bold green]Playing:[/bold green] {self.title or 'Stream'}")

        creation_kwargs: dict[str, Any] = {}
        if not self.verbose:
            creation_kwargs["stdout"] = subprocess.DEVNULL
            creation_kwargs["stderr"] = subprocess.DEVNULL

        proc = subprocess.Popen(cmd, **creation_kwargs)

        try:
            proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        finally:
            if temp_m3u and temp_m3u.exists():
                try:
                    temp_m3u.unlink(missing_ok=True)
                except Exception:
                    pass

        return self.last_position
