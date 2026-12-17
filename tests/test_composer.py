# SPDX-License-Identifier: MIT
from contextlib import ExitStack, redirect_stdout
from io import StringIO
import os
import unittest
from unittest.mock import Mock, patch

from seconder import composer, picker, providers, screen, sessions, setup, terminal
from seconder.composer import Draft


class Layout(unittest.TestCase):
    def test_box_always_uses_last_rows(self):
        with patch.object(screen, "rich", return_value=False):
            for cols, height in ((30, 8), (80, 24), (150, 40)):
                for n in (0, 3, 1000):
                    body = [str(i) for i in range(n)]
                    rows, cursor, first, page = composer.layout(body, Draft("ask", 3), cols, height,
                                                                "status", "Footer   Enter")
                    self.assertEqual(len(rows), height)
                    self.assertEqual(rows[-4:-1], ["─" * cols, "❯ ask", "─" * cols])
                    self.assertIn("Footer", rows[-1])
                    self.assertEqual(cursor, (height - 2, 6))
                    if n > page:
                        self.assertIn(str(n - 1), rows[page - 1])
                        self.assertEqual(first, n - page)

    def test_scroll_keeps_draft(self):
        draft = Draft("current", 7, offset=6)
        rows, cursor, first, _ = composer.layout(["hi"] * 30, draft, 95, 20, "", "")
        self.assertEqual((first, cursor[0]), (9, 18))
        self.assertIn("current", rows[-3])
        self.assertIn("6 lines", rows[-5])

    def test_multiline_and_wide_characters(self):
        d = Draft()
        d.insert("abc界\nlonger than the field")
        for cols in [16, 50, 26]:
            rows, cursor, _, _ = composer.layout([], d, cols, 15, "status", "footer")
            self.assertEqual(cursor[0], 13)
            self.assertLessEqual(cursor[1], cols)
            self.assertEqual(len(rows), 15)
        d.pos = 4
        self.assertEqual(composer.input_rows(d, 10, 3)[1:], (0, 5))

    def test_paste_cannot_trigger_hotkeys(self):
        d = Draft()
        d.edit(b"\033[200~quit\r\nabc\033[2J\033[201~")
        self.assertEqual(d.value, "quit\nabc")
        d.edit(b"\033[D")
        d.edit(b"\x7f")
        d.edit(b"b")
        self.assertEqual(d.value, "quit\nabc")
        d.edit(b"\x15")
        self.assertFalse(d.value)

    def test_colors_optional(self):
        with patch.dict(os.environ, {"COLORTERM": "truecolor"}), patch.object(screen, "rich", return_value=True):
            os.environ.pop("NO_COLOR", None)
            self.assertIn("195;170;255", screen.paint("a", "1;36"))
            os.environ["NO_COLOR"] = "1"
            self.assertEqual(screen.paint("a", "1;36"), "a")

    def test_editing_reserves_letters_for_questions(self):
        d = Draft()
        for letter in "draft question":
            d.edit(letter.encode())
        self.assertEqual(d.value, "draft question")
        self.assertIn("included", terminal.footer(d))
        d.include = False
        self.assertIn("only", terminal.footer(d))


class Setup(unittest.TestCase):
    def pick(self, *events):
        with ExitStack() as stack:
            stack.enter_context(patch.object(picker, "rich", return_value=True))
            stack.enter_context(patch.object(picker.sys, "stdin", Mock(isatty=lambda: True, fileno=lambda: 0)))
            stack.enter_context(patch.object(picker.tty, "setcbreak"))
            stack.enter_context(patch.object(picker.termios, "tcgetattr"))
            restore = stack.enter_context(patch.object(picker.termios, "tcsetattr"))
            stack.enter_context(patch.object(picker, "read_event", side_effect=events))
            stack.enter_context(patch.object(picker.select, "select", return_value=([0], [], [])))
            stack.enter_context(patch.object(picker.shutil, "get_terminal_size", return_value=os.terminal_size((84, 24))))
            stack.enter_context(redirect_stdout(StringIO()))
            result = picker.choose("New session", "Providers", setup.provider_options(), initial=["codex", "claude"],
                                   extra_local=True)
            restore.assert_called_once()
            return result

    def test_space_toggle_and_author(self):
        self.assertEqual(self.pick(b"\033[B", b"a", b"\r"), ["claude", "codex"])
        self.assertEqual(self.pick(b" ", b"\r", b"j", b"j", b" ", b"\r"), ["claude", "gemini"])

    def test_clear_and_select_two_local_models(self):
        self.assertEqual(self.pick(b"\x7f", *([b"j"] * 4), b" ", b"\033[B", b" ", b"\r"), ["ollama", "ollama"])

    def test_mouse_click_toggles_once(self):
        self.assertEqual(self.pick(b"\033[<0;10;7M", b"\033[<0;10;7m", b"\r"), ["codex", "claude", "gemini"])
        self.assertRaises(picker.Back, self.pick, b"\033")

    def test_each_manual_signin_uses_only_its_own_site(self):
        for name, site in sessions.SITES.items():
            with patch.object(setup, "choose", side_effect=["browser", "done"]), \
                    patch.object(setup.webbrowser, "open_new_tab") as browser:
                self.assertIsNone(setup.signin(name, Mock()))
                browser.assert_called_once_with(site)
            with patch.object(setup, "choose", return_value="client"), \
                    patch.object(setup.webbrowser, "open_new_tab") as browser:
                self.assertIsNone(setup.signin(name, Mock()))
                browser.assert_not_called()

    def test_all_browser_routes_are_available_for_manual_sessions(self):
        self.assertEqual(set(sessions.SITES), set(setup.LABEL) - {"codex", "ollama", "other"})
        for name, url in sessions.SITES.items():
            self.assertTrue(url.startswith("https://"))
            people = [{"provider": n, "model": "", "effort": "default"} for n in (name, "other")]
            self.assertEqual(sessions.names(people), ["manual:" + name, "manual:other"])

    def test_other_provider_never_opens_an_arbitrary_site(self):
        with patch.object(setup, "choose", return_value="client"), patch.object(setup.webbrowser, "open_new_tab") as browser:
            setup.signin("other", Mock(), model="https://example.com")
            browser.assert_not_called()

    def test_standalone_signin_does_not_submit(self):
        with patch.object(setup, "choose", side_effect=["perplexity", "client"]), \
                patch.object(providers.Clients, "send") as send, patch.object(setup.webbrowser, "open_new_tab") as browser:
            setup.account_menu()
            send.assert_not_called()
            browser.assert_not_called()

    def test_codex_login_requires_selection(self):
        client = Mock()
        with patch.object(setup, "choose", side_effect=["current", "login"]), \
                patch.object(setup, "catalog", return_value={}), patch.object(setup, "header"), \
                patch.object(providers, "login", return_value=0) as login:
            setup.signin("codex", client)
            login.assert_not_called()
            setup.signin("codex", client)
            login.assert_called_once_with("codex")
            self.assertEqual(client.check_login.call_count, 3)

    def test_session_signin_routes_to_selected_model(self):
        people = [{"provider": "gemini", "model": "example"}, {"provider": "claude", "model": "reviewer"}]
        with patch.object(setup, "choose", return_value="1"), patch.object(setup, "signin") as login:
            setup.account_menu(people)
        self.assertEqual(login.call_args.args[0], "claude")
        self.assertEqual(login.call_args.args[2:], ("Reviewer", "reviewer"))
