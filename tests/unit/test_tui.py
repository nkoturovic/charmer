import curses
import errno
import io
import os
import sys
import termios
import unittest
from unittest.mock import patch

from charmer import tui, util


class Window:
    def __init__(self, *keys):
        self.size = (24, 80)
        self.delay = None
        self.keys = []
        self.frames = []
        self.writes = []
        self.feed(*keys)
        self.erase()

    def feed(self, *keys):
        for key in keys:
            if isinstance(key, str):
                self.keys.extend(key.encode())
            else:
                self.keys.append(key)

    def timeout(self, ms):
        self.delay = ms

    def getch(self):
        key = self.keys.pop(0)
        if isinstance(key, tuple):
            self.size = key
            return curses.KEY_RESIZE
        return key

    def getmaxyx(self):
        return self.size

    def erase(self):
        rows, cols = self.size
        self.grid = [[" "] * cols for _ in range(rows)]
        self.styles = [[0] * cols for _ in range(rows)]

    def addstr(self, y, x, text, style):
        assert x + util.cells(text) < self.size[1]
        self.writes.append(text)
        for char in text:
            width = util.cells(char)
            if width:
                self.grid[y][x:x + width] = [char] + [""] * (width - 1)
                self.styles[y][x:x + width] = [style] * width
                x += width
            else:
                self.grid[y][x - 1] += char

    def refresh(self):
        self.frames.append(["".join(row).rstrip() for row in self.grid])

    def focused(self):
        return "".join(c for row, attrs in zip(self.grid, self.styles)
                       for c, attr in zip(row, attrs) if attr & curses.A_REVERSE)


class Interface(unittest.TestCase):
    def setUp(self):
        self.win = Window()
        self.ui = tui.Frame(self.win)
        self.enterContext(patch.object(tui, "_ui", self.ui))
        self.enterContext(patch.object(tui, "_UTF8", True))

    def test_focus_and_shortcuts(self):
        for action in ("Remove", "Stop", "I agree", "Delete credentials", "Update", "Download", "Go back"):
            safe = action not in ("Update", "Download", "Go back")
            with self.subTest(action=action):
                self.win.feed("\n")
                self.assertEqual(tui.confirm(action, "Proceed?", action, safe), not safe)
                self.assertEqual(self.win.focused(), f"[ {'Cancel' if safe else action} ]")
                line = next(row for row in self.win.frames[-1] if "[ Cancel ]" in row)
                self.assertLess(line.index("Cancel"), line.index(action))
        for key in ("y", "n", "\x1b", "q", "\t", curses.KEY_RIGHT, curses.KEY_LEFT, curses.KEY_BTAB):
            self.win.feed(key)
            if key not in ("y", "n", "\x1b", "q"):
                self.win.feed("\n")
            self.assertEqual(tui.confirm("Remove profile", "Remove mine?", "Remove"), key not in ("n", "\x1b", "q"))

    def test_consent_scroll_and_parent_redraw_on_resize(self):
        self.win.feed("x", (40, 120), curses.KEY_END, "n")
        self.ui.show("Providers", tui.List(["First"]), {"x": "open"}, "✓ Ready")
        self.assertFalse(tui.confirm("Personal use", "First line\n" * 50 + "Last line", "I agree"))
        self.assertIn("↑↓ scroll", "".join(self.win.frames[1]))
        self.assertNotIn("Last line", "".join(self.win.frames[1]))
        self.assertIn("Last line", "".join(self.win.frames[-1]))
        self.assertEqual(len(self.win.frames[-1][1]), 118)
        self.assertIn("Providers", self.win.frames[-1][1])

    def test_dialog_clears_parent_text_inside_and_beside_its_borders(self):
        self.win.feed("x\n")
        self.ui.show("Parent", tui.TextView(("#" * 79 + "\n") * 20), {"x": "details"})
        tui.Dialog("Details", "Only the dialog belongs here").run(self.ui)
        frame = self.win.frames[-1]
        box = [line for line in frame if line.lstrip().startswith(("┌", "│", "└"))]
        self.assertEqual(len(box), 4)
        self.assertNotIn("#", "".join(box))
        self.assertIn("#", frame[3])

    def test_input_edits_and_masks_even_when_unfocused(self):
        field = tui.TextInput(masked=True)
        self.win.feed("qyn秘密", curses.KEY_LEFT, "z", 8, "\t\t\n")
        dialog = tui.Dialog("Add key", "Enter key", ("Cancel", "Save"), field=field)
        self.assertEqual(dialog.run(self.ui), "Save")
        self.assertEqual(field.value, "qyn秘密")
        self.assertIn("*****", "".join(self.win.writes))
        self.assertNotIn("qyn", "".join(self.win.writes))
        self.win.feed("\n")
        fresh = tui.Dialog("Add key", "Enter key", ("Cancel", "Save"), field=field)
        self.assertEqual(fresh.run(self.ui), "Save")

    def test_list_scroll_filter_and_original_index(self):
        self.win.feed(curses.KEY_NPAGE, "j", curses.KEY_END, "/FOo\n\n")
        rows = [f"row {i}" for i in range(35)]
        rows[3] = "foo"
        self.assertEqual(tui.choose("Choose", rows), 3)
        self.assertIn("› row 34", self.win.frames[3][19])
        self.assertEqual(self.win.frames[3][20], "    35 of 35")
        self.assertIn("› foo", self.win.frames[-1][4])
        self.assertNotIn("row 4", "".join(self.win.frames[-1]))
        self.assertNotIn(" of ", "".join(self.win.frames[-1]))
        self.win.feed("/row 1", curses.KEY_DOWN, "\n")  # an arrow leaves the filter field and moves on
        self.assertEqual(tui.choose("Choose", rows), 10)
        self.win.feed("/foo\n\x1b\x1b")
        self.assertIsNone(tui.choose("Choose", rows))
        self.assertIn("› foo", self.win.frames[-2][4])
        self.assertIn("1 of 35", self.win.frames[-1][20])
        self.win.feed("/none\x1bq")
        self.assertIsNone(tui.choose("Choose", rows))
        self.assertIn("No matches", "".join(self.win.frames[-2]))

    def test_empty_list_names_next_key(self):
        self.win.feed("\nq")
        self.ui.show("Sessions", tui.List([], empty="No sessions yet. Esc goes back."), {"Enter": "resume"})
        self.assertIn("Esc goes back", self.win.frames[-1][3])

    def test_no_color_keeps_bold_and_reverse_and_columns_use_cells(self):
        with patch.dict(os.environ, NO_COLOR="1"), patch.object(curses, "use_default_colors") as colors:
            ui = tui.Frame(self.win)
            colors.assert_not_called()
        items = tui.List([("界", "one"), ("é", "two")], header=("A", "B"))
        self.win.feed("q")
        ui.show("Profiles", items, {"Enter": "use"}, "✓ Ready", "✓ Saved")
        self.assertTrue(self.win.styles[1][2] & curses.A_BOLD)
        self.assertTrue(self.win.styles[3][4] & curses.A_DIM)
        self.assertTrue(self.win.styles[-2][2] & curses.A_BOLD)
        self.assertIn("› 界", self.win.focused())
        self.assertEqual(self.win.grid[4].index("o"), self.win.grid[5].index("t"))
        self.assertTrue(self.win.frames[-1][1].endswith("✓ Ready"))
        self.assertEqual(self.win.frames[-1][-3], "  ✓ Saved")

    def test_no_color_flag_and_empty_environment_value(self):
        self.enterContext(patch.dict(os.environ, NO_COLOR=""))
        self.enterContext(patch.object(curses, "use_default_colors"))
        self.enterContext(patch.object(curses, "color_pair", side_effect=lambda i: i))
        with patch.object(curses, "init_pair") as colors:
            tui.Frame(self.win, no_color=True)
            colors.assert_not_called()
            ui = tui.Frame(self.win)
        self.assertEqual(ui.colors, {"✓": 1, "!": 2, "✗": 3})
        self.win.feed("q")
        ui.show("Card", tui.TextView("Body"), {}, "! Attention", "✓ Saved", footer="! Restart needed")
        self.assertEqual([self.win.styles[y][2:4] for y in (-3, -4)], [[1, 0], [2, 0]])  # Both lines, only their marks.

    def test_help_includes_keys_dropped_from_bar(self):
        keys = {letter: f"action {letter}" for letter in "abcdefghij"}
        self.win.feed("?\x1bj", "q")
        self.ui.show("Actions", tui.TextView("Body"), keys)
        self.assertIn("? help", self.win.frames[0][-2])
        self.assertNotIn("action j", self.win.frames[0][-2])
        self.assertIn("action j", "".join(self.win.frames[1]))

    def test_question_mark_is_text_in_filters_and_fields(self):
        self.win.feed("/?\n\n?\x13")
        self.assertEqual(tui.choose("Questions", ["No", "Yes?"]), 1)
        form = tui.Form({"Name": ""})
        self.assertEqual(self.ui.show("Form", form, {}), "Ctrl-S")
        self.assertEqual(form.values["Name"], "?")
        self.assertNotIn("· Help", "".join(self.win.writes))

    def test_cut_text_has_a_dim_marker_and_pages_without_losing_a_line(self):
        view = tui.TextView("\n".join(str(i) for i in range(40)))
        self.win.feed("q", curses.KEY_NPAGE, curses.KEY_END, "q")
        self.ui.show("Report", view, {})
        self.assertEqual(self.win.frames[-1][-4], "  ↓ more · ↑↓ scroll")
        self.assertTrue(self.win.styles[-4][2] & curses.A_DIM)
        self.ui.show("Report", view, {})
        self.assertEqual(self.win.frames[-2][3], "  17")
        self.assertEqual(self.win.frames[-1][-4], "  39")
        self.assertNotIn("↓ more", "".join(self.win.frames[-1]))

    def test_small_window_ignores_actions_until_resize_or_escape(self):
        self.win.size = (23, 79)
        self.win.feed("yq\n", (24, 80), "n", (23, 80), "\x1b")
        self.assertFalse(tui.confirm("Remove", "Remove this?", "Remove"))
        self.assertEqual(self.win.frames[0][11].strip(), "Make the window at least 80×24 (now 79×23), or press Esc.")
        self.assertIsNone(tui.choose("Test", ["a"]))
        self.assertEqual(self.win.keys, [])

    def test_form_keeps_all_fields_after_inline_error(self):
        form = tui.Form({"Port": "", "Key": "", "Enabled": "no"}, masked={"Key"},
                        choices={"Enabled": ["no", "yes"]})
        self.win.feed("123\tqny7\t \x134\x13")
        self.assertEqual(self.ui.show("Settings", form, {}), "Ctrl-S")
        form.errors = {"Port": "Use 1234"}
        form.index = 0
        self.assertEqual(self.ui.show("Settings", form, {}), "Ctrl-S")
        self.assertEqual(form.values, {"Port": "1234", "Key": "qny7", "Enabled": "yes"})
        self.assertIn("123", self.win.frames[-2][3])
        self.assertIn("Use 1234", self.win.frames[-2][4])
        self.assertIn("****", self.win.frames[-2][5])
        self.assertNotIn("qny7", "".join(self.win.writes))

    def test_clean_clip_and_ascii(self):
        tui.put(self.win, 23, 73, "a\x1b\x07‮界ébc")
        self.assertEqual(self.win.writes[-1], "a界é…")
        with patch.object(tui, "_UTF8", False):
            tui.put(self.win, 0, 0, "✓ ! ✗ › ● ○ ─ · 1–4")
        self.assertEqual(self.win.writes[-1], "ok ! x > * o - - 1-4")
        with patch.object(self.win, "addstr", side_effect=curses.error):
            tui.put(self.win, 23, 0, "resize")

    def test_wait_and_long_result(self):
        self.win.feed("\nq")
        self.ui.show("Checks", tui.TextView(""), {}, message="✗ " + "界" * 80 + " Next step")
        self.assertIn("[ Close ]", "".join(self.win.frames[0]))
        self.assertIn("Next step", "".join(self.win.frames[0]))
        tui.status("Checking \x1bprovider, 2 of 4")
        self.assertEqual(self.win.frames[-1][-3], "  Checking provider, 2 of 4 · Ctrl-C cancels")

    def test_outer_margins_and_dialog_fit(self):
        for size in ((24, 80), (35, 120)):
            with self.subTest(size=size):
                self.win.size = size
                inner = size[1] - 4
                self.win.feed("q")
                self.ui.show("Frame", tui.TextView("Body"), {"a": "act"}, "✓ Ready", "m" * inner, footer="f" * size[1])
                self.assertEqual((self.win.frames[-1][0], self.win.frames[-1][-1]), ("", ""))
                self.assertEqual(self.win.frames[-1][2], "  " + "─" * inner)
                self.assertEqual(self.win.frames[-1][-4], "  " + "f" * (inner - 1) + "…")
                self.assertTrue(all((r[:2], r[-2:]) == ([" ", " "], [" ", " "]) for r in self.win.grid))
        self.win.size = (24, 80)
        self.win.feed("\n\n")
        tui.Dialog("Help", "\n".join(f"item {i}" for i in range(16))).run(self.ui)
        self.assertNotIn("↓ more", "".join(self.win.frames[-1]))
        tui.Dialog("Tall", "\n".join(f"line {i}" for i in range(30))).run(self.ui)
        self.assertEqual((self.win.frames[-1][0], self.win.frames[-1][-1]), ("", ""))
        self.assertTrue(self.win.frames[-1][2].startswith("   ┌") and self.win.frames[-1][21].startswith("   └"))
        self.assertTrue(all((r[:2], r[-2:]) == ([" ", " "], [" ", " "]) for r in self.win.grid))
        self.win.size = (10, 20)
        self.assertFalse(self.ui.paint())
        self.assertTrue(all((r[:2], r[-2:]) == ([" ", " "], [" ", " "]) for r in self.win.grid))

    @patch.object(os, "isatty", return_value=True)
    def test_finite_getch_preserves_utf8_prefix_across_timeout_and_resize(self, _):
        self.win.feed(0xe7, -1, curses.KEY_RESIZE, 0x95, -1, 0x8c, 3)
        self.assertEqual(self.win.delay, 100)
        self.assertEqual(self.ui.key(), "Resize")
        self.assertEqual(self.ui.key(), "界")
        with self.assertRaises(KeyboardInterrupt):
            self.ui.key()

    @patch.object(os, "isatty", return_value=True)
    def test_key_resets_utf8_decoder_after_invalid_bytes_and_named_keys(self, _):
        self.win.feed(0xe7, ord("a"), "b", 0xe7, 27, "界")
        with self.assertRaises(util.CharmerError):
            self.ui.key()
        self.assertEqual(self.ui.key(), "b")
        self.assertEqual(self.ui.key(), "Esc")
        self.assertEqual(self.ui.key(), "界")


class Session(unittest.TestCase):
    def setUp(self):
        self.win = Window()
        self.stderr = self.enterContext(patch.object(sys, "stderr", io.StringIO()))
        self.enterContext(patch.dict(os.environ, {"TERM": "xterm", "CHARMER_LINE": "0"}))
        os.environ.pop("ESCDELAY", None)
        self.enterContext(patch.object(os, "isatty", return_value=True))
        self.enterContext(patch.object(curses, "setupterm"))
        self.wrapper = self.enterContext(patch.object(curses, "wrapper", side_effect=lambda fn: fn(self.win)))
        self.delay = self.enterContext(patch.object(curses, "set_escdelay"))
        self.save = self.enterContext(patch.object(curses, "def_prog_mode"))
        self.enterContext(patch.object(termios, "tcgetattr", side_effect=lambda fd: [termios.IXON, 0, termios.CS8]))
        self.setattr = self.enterContext(patch.object(termios, "tcsetattr"))

    def test_screen_failure_restores_both_terminals_and_never_replays(self):
        visits = []

        def screen(ui):
            visits.append(ui)
            raise curses.error

        with self.assertRaises(util.CharmerError):
            tui.run(screen)
        self.assertEqual(len(visits), 1)
        self.delay.assert_called_once_with(25)
        modes = [(call.args[0], call.args[2][0]) for call in self.setattr.call_args_list]
        self.assertEqual(modes, [(0, 0), (1, termios.IXON), (0, termios.IXON)])
        self.assertIsNone(tui._ui)

    def test_file_error_is_not_a_terminal_failure(self):
        def save(ui):
            raise OSError(errno.ENOSPC, "No space left", "charmer.json")

        with self.assertRaises(OSError) as failure:
            tui.run(save)
        self.assertEqual(failure.exception.filename, "charmer.json")
        self.assertIsNone(tui._ui)
        self.assertFalse(self.stderr.getvalue())

    def test_lost_terminal_does_not_restart_the_screen(self):
        def fail(ui):
            raise error

        for error in [termios.error(), *(OSError(code, "failed") for code in (errno.EIO, errno.ENXIO, errno.EBADF))]:
            with self.subTest(error=error), self.assertRaisesRegex(util.CharmerError, "terminal stopped"):
                tui.run(fail)
        error = OSError("hangup")
        with patch.object(os, "isatty", side_effect=[True, True, False]):
            with self.assertRaisesRegex(util.CharmerError, "terminal stopped"):
                tui.run(fail)
        self.assertFalse(self.stderr.getvalue())

    def test_curses_entry_failure_after_start_does_not_offer_line_mode(self):
        with patch.object(self.win, "timeout", side_effect=curses.error), self.assertRaises(util.CharmerError):
            tui.run(lambda ui: self.fail("started a second interface"))

    def test_suspend_and_return_plan_only_after_teardown(self):
        def screen(ui):
            self.save.reset_mock()
            with tui.suspended():
                self.save.assert_called_once()
                end.assert_called_once()
                resume.assert_not_called()
            resume.assert_called_once()
            return "launch plan"

        with patch.object(curses, "endwin") as end, patch.object(curses, "reset_prog_mode") as resume:
            with patch.object(sys, "stdin", io.StringIO("\n")), patch.dict(os.environ, ESCDELAY="50"):
                self.assertEqual(tui.run(screen, no_color=True), "launch plan")
        self.delay.assert_not_called()
        self.assertIsNone(tui._ui)
        self.assertIn("Press Enter to return to charmer.", self.stderr.getvalue())
        self.assertTrue(self.win.frames)

    def test_line_mode_before_start_only_and_pipes_refused(self):
        with patch.dict(os.environ, TERM="dumb"):
            self.assertIsNone(tui.run(lambda ui: ui))
        self.assertNotIn("TERM=xterm-256color", self.stderr.getvalue())
        self.assertIsNone(tui.run(lambda ui: ui, line=True))
        with patch.dict(os.environ, CHARMER_LINE="1"):
            self.assertIsNone(tui.run(lambda ui: ui))
        with patch.object(os, "isatty", return_value=False), self.assertRaises(util.CharmerError):
            tui.run(lambda ui: ui)
        self.wrapper.assert_not_called()

    def test_only_unknown_or_unset_terminal_type_gets_a_term_hint(self):
        with patch.object(tui, "curses", None):
            self.assertIsNone(tui.run(lambda ui: ui))
        with patch.object(curses, "setupterm", side_effect=curses.error("could not find terminfo database")):
            self.assertIsNone(tui.run(lambda ui: ui))
        self.assertNotIn("TERM=", self.stderr.getvalue())
        with patch.object(curses, "setupterm", side_effect=curses.error("setupterm: could not find terminal")):
            self.assertIsNone(tui.run(lambda ui: ui))
        os.environ.pop("TERM")
        self.assertIsNone(tui.run(lambda ui: ui))
        self.assertEqual(self.stderr.getvalue().count("TERM=xterm-256color"), 2)

    def test_empty_line_choice_never_asks_for_a_number(self):
        with patch.object(sys, "stdin", io.StringIO("1\n")) as source:
            self.assertIsNone(tui.choose("Choose", []))
            self.assertEqual(source.tell(), 0)
        self.assertIn("Nothing to choose from.", self.stderr.getvalue())
        self.assertNotIn("Number", self.stderr.getvalue())

    def test_line_prompts_once_on_stderr_and_eof_declines(self):
        with patch.object(sys, "stdin", io.StringIO("\ny\n2\n\n")):
            self.assertFalse(tui.confirm("Remove", "Remove mine?", "Remove"))
            self.assertTrue(tui.confirm("Sign out", "Sign out?", "Sign out"))
            self.assertEqual(tui.choose("Which?", ["a", "b\x1b"]), 1)
            self.assertTrue(tui.confirm("Launch", "Launch mine?", "Launch", False))
            self.assertFalse(tui.confirm("Update", "Update now?", "Update", False))
            self.assertIsNone(tui.choose("Choose", ["one"]))
        output = self.stderr.getvalue()
        self.assertEqual(output.count("Remove mine? [y/N]"), 1)
        self.assertIn("Launch mine? [Y/n]", output)
        self.assertIn("1. a\n2. b\n", output)
