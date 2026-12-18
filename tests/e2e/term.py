"""Drive a real terminal by event-specific barriers, not screen snapshots."""

import contextlib
import errno
import os
import re
import select
import signal
import subprocess
import termios
import time

ESCAPE = re.compile(r"\033\][^\a\033]*(?:\a|\033\\)|\033\[[?=>]?[0-9;:]*[ -/]*[@-~]|\033[()][AB0]")


@contextlib.contextmanager
def child(argv, **options):
    with subprocess.Popen(argv, start_new_session=True, **options) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()


class Terminal:
    def __init__(self, argv, *, cwd, env, size=(40, 140), timeout=60):
        self.deadline = time.monotonic() + timeout
        self.raw = b""
        self.cursor = 0
        self.stack = contextlib.ExitStack()
        self.master, self.slave = os.openpty()
        self.stack.callback(os.close, self.slave)
        termios.tcsetwinsize(self.slave, size)
        self.before = termios.tcgetattr(self.master)  # macOS revokes the slave when the program exits.
        self.process = self.stack.enter_context(child(argv, cwd=cwd, env=env, stdin=self.slave,
                                                      stdout=self.slave, stderr=self.slave))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        os.close(self.master)  # First: macOS keeps a program that exits with unread output until it is dropped.
        self.stack.close()

    def text(self, start=0):
        text = self.raw[start:].decode(errors="replace")
        return ESCAPE.sub("", re.sub(r"\033\[\d*C", " ", text))

    def wait(self, pattern, timeout=15):
        end = min(self.deadline, time.monotonic() + timeout)
        while time.monotonic() < end:
            # Cursor moves can replace literal spaces between words.
            if re.search(pattern.replace(" ", r"\s*"), self.text(self.cursor), re.S):
                self.cursor = len(self.raw)
                return
            if not select.select([self.master], [], [], 0.1)[0]:
                if self.process.poll() is not None:
                    break
                continue
            try:
                data = os.read(self.master, 65536)
            except OSError as e:
                if e.errno != errno.EIO:
                    raise
                break
            if not data or len(self.raw) > 2 << 20:
                break
            self.raw += data
        raise AssertionError(f"missing {pattern!r}, exit={self.process.poll()}: {self.text()[-1600:]}")

    def send(self, keys, *, answer=False):
        if answer:  # The client ignores early answers to trust questions.
            time.sleep(0.6)
        os.write(self.master, keys.encode())

    def finish(self):
        # Keep reading: on macOS leaving full-screen mode waits until the terminal has taken the output.
        while self.process.poll() is None and time.monotonic() < self.deadline:
            if select.select([self.master], [], [], 0.05)[0]:
                self.raw += os.read(self.master, 65536)
        status = self.process.wait(timeout=0)
        if status or termios.tcgetattr(self.master) != self.before:
            raise AssertionError(f"exit={status}, terminal not restored cleanly: {self.text()[-800:]}")
