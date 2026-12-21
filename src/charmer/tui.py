"""The terminal session, screens' shared frame and questions in either interface."""

import codecs
import errno
import locale
import os
import sys
import termios
from contextlib import ExitStack, contextmanager, suppress
from itertools import zip_longest

from . import __version__, util

try:
    import curses
except ImportError:
    curses = None

_ui = None
_PX, _PY = 2, 1
_UTF8 = codecs.lookup(locale.getencoding()).name == "utf-8"
_ASCII = str.maketrans({"✓": "ok", "✗": "x", "›": ">", "●": "*", "○": "o", "─": "-", "·": "-", "–": "-",
                        "┌": "+", "┐": "+", "└": "+", "┘": "+", "│": "|", "×": "x", "…": "~",
                        "↑": "^", "↓": "v", "←": "<", "→": ">"})


def run(fn, *, line=False, no_color=False):
    """Call fn with a Frame (None in line mode). Return the launch plan after teardown."""
    global _ui
    if not os.isatty(0) or not os.isatty(1):
        raise util.CharmerError("charmer needs a terminal", "use --profile, direct or -r with a session id")
    if line or os.getenv("CHARMER_LINE") == "1":
        return fn(None)

    started = False

    def start(win):
        global _ui
        nonlocal started
        started = True
        _ui = Frame(win, no_color)
        if "ESCDELAY" not in os.environ:
            curses.set_escdelay(25)  # A lone Esc should not wait a second for a keypad sequence.
        attrs = termios.tcgetattr(0)
        attrs[0] &= ~termios.IXON  # Otherwise Ctrl-S freezes output instead of saving.
        termios.tcsetattr(0, termios.TCSANOW, attrs)
        curses.def_prog_mode()
        return fn(_ui)

    term = os.getenv("TERM")
    unknown_term = curses is not None and not term
    if curses and term and term != "dumb":
        try:
            with ExitStack() as restore:
                curses.setupterm()
                for fd in (0, 1):
                    attrs = termios.tcgetattr(fd)
                    if attrs[0] & termios.ISTRIP or attrs[2] & termios.CSIZE != termios.CS8:
                        raise curses.error  # Seven-bit terminals corrupt multibyte input.
                    restore.callback(termios.tcsetattr, fd, termios.TCSANOW, attrs)
                return curses.wrapper(start)
        except (curses.error, termios.error, OSError) as exc:
            if isinstance(exc, OSError) and exc.errno not in (errno.EIO, errno.ENXIO, errno.EBADF) and os.isatty(0):
                raise
            if started:  # Replaying a screen in line mode could repeat a write.
                raise util.CharmerError("the terminal stopped responding", "try charmer --line") from None
            unknown_term = isinstance(exc, curses.error) and "could not find terminal" in str(exc)
        finally:
            _ui = None
    hint = " For the full screen, try TERM=xterm-256color." if unknown_term else ""
    print("Using line mode." + hint, file=sys.stderr)
    return fn(None)


@contextmanager
def suspended():
    if _ui is None:
        yield
        return
    curses.def_prog_mode()
    curses.endwin()  # Give the external program a normal terminal, including echo.
    try:
        yield
        print("Press Enter to return to charmer.", file=sys.stderr, flush=True)
        sys.stdin.readline()
    finally:
        curses.reset_prog_mode()
        _ui.win.refresh()


def _text(value, newlines=False):
    text = util.clean(value, newlines=newlines)
    return text if _UTF8 else text.translate(_ASCII).encode("ascii", "replace").decode()


def _prefix(text, width):
    for i, char in enumerate(text):
        width -= util.cells(char)
        if width < 0:
            return text[:i]
    return text


def _clip(text, width):
    return text if util.cells(text) <= width else _prefix(text, width - 1) + _text("…")


def put(win, y, x, text, style=0):
    rows, cols = win.getmaxyx()
    if 0 <= y < rows and 0 <= x < cols - _PX:
        with suppress(curses.error):
            win.addstr(y, x, _clip(_text(text), cols - _PX - x), style)


def _move(key, index, last, page):
    steps = {"Up": -1, "k": -1, "Down": 1, "j": 1, "Home": -last, "End": last,
             "PgUp": -page, "PgDn": page}
    if key in steps:
        return max(0, min(last, index + steps[key]))


class Frame:
    def __init__(self, win, no_color=False):
        self.win = win
        self.body = None
        self.colors = {}
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        win.timeout(100)  # Blocking get_wch can miss a signal; timed get_wch loses UTF-8 prefixes.
        with suppress(curses.error):
            curses.curs_set(0)
        if not no_color and not os.getenv("NO_COLOR"):
            with suppress(curses.error, ValueError):  # A monochrome terminal has no color pairs.
                curses.use_default_colors()
                marks = {"✓": curses.COLOR_GREEN, "!": curses.COLOR_YELLOW, "✗": curses.COLOR_RED}
                for i, (mark, color) in enumerate(marks.items(), 1):
                    curses.init_pair(i, color, -1)
                    self.colors[mark] = curses.color_pair(i)

    def key(self):
        names = {8: "Backspace", 127: "Backspace", 9: "Tab", 10: "Enter", 13: "Enter", 27: "Esc",
                 19: "Ctrl-S", 7: "Ctrl-G", curses.KEY_BACKSPACE: "Backspace", curses.KEY_DC: "Delete",
                 curses.KEY_UP: "Up", curses.KEY_DOWN: "Down", curses.KEY_LEFT: "Left",
                 curses.KEY_RIGHT: "Right", curses.KEY_HOME: "Home", curses.KEY_END: "End",
                 curses.KEY_PPAGE: "PgUp", curses.KEY_NPAGE: "PgDn", curses.KEY_BTAB: "Shift-Tab",
                 curses.KEY_ENTER: "Enter", curses.KEY_RESIZE: "Resize"}
        while True:
            code = self.win.getch()
            if code == -1 and not os.isatty(0):  # A disconnected terminal returns ERR without waiting.
                raise curses.error
            if code == 3:
                self.decoder.reset()
                raise KeyboardInterrupt
            if code in names:
                if names[code] != "Resize":
                    self.decoder.reset()
                return names[code]
            if 32 <= code <= 255:
                try:
                    char = self.decoder.decode(bytes([code]))
                except UnicodeError:
                    self.decoder.reset()
                    raise util.CharmerError("could not read that character", "use a UTF-8 terminal") from None
                if char:
                    return char

    def draw(self, rows, cols):
        win = self.win
        width = cols - 2 * _PX
        state = _clip(_text(self.state), width)
        right = _PX + width - util.cells(state)
        put(win, _PY, _PX, _clip(_text(f"charmer {__version__} · {self.title}"), right - _PX - bool(state)), curses.A_BOLD)
        if state:
            put(win, _PY, right, state, self.colors.get(self.state[:1], 0))
        put(win, _PY + 1, _PX, "─" * width, curses.A_DIM)
        mark = self.message[:1]
        put(win, rows - _PY - 2, _PX, self.message)
        if mark in self.colors:
            put(win, rows - _PY - 2, _PX, mark, self.colors[mark])
        height = rows - 2 * _PY - 4
        if self.footer:
            height -= 1
            put(win, rows - _PY - 3, _PX, self.footer)
        self.body.draw(win, _PY + 2, _PX, width, height)
        x = _PX
        for key, label in self.keys.items():
            size = util.cells(_text(f"{key} {label} · "))
            if x + size + 6 > _PX + width:
                break
            put(win, rows - _PY - 1, x, key, curses.A_BOLD)
            put(win, rows - _PY - 1, x + util.cells(_text(key)), f" {label} · ")
            x += size
        put(win, rows - _PY - 1, x, "?", curses.A_BOLD)
        put(win, rows - _PY - 1, x + 1, " help")

    def paint(self, dialog=None):
        rows, cols = self.win.getmaxyx()
        self.win.erase()
        if rows < 24 or cols < 80:
            msg = f"Make the window at least 80×24 (now {cols}×{rows}), or press Esc."
            lines = list(TextView(msg).wrap(max(1, cols - 2 * _PX)))
            for i, line in enumerate(lines):
                put(self.win, (rows - len(lines)) // 2 + i, (cols - len(line)) // 2, line)
            return False
        if self.body:
            self.draw(rows, cols)
        if dialog:
            dialog.draw(self.win, rows, cols)
        return True

    def read(self, dialog=None):
        while True:
            ready = self.paint(dialog)
            self.win.refresh()
            key = self.key()
            if key == "Esc" or ready and key != "Resize":
                return key

    def show(self, title, body, keys, state="", message="", *, footer=""):
        """Handle navigation and help, then return the next screen action."""
        self.title, self.body, self.state = title, body, state
        self.keys = {**keys, "Esc": keys.get("Esc", "back"), **body.keys}
        self.message = message or footer
        self.footer = footer if message else ""
        width = self.win.getmaxyx()[1] - 2 * _PX
        if message and ("\n" in message or util.cells(_text(message)) > width):
            self.message, self.footer = footer, ""
            Dialog(title, message).run(self)
        while True:
            key = self.read()
            if body.handle(key):
                continue
            if key == "?":
                help_text = "\n".join(f"{name:14} {label}" for name, label in self.keys.items())
                Dialog(f"{title} · Help", help_text).run(self)
            else:
                key = {"q": "Esc", " ": "Space"}.get(key, key)
                if key in self.keys:
                    return key


class TextView:
    keys = {"↑↓/jk": "scroll", "PgUp/PgDn": "page", "Home/End": "ends"}

    def __init__(self, text):
        self.text = _text(text, newlines=True)
        self.top = self.last = self.page = 0
        self.width = None

    def wrap(self, width):
        for line in self.text.split("\n"):
            while (part := _prefix(line, width)) != line:
                end = part.rfind(" ")
                cut = end if end > 0 else len(part)
                yield line[:cut]
                line = line[cut:].lstrip()
            yield line

    def lines(self, width):
        if width != self.width:
            self.wrapped = list(self.wrap(width))
            self.width = width
        return self.wrapped

    def draw(self, win, y, x, width, height):
        lines = self.lines(width)
        self.last = max(0, len(lines) - height)
        self.top = min(self.top, self.last)
        self.page = height - bool(self.last)
        if self.top < self.last:
            height -= 1
            put(win, y + height, x, "↓ more · ↑↓ scroll", curses.A_DIM)
        for i, line in enumerate(lines[self.top:self.top + height]):
            put(win, y + i, x, line)

    def handle(self, key):
        index = _move(key, self.top, self.last, self.page)
        if index is not None:
            self.top = index
            return True


class TextInput:
    def __init__(self, value="", masked=False):
        self.value = value
        self.masked = masked
        self.pos = len(value)

    def draw(self, win, y, x, width, active):
        text = "*" * len(self.value) if self.masked else _text(self.value)
        left = text[:self.pos]
        if util.cells(left) > width - 3:
            left = _text("…") + _prefix(left[::-1], width - 4)[::-1]
        shown = _clip(left + text[self.pos:], width)
        put(win, y, x, shown + " " * (width - util.cells(shown)), curses.A_UNDERLINE if active else 0)
        if active:
            cursor = shown[len(left):len(left) + 1] or " "
            put(win, y, x + util.cells(left), cursor, curses.A_REVERSE)

    def handle(self, key):
        before, after = self.value[:self.pos], self.value[self.pos:]
        if key in ("Home", "End", "Left", "Right"):
            self.pos = _move({"Left": "Up", "Right": "Down"}.get(key, key), self.pos, len(self.value), 1)
        elif key == "Backspace":
            self.value = before[:-1] + after
            self.pos = max(0, self.pos - 1)
        elif key == "Delete":
            self.value = before + after[1:]
        elif len(key) == 1 and key.isprintable():
            self.value = before + key + after
            self.pos += 1
        else:
            return False
        return True


class List:
    keys = {"/": "filter", "↑↓/jk": "move", "PgUp/PgDn": "page", "Home/End": "ends"}

    def __init__(self, rows, header=(), empty="Nothing here yet. Esc goes back.", index=0):
        self.rows = [(_text(row),) if isinstance(row, str) else tuple(map(_text, row)) for row in rows]
        self.header, self.empty = tuple(map(_text, header)), empty
        self.matches = list(range(len(self.rows)))
        self.index = index
        self.top = self.page = 0
        self.filter = TextInput()
        self.editing = False

    @property
    def selected(self):
        return self.matches[self.index] if self.matches else None

    def draw(self, win, y, x, width, height):
        query = self.filter.value.casefold()
        self.matches = [i for i, row in enumerate(self.rows) if query in " ".join(row).casefold()]
        if query or self.editing:
            put(win, y, x, "/ ")
            self.filter.draw(win, y, x + 2, width - 2, self.editing)
            y += 1
            height -= 1
        self.page = height - bool(self.header)
        if not self.matches:
            put(win, y, x, "No matches. Press / to change the filter." if query else self.empty)
            return
        self.index = min(self.index, len(self.matches) - 1)
        if len(self.matches) > self.page:
            self.page -= 1
            put(win, y + height - 1, x + 2, f"{self.index + 1} of {len(self.matches)}", curses.A_DIM)
        self.top = min(self.index, max(self.top, self.index - self.page + 1))
        self.top = min(self.top, max(0, len(self.matches) - self.page))
        columns = zip_longest(self.header, *self.rows, fillvalue="")
        widths = [min(width, max(map(util.cells, col))) for col in columns]
        while sum(widths) + 2 * len(widths) > width:
            widths[widths.index(max(widths))] -= 1
        ids = self.matches[self.top:self.top + self.page]
        if self.header:
            ids.insert(0, None)
        for i, row_id in enumerate(ids):
            row = self.header if row_id is None else self.rows[row_id]
            parts = []
            for value, size in zip(row, widths):
                cell = _clip(value, size)
                parts.append(cell + " " * (size - util.cells(cell)))
            selected = row_id == self.selected
            attr = curses.A_REVERSE if selected else curses.A_DIM if row_id is None else 0
            put(win, y + i, x, ("› " if selected else "  ") + "  ".join(parts), attr)

    def handle(self, key):
        if self.editing:
            if key == "Esc":
                self.filter = TextInput()
            if key in ("Esc", "Enter", "Up", "Down"):
                self.editing = False
            elif self.filter.handle(key):
                self.index = 0
            if key not in ("Up", "Down"):
                return True
        if key == "/":
            self.editing = True
            return True
        if key == "Esc" and self.filter.value:  # First back to the whole list.
            self.filter = TextInput()
            return True
        index = _move(key, self.index, len(self.matches) - 1, self.page)
        if index is not None:
            self.index = index
            return True
        return key == "Enter" and not self.matches


class Dialog:
    def __init__(self, title, body, buttons=("Close",), focus=0, field=None):
        self.title, self.body, self.buttons = title, TextView(body), buttons
        self.field = field
        self.focus = -1 if field else focus

    def draw(self, win, rows, cols):
        inner = cols - 2 * _PX
        width = min(inner - 4, 70)
        height = min(rows - 2 * _PY - 4, len(self.body.lines(width)) + 1 + bool(self.field))
        y, x = (rows - height) // 2, (cols - width) // 2
        # Clear the backing rows so fragments of the parent don't touch either border.
        for row in range(y - 1, y + height + 1):
            put(win, row, _PX, " " * inner)
        put(win, y - 1, x - 2, "┌" + "─" * (width + 2) + "┐")
        put(win, y - 1, x - 1, f" {_clip(_text(self.title), width)} ", curses.A_BOLD)
        for i in range(height):
            put(win, y + i, x - 2, "│" + " " * (width + 2) + "│")
        bottom = y + height
        put(win, bottom, x - 2, "└" + "─" * (width + 2) + "┘")
        self.body.draw(win, y, x, width, height - 1 - bool(self.field))
        if self.field:
            self.field.draw(win, bottom - 2, x, width, self.focus == -1)
        hint = "Enter or Esc close"
        if len(self.buttons) > 1:
            hint = "Tab or ←→ focus · Enter choose · Esc cancel"
            if not self.field and len(self.buttons) == 2:
                hint += f" · y {self.buttons[1]} · n cancel"
        bar = _clip(_text(hint), inner)
        put(win, rows - _PY - 1, _PX, bar + " " * (inner - util.cells(bar)), curses.A_BOLD)
        right = x + width
        for i in reversed(range(len(self.buttons))):
            label = f"[ {self.buttons[i]} ]"
            right -= util.cells(label)
            put(win, bottom - 1, right, label, curses.A_REVERSE if self.focus == i else 0)
            right -= 2

    def run(self, ui):
        count = len(self.buttons)
        while True:
            key = ui.read(self)
            if self.focus == -1 and self.field.handle(key):
                continue
            if key in ("Esc", "q", "n", "N"):
                return None
            if key == "Enter":
                return self.buttons[1 if self.focus == -1 else self.focus]
            if key in ("y", "Y") and count == 2:
                return self.buttons[1]
            if key in ("Tab", "Right", "Shift-Tab", "Left"):
                step = 1 if key in ("Tab", "Right") else -1
                first = -1 if self.field else 0
                self.focus = first + (self.focus + step - first) % (count - first)
            else:
                self.body.handle(key)


class Form:
    keys = {"Ctrl-S": "save", "Tab": "next", "Space": "toggle", "Shift-Tab": "previous"}

    hints = {}

    def __init__(self, fields, *, masked=(), choices=None):
        self.fields = {name: TextInput(value, name in masked) for name, value in fields.items()}
        self.choices = choices or {}
        self.saved = self.values
        self.errors = {}
        self.index = 0

    @property
    def values(self):
        return {name: field.value for name, field in self.fields.items()}

    def draw(self, win, y, x, width, height):
        indent = max(map(util.cells, self.fields)) + 2
        for i, (name, field) in enumerate(self.fields.items()):
            put(win, y, x, name, curses.A_BOLD if i == self.index else 0)
            field.draw(win, y, x + indent, width - indent, i == self.index)
            if name in self.errors:
                put(win, y + 1, x + 2, "! " + self.errors[name])
            elif name in self.hints:
                put(win, y + 1, x + indent, self.hints[name], curses.A_DIM)
            y += 2

    def handle(self, key):
        names = list(self.fields)
        name = names[self.index]
        if key in ("Tab", "Down", "Enter", "Up", "Shift-Tab"):
            step = -1 if key in ("Up", "Shift-Tab") else 1
            self.index = (self.index + step) % len(names)
        elif name in self.choices:
            if key not in (" ", "Left", "Right"):
                return False
            options = self.choices[name]
            i = options.index(self.fields[name].value) + (-1 if key == "Left" else 1)
            self.fields[name] = TextInput(options[i % len(options)])
        else:
            return self.fields[name].handle(key)
        return True


def confirm(title, body, action, safe_default=True):
    if _ui:
        return Dialog(title, body, ("Cancel", action), int(not safe_default)).run(_ui) == action
    question = _text(body, newlines=True).rstrip()
    if "?" not in question:
        question += f"\n{_text(action)}?"
    print(question, "[y/N]" if safe_default else "[Y/n]", end=" ", file=sys.stderr, flush=True)
    answer = sys.stdin.readline()
    return answer.strip().lower() in ("y", "yes") or (answer == "\n" and not safe_default)


def choose(title, rows, empty="Nothing to choose from."):
    if _ui:
        items = List(rows, empty=empty + " Esc goes back.")
        if _ui.show(title, items, {"Enter": "choose"}) == "Enter":
            return items.selected
        return None
    if not rows:
        print(_text(empty), file=sys.stderr)
        return None
    print(_text(title), file=sys.stderr)
    for i, row in enumerate(rows, 1):
        print(f"{i}. {_text(row)}", file=sys.stderr)
    print("Number (Enter cancels): ", end="", file=sys.stderr, flush=True)
    with suppress(ValueError):
        answer = int(sys.stdin.readline())
        if 1 <= answer <= len(rows):
            return answer - 1


@contextmanager
def waiting(text):
    """Name a wait on the network. Ctrl-C stops that and returns to the screen."""
    status(text)
    try:
        yield
    except KeyboardInterrupt:
        raise util.CharmerError("cancelled") from None


def status(text):
    suffix = _text(" · Ctrl-C cancels")
    if _ui:
        win = _ui.win
        if _ui.paint():
            rows, cols = win.getmaxyx()
            width = cols - 2 * _PX
            put(win, rows - _PY - 2, _PX, " " * width)
            put(win, rows - _PY - 2, _PX, _clip(_text(text), width - util.cells(suffix)) + suffix)
        win.refresh()
    else:
        print(_text(text) + suffix, file=sys.stderr, flush=True)
