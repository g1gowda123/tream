from __future__ import annotations

from dataclasses import dataclass
import os
import re
import shutil
import signal
import sys
import textwrap
import threading
import time
from typing import Any, Callable, IO, Sequence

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
    quick_pick: bool = True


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


def _read_ui_key(resize_fd: int | None = None) -> str:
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
        if ch == "\x08":
            return "BACKSPACE"
        if ch == "\x1b":
            return "ESC"
        return ch

    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    watch_fds = [fd] + ([resize_fd] if resize_fd is not None else [])
    try:
        tty.setraw(fd)
        while True:
            ready_fds, _, _ = select.select(watch_fds, [], [])
            if resize_fd is not None and resize_fd in ready_fds:
                try:
                    os.read(resize_fd, 64)
                except OSError:
                    pass
                if fd not in ready_fds:
                    return "RESIZE"
            if fd in ready_fds:
                break

        raw = os.read(fd, 1)
        if not raw:
            raise EOFError
        if raw == b"\x03":
            raise KeyboardInterrupt
        if raw == b"\x04":
            raise EOFError
        if raw in (b"\x7f", b"\x08"):
            return "BACKSPACE"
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
    detail_getter: Callable[[Any], str] | None = None,
    filter_choices: Sequence[Choice] | None = None,
) -> Any:
    items = list(choices)
    pool_items = list(filter_choices) if filter_choices is not None else None
    selectable = [i for i, c in enumerate(items) if not isinstance(c, Separator) and not c.disabled]
    if not selectable:
        return [] if multi else None
    pool_selectable = (
        [i for i, c in enumerate(pool_items) if not isinstance(c, Separator) and not c.disabled]
        if pool_items is not None
        else selectable
    )

    cursor = selectable[0]
    checked: set[int] = {i for i in selectable if getattr(items[i], "checked", False)}
    filter_mode = False
    filter_text = ""
    was_filtering = False
    out = sys.stderr
    color = _supports_color(out)

    def _visible_state() -> tuple[list[Choice | Separator], list[int], list[int]]:
        if not filter_text:
            return items, list(range(len(items))), list(selectable)
        active = pool_items if pool_items is not None else items
        active_sel = pool_selectable if pool_items is not None else selectable
        tokens = filter_text.lower().split()
        vis_sel = [i for i in active_sel if all(tok in active[i].title.lower() for tok in tokens)]
        return active, vis_sel, vis_sel

    def _sync_cursor(vis_sel: list[int], force_reset: bool = False) -> None:
        nonlocal cursor
        if vis_sel and (force_reset or cursor not in vis_sel):
            cursor = vis_sel[0]

    def _move(delta: int, wrap: bool = True) -> None:
        nonlocal cursor
        _, _, vis_sel = _visible_state()
        if not vis_sel:
            return
        if cursor not in vis_sel:
            cursor = vis_sel[0]
            return
        pos = vis_sel.index(cursor)
        if wrap:
            cursor = vis_sel[(pos + delta) % len(vis_sel)]
        else:
            cursor = vis_sel[max(0, min(len(vis_sel) - 1, pos + delta))]

    prev_plain_lengths: list[int] = []

    def _erase_previous(cols_now: int) -> None:
        if not prev_plain_lengths:
            return
        rows = sum(max(1, (n + max(1, cols_now) - 1) // max(1, cols_now)) for n in prev_plain_lengths)
        out.write(f"\x1b[{rows}A\x1b[J")

    def _render() -> None:
        nonlocal prev_plain_lengths, was_filtering
        active_items, vis_indices, vis_sel = _visible_state()
        is_filtering = bool(filter_text)
        _sync_cursor(vis_sel, force_reset=(pool_items is not None and is_filtering != was_filtering))
        was_filtering = is_filtering
        term_size = shutil.get_terminal_size((100, 24))
        _erase_previous(term_size.columns)

        max_cols = max(24, term_size.columns - 2)

        detail_lines: list[str] = []
        if detail_getter is not None and vis_sel and cursor in vis_sel:
            detail_raw = detail_getter(active_items[cursor].value)
            if detail_raw:
                for line in detail_raw.splitlines():
                    wrapped = textwrap.wrap(line.strip(), width=max_cols) or [""]
                    detail_lines.extend(wrapped)
                detail_lines = detail_lines[:4]

        reserved = 4 + (len(detail_lines) + 1 if detail_lines else 0)
        max_rows = max(5, term_size.lines - reserved)

        start = 0
        if len(vis_indices) > max_rows and vis_sel:
            cur_pos = vis_indices.index(cursor) if cursor in vis_indices else 0
            half = max_rows // 2
            start = max(0, min(cur_pos - half, len(vis_indices) - max_rows))
        window = vis_indices[start : start + max_rows]

        lines: list[str] = []
        plain_lengths: list[int] = []

        if multi:
            hint = " (↑/↓ move, space toggle, a all, enter confirm)"
        elif filter_mode:
            hint = f" /{filter_text}_ (enter pick, esc clear)"
        elif filter_text:
            hint = f" [/{filter_text}] (esc clear)"
        elif len(selectable) > 4:
            hint = " (/ filter, 1-9 pick)"
        else:
            hint = ""

        header_text = _clip_line(f"{prompt}{hint}", max_cols - 2)
        if color:
            lines.append(f"\x1b[1;32m?\x1b[0m \x1b[1m{header_text}\x1b[0m")
        else:
            lines.append(f"? {header_text}")
        plain_lengths.append(len(f"? {header_text}"))

        if not window:
            empty_msg = _clip_line(f"(no matches for '{filter_text}')", max_cols - 2)
            lines.append(f"\x1b[2m  {empty_msg}\x1b[0m" if color else f"  {empty_msg}")
            plain_lengths.append(len(f"  {empty_msg}"))

        for idx in window:
            item = active_items[idx]
            if isinstance(item, Separator) or item.disabled:
                label = _clip_line(item.title, max_cols - 2)
                lines.append(f"\x1b[2m  {label}\x1b[0m" if color else f"  {label}")
                plain_lengths.append(len(f"  {label}"))
                continue

            is_cur = idx == cursor
            raw_label = f"{'[x]' if idx in checked else '[ ]'} {item.title}" if multi else item.title
            label = _clip_line(raw_label, max_cols - 2)
            if is_cur:
                if color:
                    lines.append(f"\x1b[1;32m❯ {label}\x1b[0m")
                else:
                    lines.append(f"> {label}")
            else:
                lines.append(f"  {label}")
            plain_lengths.append(len(f"> {label}"))

        if detail_lines:
            sep = "─" * min(max_cols, 48)
            lines.append(f"\x1b[2m{sep}\x1b[0m" if color else sep)
            plain_lengths.append(len(sep))
            for dline in detail_lines:
                lines.append(f"\x1b[2m{dline}\x1b[0m" if color else dline)
                plain_lengths.append(len(dline))

        out.write("\n".join(lines) + "\n")
        out.flush()
        prev_plain_lengths = plain_lengths

    resize_r: int | None = None
    resize_w: int | None = None
    old_winch: Any = None
    can_winch = (
        sys.platform != "win32"
        and hasattr(signal, "SIGWINCH")
        and threading.current_thread() is threading.main_thread()
    )
    if can_winch:
        try:
            resize_r, resize_w = os.pipe()
            os.set_blocking(resize_r, False)
            os.set_blocking(resize_w, False)
            old_winch = signal.getsignal(signal.SIGWINCH)

            def _on_winch(signum: int, frame: Any) -> None:
                if resize_w is not None:
                    try:
                        os.write(resize_w, b"\x01")
                    except OSError:
                        pass

            signal.signal(signal.SIGWINCH, _on_winch)
        except Exception:
            resize_r = None
            resize_w = None

    out.write("\x1b[?25l")
    out.flush()
    try:
        while True:
            _render()
            key = _read_ui_key(resize_fd=resize_r)
            if key == "RESIZE":
                continue
            active_items, _, vis_sel = _visible_state()
            if filter_mode:
                if key == "UP":
                    _move(-1)
                elif key == "DOWN":
                    _move(1)
                elif key == "PGUP":
                    _move(-10, wrap=False)
                elif key == "PGDN":
                    _move(10, wrap=False)
                elif key == "BACKSPACE":
                    filter_text = filter_text[:-1]
                    _, _, vis_sel = _visible_state()
                    _sync_cursor(vis_sel, force_reset=(pool_items is not None and not filter_text))
                elif key == "ESC":
                    filter_text = ""
                    filter_mode = False
                    _, _, vis_sel = _visible_state()
                    _sync_cursor(vis_sel, force_reset=(pool_items is not None))
                elif key == "ENTER":
                    if vis_sel and cursor in vis_sel:
                        return active_items[cursor].value
                    filter_text = ""
                    filter_mode = False
                    _, _, vis_sel = _visible_state()
                    _sync_cursor(vis_sel, force_reset=(pool_items is not None))
                elif len(key) == 1 and key.isprintable():
                    prev_empty = not filter_text
                    filter_text += key
                    _, _, vis_sel = _visible_state()
                    _sync_cursor(vis_sel, force_reset=(pool_items is not None and prev_empty))
                continue

            if not multi and key == "/":
                filter_mode = True
                continue
            if not multi and key in ("1", "2", "3", "4", "5", "6", "7", "8", "9"):
                quick_items = [i for i in vis_sel if getattr(active_items[i], "quick_pick", True)]
                pick_pos = int(key) - 1
                if 0 <= pick_pos < len(quick_items):
                    return active_items[quick_items[pick_pos]].value
            if key in ("UP", "k"):
                _move(-1)
            elif key in ("DOWN", "j"):
                _move(1)
            elif key == "PGUP":
                _move(-10, wrap=False)
            elif key == "PGDN":
                _move(10, wrap=False)
            elif key == "HOME" and vis_sel:
                cursor = vis_sel[0]
            elif key == "END" and vis_sel:
                cursor = vis_sel[-1]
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
                if vis_sel and cursor in vis_sel:
                    return active_items[cursor].value
            elif key == "ESC":
                if filter_text:
                    filter_text = ""
                    _, _, vis_sel = _visible_state()
                    _sync_cursor(vis_sel, force_reset=(pool_items is not None))
                else:
                    return None
            elif key == "q":
                return None
    finally:
        if can_winch and old_winch is not None:
            try:
                signal.signal(signal.SIGWINCH, old_winch)
            except Exception:
                pass
        for fd_to_close in (resize_r, resize_w):
            if fd_to_close is not None:
                try:
                    os.close(fd_to_close)
                except OSError:
                    pass
        _erase_previous(shutil.get_terminal_size((100, 24)).columns)
        out.write("\x1b[?25h")
        out.flush()


def select(
    prompt: str,
    choices: Sequence[Choice | Separator],
    use_indicator: bool = True,
    detail_getter: Callable[[Any], str] | None = None,
    filter_choices: Sequence[Choice] | None = None,
) -> Any:
    return _interactive_menu(
        prompt,
        choices,
        multi=False,
        detail_getter=detail_getter,
        filter_choices=filter_choices,
    )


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
