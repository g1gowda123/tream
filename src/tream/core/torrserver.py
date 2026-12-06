import atexit
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import time
from typing import Any
from urllib.parse import quote
import httpx
from tream.core.config import get_data_dir, is_termux
from tream.utils.logging import get_logger

_torrserver_proc: subprocess.Popen[bytes] | None = None
_spawned_by_tream: bool = False
_signals_registered: bool = False


def find_torrserver_binary(configured_path: str = "torrserver") -> Path | None:
    """Find TorrServer executable across PATH, Termux, and local data directory."""
    logger = get_logger()

    # 1. Configured path or environment variable
    if configured_path:
        direct = Path(configured_path).expanduser()
        if direct.is_file() and os.access(direct, os.X_OK):
            return direct
        which_path = shutil.which(configured_path)
        if which_path:
            return Path(which_path)

    # 2. Standard PATH check
    bin_name = "torrserver.exe" if sys.platform == "win32" else "torrserver"
    which_path = shutil.which(bin_name)
    if which_path:
        return Path(which_path)

    # 3. Termux specific path
    if is_termux():
        termux_bin = Path("/data/data/com.termux/files/usr/bin/torrserver")
        if termux_bin.is_file() and os.access(termux_bin, os.X_OK):
            return termux_bin

    # 4. Common Linux / Unix system paths
    common_system_paths = [
        Path("/usr/local/bin") / bin_name,
        Path("/usr/bin") / bin_name,
        Path.home() / ".local" / "bin" / bin_name,
    ]
    for p in common_system_paths:
        if p.is_file() and os.access(p, os.X_OK):
            return p

    # 5. User data directory inside tream
    data_bin = get_data_dir() / "bin" / bin_name
    if data_bin.is_file() and os.access(data_bin, os.X_OK):
        return data_bin

    logger.debug("TorrServer binary not found in standard paths")
    return None


def is_port_in_use(port: int, client: httpx.Client | None = None) -> bool:
    """Check if TorrServer is actively responding on the given port."""
    url = f"http://127.0.0.1:{port}/echo"
    try:
        if client is not None:
            resp = client.get(url)
        else:
            resp = httpx.get(url, timeout=0.8)
        return resp.status_code == 200
    except Exception:
        return False


def _register_cleanup_signals() -> None:
    global _signals_registered
    if _signals_registered:
        return

    atexit.register(stop_torrserver)

    def _sig_handler(signum: int, frame: Any) -> None:
        stop_torrserver()
        sys.exit(128 + signum)

    try:
        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, _sig_handler)
    except (ValueError, AttributeError):
        pass

    _signals_registered = True


def spawn_torrserver(port: int = 8090, binary_path: Path | None = None) -> None:
    """Spawn TorrServer background process if not already running."""
    global _torrserver_proc, _spawned_by_tream
    logger = get_logger()

    if is_port_in_use(port):
        logger.debug("TorrServer already active on port %d", port)
        return

    bin_path = binary_path or find_torrserver_binary()
    if not bin_path:
        raise FileNotFoundError(
            "TorrServer binary not found. Please install TorrServer or specify its path in config."
        )

    ts_data_dir = get_data_dir() / "torrserver"
    ts_data_dir.mkdir(parents=True, exist_ok=True)

    cmd = [str(bin_path), "--port", str(port), "--path", str(ts_data_dir)]
    logger.debug("Spawning TorrServer: %s", " ".join(cmd))

    creation_kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }

    if sys.platform == "win32":
        creation_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        creation_kwargs["start_new_session"] = True

    try:
        _torrserver_proc = subprocess.Popen(cmd, **creation_kwargs)
        _spawned_by_tream = True
    except Exception as err:
        raise RuntimeError(f"Failed to start TorrServer subprocess: {err}") from err

    _register_cleanup_signals()

    # Wait up to 10 seconds for the HTTP service to start
    start_time = time.monotonic()
    with httpx.Client(timeout=0.8) as probe_client:
        while time.monotonic() - start_time < 10.0:
            if _torrserver_proc.poll() is not None:
                code = _torrserver_proc.returncode
                _torrserver_proc = None
                _spawned_by_tream = False
                raise RuntimeError(f"TorrServer process exited unexpectedly with code {code}")

            if is_port_in_use(port, client=probe_client):
                logger.debug("TorrServer successfully started on port %d", port)
                return

            time.sleep(0.1)

    stop_torrserver()
    raise TimeoutError(f"TorrServer failed to respond on port {port} within 10 seconds")


def stop_torrserver() -> bool:
    """Terminate the spawned TorrServer subprocess if tream started it.

    Returns True when a process was actually terminated.
    """
    global _torrserver_proc, _spawned_by_tream
    if not _spawned_by_tream or not _torrserver_proc:
        return False

    proc = _torrserver_proc
    _torrserver_proc = None
    _spawned_by_tream = False

    if proc.poll() is not None:
        return False

    try:
        if sys.platform == "win32":
            proc.terminate()
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                proc.terminate()

        proc.wait(timeout=0.4)
    except subprocess.TimeoutExpired:
        if sys.platform == "win32":
            proc.kill()
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
        try:
            proc.wait(timeout=0.5)
        except Exception:
            pass
    except Exception:
        pass

    return True


_DEFAULT_TORRSERVER_TRACKERS = "\n".join(
    [
        "udp://tracker.opentrackr.org:1337/announce",
        "udp://open.stealth.si:80/announce",
        "udp://tracker.torrent.eu.org:451/announce",
        "udp://open.demonii.com:1337/announce",
        "udp://exodus.desync.com:6969/announce",
        "udp://explodie.org:6969/announce",
        "udp://tracker.tiny-vps.com:6969/announce",
        "udp://tracker.bittor.pw:1337/announce",
        "https://tracker.tamersunion.org:443/announce",
    ]
)


class TorrServerClient:
    """Client for interacting with TorrServer REST API."""

    def __init__(self, port: int = 8090, timeout: float = 10.0) -> None:
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.timeout = timeout
        self._client: httpx.Client | None = None

    def _http(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(timeout=self.timeout)
        return self._client

    def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def configure_settings(
        self,
        buffer_bytes: int,
        preload_cache: int = 0,
        connections_limit: int = 800,
        enable_dht: bool = True,
        reader_read_ahead: int = 95,
        responsive_mode: bool = True,
    ) -> bool:
        """Configure TorrServer memory cache and network settings."""
        url = f"{self.base_url}/settings"
        clamped_preload = max(0, min(100, int(preload_cache)))
        overrides: dict[str, Any] = {
            "CacheSize": buffer_bytes,
            "PreloadCache": clamped_preload,
            "ConnectionsLimit": connections_limit,
            "UseDisk": False,
            "DisableDHT": not enable_dht,
            "ReaderReadAHead": reader_read_ahead,
            "ResponsiveMode": responsive_mode,
        }

        try:
            http = self._http()
            current: dict[str, Any] = {}
            try:
                get_resp = http.post(url, json={"action": "get"})
                if get_resp.status_code == 200:
                    data = get_resp.json()
                    if isinstance(data, dict):
                        current = data
            except Exception:
                pass

            merged = {**current, **overrides}
            # Heal peer-discovery fields if an older tream release zeroed them in TorrServer's DB
            if not merged.get("RetrackersMode"):
                merged["RetrackersMode"] = 1
            if not merged.get("DefaultTrackers"):
                merged["DefaultTrackers"] = _DEFAULT_TORRSERVER_TRACKERS
            if not merged.get("TorrentDisconnectTimeout"):
                merged["TorrentDisconnectTimeout"] = 30
            merged["EnableLPD"] = True
            merged["DisableTCP"] = False
            merged["DisableUTP"] = False
            merged["DisablePEX"] = False
            merged["DisableUpload"] = False

            # Avoid a ~3.5s BitTorrent engine restart when TorrServer already matches
            if current and all(current.get(k) == v for k, v in merged.items()):
                return True

            payload = {"action": "set", "sets": merged}
            resp = http.post(url, json=payload)
            return resp.status_code == 200
        except Exception as err:
            get_logger().warning("Failed to configure TorrServer settings: %s", err)
            return False

    def add_torrent(self, link: str, title: str = "") -> dict[str, Any]:
        """Add torrent or magnet to TorrServer."""
        url = f"{self.base_url}/torrents"
        payload = {
            "action": "add",
            "link": link,
            "title": title,
            "poster": "",
            "data": "",
            "save_to_db": False,
        }

        resp = self._http().post(url, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"TorrServer add torrent failed: HTTP {resp.status_code} {resp.text}")
        return resp.json()

    def get_torrent(self, infohash: str) -> dict[str, Any]:
        """Fetch current status and file details for a torrent."""
        url = f"{self.base_url}/torrents"
        payload = {"action": "get", "hash": infohash.lower()}

        resp = self._http().post(url, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"TorrServer get torrent failed: HTTP {resp.status_code} {resp.text}")
        return resp.json()

    def drop_torrent(self, infohash: str) -> None:
        """Drop torrent from TorrServer memory."""
        url = f"{self.base_url}/torrents"
        payload = {"action": "drop", "hash": infohash.lower()}
        try:
            self._http().post(url, json=payload, timeout=3.0)
        except Exception:
            pass

    def wait_for_files(self, infohash: str, timeout: float = 35.0) -> list[dict[str, Any]]:
        """Poll TorrServer until torrent metadata is loaded and file list is available.

        Checks immediately and starts with short intervals (0.15s) so metadata
        shows up as soon as TorrServer has it, backing off to 1s per poll.
        """
        start_time = time.monotonic()
        delay = 0.15
        while True:
            try:
                info = self.get_torrent(infohash)
                files = info.get("file_stats", [])
                if files:
                    return files
            except Exception:
                pass
            if time.monotonic() - start_time >= timeout:
                break
            time.sleep(delay)
            delay = min(delay * 1.6, 1.0)

        raise TimeoutError("Timed out waiting for torrent metadata and file list")

    def get_stream_url(self, infohash: str, file_id: int | None = None, filename: str = "") -> str:
        """Build playback stream URL for a file in the torrent."""
        clean_name = filename.strip() or "video"
        safe_name = quote(clean_name)
        if file_id is not None:
            return f"{self.base_url}/stream/{safe_name}?link={infohash.lower()}&index={file_id}&play"
        return f"{self.base_url}/stream/{safe_name}?link={infohash.lower()}&play"

    def get_m3u_url(self, infohash: str) -> str:
        """Build M3U playlist URL for all files in the torrent."""
        return f"{self.base_url}/stream/fname?link={infohash.lower()}&m3u"


_TORRSERVER_DOWNLOAD_BASE = "https://github.com/YouROK/TorrServer/releases/latest/download"
_TORRSERVER_RELEASES_API = "https://api.github.com/repos/YouROK/TorrServer/releases/latest"


def get_torrserver_asset_name() -> str:
    """Resolve the official TorrServer release binary name for the current OS/arch."""
    mach = platform.machine().lower()
    if mach in ("x86_64", "amd64"):
        arch = "amd64"
    elif mach in ("aarch64", "arm64"):
        arch = "arm64"
    elif mach.startswith("armv7") or mach == "armhf":
        arch = "arm7"
    elif mach in ("i386", "i686", "x86"):
        arch = "386"
    else:
        raise RuntimeError(f"Unsupported CPU architecture for automatic TorrServer install: {mach}")

    if is_termux():
        if arch in ("arm64", "arm7", "amd64", "386"):
            return f"TorrServer-android-{arch}"
        raise RuntimeError(f"Unsupported Termux architecture: {mach}")
    if sys.platform == "win32":
        return f"TorrServer-windows-{arch}.exe"
    if sys.platform == "darwin":
        if arch not in ("amd64", "arm64"):
            raise RuntimeError(f"Unsupported macOS architecture: {mach}")
        return f"TorrServer-darwin-{arch}"
    return f"TorrServer-linux-{arch}"


def _download_binary(client: httpx.Client, url: str, part_path: Path) -> None:
    with client.stream("GET", url, timeout=120.0) as dl_resp:
        dl_resp.raise_for_status()
        with open(part_path, "wb") as f:
            for chunk in dl_resp.iter_bytes(chunk_size=65536):
                f.write(chunk)


def install_torrserver() -> Path:
    """Download the official latest TorrServer binary into tream's data/bin directory."""
    asset_name = get_torrserver_asset_name()
    bin_dir = get_data_dir() / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    bin_name = "torrserver.exe" if sys.platform == "win32" else "torrserver"
    dest_path = bin_dir / bin_name
    part_path = bin_dir / f"{bin_name}.part"

    direct_url = f"{_TORRSERVER_DOWNLOAD_BASE}/{asset_name}"
    try:
        with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": "tream"}) as client:
            try:
                _download_binary(client, direct_url, part_path)
            except Exception:
                rel_resp = client.get(_TORRSERVER_RELEASES_API)
                rel_resp.raise_for_status()
                assets = rel_resp.json().get("assets", [])
                match = next((a for a in assets if a.get("name") == asset_name), None)
                if not match or not match.get("browser_download_url"):
                    raise RuntimeError(f"Release asset '{asset_name}' not found in latest TorrServer release")
                _download_binary(client, match["browser_download_url"], part_path)

        if sys.platform != "win32":
            os.chmod(part_path, 0o755)
        part_path.replace(dest_path)
    except Exception:
        part_path.unlink(missing_ok=True)
        raise
    return dest_path


def ensure_torrserver_binary(configured_path: str = "torrserver") -> Path | None:
    """Locate TorrServer or offer to download it automatically in interactive terminals."""
    found = find_torrserver_binary(configured_path)
    if found is not None or not sys.stdin.isatty():
        return found

    from tream.utils.logging import spinner
    from tream.utils.ui import confirm_prompt

    if confirm_prompt("TorrServer binary not found. Download it automatically now?", default=True):
        with spinner("downloading torrserver..."):
            return install_torrserver()
    return None
