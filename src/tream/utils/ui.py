from __future__ import annotations

from dataclasses import dataclass
import os
import re
import shutil
import sys
import textwrap
import time
from typing import Any, IO, Sequence

_MARKUP_RE = re.compile(r"\[(\/?[a-zA-Z0-9_ ]+)\]")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

_STYLE_CODES: dict[str, str] = {
    "bold": "1",
    "dim": "2",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "white": "37",
}

_BRAILLE_SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _supports_color(stream: IO[str]) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    return hasattr(stream, "isatty") and stream.isatty()


def _style_to_ansi(style: str) -> str:
    codes = [_STYLE_CODES[tok] for tok in style.lower().split() if tok in _STYLE_CODES]
    return f"\x1b[{';'.join(codes)}m" if codes else ""


def render_markup(text: str, color: bool = True) -> str:
    """Convert simple Rich-like [tag]...[/tag] markup to ANSI codes or plain text."""
    if not text or "[" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        tag = match.group(1).strip()
        if not color:
            if tag.startswith("/") or all(t in _STYLE_CODES for t in tag.lower().split()):
                return ""
            return match.group(0)
        if tag.startswith("/"):
            inner = tag[1:].strip()
            if not inner or all(t in _STYLE_CODES for t in inner.lower().split()):
                return "\x1b[0m"
            return match.group(0)
        ansi = _style_to_ansi(tag)
        return ansi if ansi else match.group(0)

    out = _MARKUP_RE.sub(_replace, text)
    if color and "\x1b[" in out and not out.endswith("\x1b[0m"):
        out += "\x1b[0m"
    return out


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _format_duration(seconds: float) -> str:
    sec = max(0, int(seconds))
    mins, secs = divmod(sec, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _format_size(num: float) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    val = float(max(0.0, num))
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{int(val)} B" if idx == 0 else f"{val:.1f} {units[idx]}"


@dataclass
class _Column:
    header: str
    justify: str = "left"
    style: str = ""
    max_width: int | None = None


class Table:
    """Minimal terminal table with column alignment and width-aware wrapping."""

    def __init__(
        self,
        title: str = "",
        title_style: str = "",
        header_style: str = "bold",
        show_lines: bool = False,
    ) -> None:
        self.title = title
        self.title_style = title_style
        self.header_style = header_style
        self.show_lines = show_lines
        self._columns: list[_Column] = []
        self._rows: list[list[str]] = []

    def add_column(
        self,
        header: str,
        justify: str = "left",
        style: str = "",
        overflow: str = "fold",
        max_width: int | None = None,
        no_wrap: bool = False,
    ) -> None:
        self._columns.append(_Column(header=header, justify=justify, style=style, max_width=max_width))

    def add_row(self, *cells: Any) -> None:
        self._rows.append([str(c) for c in cells])

    def render(self, term_width: int = 100, color: bool = True) -> str:
        if not self._columns:
            return ""

        ncols = len(self._columns)
        widths = [len(c.header) for c in self._columns]
        for row in self._rows:
            for idx in range(min(ncols, len(row))):
                cell_plain = strip_ansi(render_markup(row[idx], color=False))
                widths[idx] = max(widths[idx], len(cell_plain))

        for idx, col in enumerate(self._columns):
            if col.max_width is not None:
                widths[idx] = min(widths[idx], col.max_width)

        # Shrink widest flexible column if total exceeds terminal width
        sep_width = 2 * (ncols - 1)
        total = sum(widths) + sep_width
        if total > term_width and ncols > 1:
            flex_idx = max(range(ncols), key=lambda i: widths[i])
            allowed = max(16, widths[flex_idx] - (total - term_width))
            widths[flex_idx] = allowed

        def _fmt_cell(text: str, width: int, justify: str, style: str) -> str:
            aligned = text.rjust(width) if justify == "right" else text.ljust(width)
            if color and style:
                ansi = _style_to_ansi(style)
                if ansi:
                    return f"{ansi}{aligned}\x1b[0m"
            return aligned

        lines: list[str] = []
        if self.title:
            title_txt = render_markup(self.title, color=color)
            if color and self.title_style:
                ansi = _style_to_ansi(self.title_style)
                if ansi:
                    title_txt = f"{ansi}{title_txt}\x1b[0m"
            lines.append(title_txt)

        header_cells = [
            _fmt_cell(col.header[: widths[i]], widths[i], col.justify, self.header_style)
            for i, col in enumerate(self._columns)
        ]
        lines.append("  ".join(header_cells))
        lines.append("  ".join("─" * widths[i] for i in range(ncols)))

        for row in self._rows:
            wrapped_cols: list[list[str]] = []
            for i, col in enumerate(self._columns):
                raw = row[i] if i < len(row) else ""
                plain = strip_ansi(render_markup(raw, color=False))
                wrapped = textwrap.wrap(plain, width=widths[i]) or [""]
                wrapped_cols.append(wrapped)

            row_height = max(len(w) for w in wrapped_cols)
            for line_idx in range(row_height):
                parts = []
                for i, col in enumerate(self._columns):
                    cell_line = wrapped_cols[i][line_idx] if line_idx < len(wrapped_cols[i]) else ""
                    parts.append(_fmt_cell(cell_line, widths[i], col.justify, col.style))
                lines.append("  ".join(parts))

        return "\n".join(lines)


class Console:
    """Lightweight stderr/stdout printer supporting simple Rich-like markup and Tables."""

    def __init__(self, stderr: bool = True, highlight: bool = False) -> None:
        self._stderr = stderr

    @property
    def stream(self) -> IO[str]:
        return sys.stderr if self._stderr else sys.stdout

    def print(self, obj: Any = "") -> None:
        stream = self.stream
        color = _supports_color(stream)
        if isinstance(obj, Table):
            width = shutil.get_terminal_size((100, 24)).columns
            text = obj.render(term_width=width, color=color)
        else:
            text = render_markup(str(obj), color=color)
        stream.write(text + "\n")
        stream.flush()

    def clear(self) -> None:
        stream = self.stream
        if hasattr(stream, "isatty") and stream.isatty():
            stream.write("\x1b[2J\x1b[H")
            stream.flush()


class ProgressBar:
    """Single-line terminal progress bar for downloads."""

    def __init__(
        self,
        description: str,
        total: int | None = None,
        completed: int = 0,
        stream: IO[str] | None = None,
    ) -> None:
        self.description = description
        self.total = total
        self.completed = completed
        self.stream = stream or sys.stderr
        self._is_tty = hasattr(self.stream, "isatty") and self.stream.isatty()
        self._start = time.monotonic()
        self._last_draw = 0.0
        self._last_completed = completed

    def __enter__(self) -> ProgressBar:
        self._start = time.monotonic()
        self._draw(force=True)
        return self

    def __exit__(self, *args: Any) -> None:
        self._draw(force=True)
        if self._is_tty:
            self.stream.write("\n")
            self.stream.flush()

    def update(
        self,
        completed: int | None = None,
        total: int | None = None,
        description: str | None = None,
    ) -> None:
        if completed is not None:
            self.completed = completed
        if total is not None:
            self.total = total
        if description is not None:
            self.description = description
        now = time.monotonic()
        if now - self._last_draw >= 0.1:
            self._draw()

    def _draw(self, force: bool = False) -> None:
        if not self._is_tty and not force:
            return
        now = time.monotonic()
        self._last_draw = now
        elapsed = max(0.001, now - self._start)
        delta_bytes = max(0, self.completed - self._last_completed)
        rate = delta_bytes / elapsed

        if self.total and self.total > 0:
            frac = min(1.0, self.completed / self.total)
            width = 24
            filled = int(width * frac)
            bar = "█" * filled + "░" * (width - filled)
            pct = f"{frac * 100:3.0f}%"
            size_part = f"{_format_size(self.completed)}/{_format_size(self.total)}"
            remaining = max(0, self.total - self.completed)
            eta = _format_duration(remaining / rate) if rate > 0 else "--:--"
            line = f"{self.description} [{bar}] {pct} {size_part} {_format_size(rate)}/s ETA {eta}"
        else:
            line = f"{self.description} {_format_size(self.completed)} {_format_size(rate)}/s"

        if self._is_tty:
            cols = shutil.get_terminal_size((100, 24)).columns
            self.stream.write(f"\r\x1b[2K{line[: max(20, cols - 1)]}")
        else:
            self.stream.write(line + "\n")
        self.stream.flush()


@dataclass
class Choice:
    title: str
    value: Any = None
    disabled: bool = False
    checked: bool = False


class Separator:
    def __init__(self, text: str = "───") -> None:
        self.title = text
        self.disabled = True
        self.value = None


def _clip_line(text: str, max_len: int) -> str:
    """Collapse newlines and truncate plain text cleanly with an ellipsis."""
    clean = " ".join(text.splitlines()).strip()
    if len(clean) <= max_len:
        return clean
    if max_len <= 1:
        return clean[:max_len]
    return clean[: max_len - 1] + "…"


def _read_ui_key() -> str:
    """Read one keypress (including arrow/page keys) on Unix or Windows."""
    if sys.platform == "win32":
        import msvcrt

        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            ext = msvcrt.getwch()
            return {
                "H": "UP",
                "P": "DOWN",
                "I": "PGUP",
                "Q": "PGDN",
                "G": "HOME",
                "O": "END",
            }.get(ext, "")
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch in ("\r", "\n"):
            return "ENTER"
        if ch == "\x1b":
            return "ESC"
        return ch

    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        raw = os.read(fd, 1)
        if not raw:
            raise EOFError
        if raw == b"\x03":
            raise KeyboardInterrupt
        if raw == b"\x04":
            raise EOFError
        if raw in (b"\r", b"\n"):
            return "ENTER"
        if raw == b"\x1b":
            ready, _, _ = select.select([fd], [], [], 0.03)
            if not ready:
                return "ESC"
            seq = os.read(fd, 1)
            if seq in (b"[", b"O"):
                ready2, _, _ = select.select([fd], [], [], 0.03)
                if ready2:
                    tail = os.read(fd, 1)
                    if tail == b"A":
                        return "UP"
                    if tail == b"B":
                        return "DOWN"
                    if tail == b"H":
                        return "HOME"
                    if tail == b"F":
                        return "END"
                    if tail in (b"1", b"4", b"5", b"6"):
                        ready3, _, _ = select.select([fd], [], [], 0.03)
                        if ready3:
                            os.read(fd, 1)
                        return {b"1": "HOME", b"4": "END", b"5": "PGUP", b"6": "PGDN"}[tail]
            return "ESC"
        return raw.decode("utf-8", errors="ignore")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _interactive_menu(
    prompt: str,
    choices: Sequence[Choice | Separator],
    multi: bool = False,
) -> Any:
    items = list(choices)
    selectable = [i for i, c in enumerate(items) if not isinstance(c, Separator) and not c.disabled]
    if not selectable:
        return [] if multi else None

    cursor = selectable[0]
    checked: set[int] = {i for i in selectable if getattr(items[i], "checked", False)}
    out = sys.stderr
    color = _supports_color(out)

    def _move(delta: int, wrap: bool = True) -> None:
        nonlocal cursor
        pos = selectable.index(cursor)
        if wrap:
            cursor = selectable[(pos + delta) % len(selectable)]
        else:
            cursor = selectable[max(0, min(len(selectable) - 1, pos + delta))]

    rendered_lines = 0

    def _render() -> None:
        nonlocal rendered_lines
        if rendered_lines > 0:
            out.write(f"\x1b[{rendered_lines}A\x1b[J")

        term_size = shutil.get_terminal_size((100, 24))
        max_rows = max(5, term_size.lines - 4)
        max_cols = max(24, term_size.columns - 2)

        start = 0
        if len(items) > max_rows:
            half = max_rows // 2
            start = max(0, min(cursor - half, len(items) - max_rows))
        window = items[start : start + max_rows]

        lines: list[str] = []
        hint = " (↑/↓ move, space toggle, a all, enter confirm)" if multi else ""
        header_text = _clip_line(f"{prompt}{hint}", max_cols - 2)
        if color:
            lines.append(f"\x1b[36m?\x1b[0m \x1b[1m{header_text}\x1b[0m")
        else:
            lines.append(f"? {header_text}")

        for offset, item in enumerate(window):
            idx = start + offset
            if isinstance(item, Separator) or item.disabled:
                label = _clip_line(item.title, max_cols - 2)
                lines.append(f"\x1b[2m  {label}\x1b[0m" if color else f"  {label}")
                continue

            is_cur = idx == cursor
            raw_label = f"{'[x]' if idx in checked else '[ ]'} {item.title}" if multi else item.title
            label = _clip_line(raw_label, max_cols - 2)
            if is_cur:
                if color:
                    lines.append(f"\x1b[1;36m❯\x1b[0m \x1b[1m{label}\x1b[0m")
                else:
                    lines.append(f"> {label}")
            else:
                lines.append(f"  {label}")

        out.write("\n".join(lines) + "\n")
        out.flush()
        rendered_lines = len(lines)

    out.write("\x1b[?25l")
    out.flush()
    try:
        while True:
            _render()
            key = _read_ui_key()
            if key in ("UP", "k"):
                _move(-1)
            elif key in ("DOWN", "j"):
                _move(1)
            elif key == "PGUP":
                _move(-10, wrap=False)
            elif key == "PGDN":
                _move(10, wrap=False)
            elif key == "HOME":
                cursor = selectable[0]
            elif key == "END":
                cursor = selectable[-1]
            elif multi and key == " ":
                if cursor in checked:
                    checked.remove(cursor)
                else:
                    checked.add(cursor)
            elif multi and key.lower() == "a":
                if len(checked) == len(selectable):
                    checked.clear()
                else:
                    checked = set(selectable)
            elif key == "ENTER":
                if multi:
                    return [items[i].value for i in selectable if i in checked]
                return items[cursor].value
            elif key in ("ESC", "q"):
                return None
    finally:
        if rendered_lines > 0:
            out.write(f"\x1b[{rendered_lines}A\x1b[J")
        out.write("\x1b[?25h")
        out.flush()


def select(prompt: str, choices: Sequence[Choice | Separator], use_indicator: bool = True) -> Any:
    return _interactive_menu(prompt, choices, multi=False)


def checkbox(prompt: str, choices: Sequence[Choice | Separator]) -> list[Any] | None:
    return _interactive_menu(prompt, choices, multi=True)


def text_prompt(prompt: str, default: str = "", instruction: str = "") -> str | None:
    suffix = f" {instruction}" if instruction else ""
    d_part = f" [{default}]" if default else ""
    sys.stderr.write(f"? {prompt}{d_part}{suffix} ")
    sys.stderr.flush()
    try:
        line = input()
    except (KeyboardInterrupt, EOFError):
        return None
    clean = line.strip()
    return clean if clean else default


def confirm_prompt(prompt: str, default: bool = False) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    sys.stderr.write(f"? {prompt} {hint} ")
    sys.stderr.flush()
    try:
        ans = input().strip().lower()
    except (KeyboardInterrupt, EOFError):
        return False
    if not ans:
        return default
    return ans in ("y", "yes")
