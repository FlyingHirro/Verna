import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "App"))

from cli import args as cli_args
from cli import install, print_mode
from cli.session_types import TurnResult


class FakeSession:
    conversation_id = "conv-1"

    def __init__(self, events=(), result=None, confirm=None):
        self.events = list(events)
        self.result = result or TurnResult(text="", status="completed")
        self.confirm = confirm
        self.calls = []
        self.answers = []

    def run_turn(self, text, *, attachments=(), autonomous=False, on_event, on_confirm, on_menu):
        self.calls.append({"text": text, "autonomous": autonomous})
        for event in self.events:
            on_event(event)
        if self.confirm:
            self.answers.append(on_confirm(self.confirm))
        return self.result


def delta(text):
    return {"kind": "text", "data": {"kind": "delta", "text": text}}


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def run(options, session, stdin=None):
    out = io.StringIO()
    code = print_mode.run(options, session, out, stdin if stdin is not None else FakeTTY(""))
    return code, out.getvalue()


class ParseTests(unittest.TestCase):
    def test_parse_flags(self):
        o = cli_args.parse([])
        self.assertIsNone(o.prompt)
        self.assertFalse(o.print_mode)
        self.assertEqual(o.output_format, "text")
        self.assertFalse(o.continue_latest)
        self.assertIsNone(o.resume)
        self.assertFalse(o.autonomous)
        self.assertFalse(o.install_path)
        self.assertFalse(o.version)
        o = cli_args.parse(["-p", "hello", "--output-format", "json"])
        self.assertTrue(o.print_mode)
        self.assertEqual((o.prompt, o.output_format), ("hello", "json"))
        self.assertTrue(cli_args.parse(["-c"]).continue_latest)
        self.assertTrue(cli_args.parse(["--continue"]).continue_latest)
        self.assertIs(cli_args.parse(["-r"]).resume, True)
        self.assertEqual(cli_args.parse(["-r", "abc123"]).resume, "abc123")
        self.assertEqual(cli_args.parse(["--resume", "abc"]).resume, "abc")
        o = cli_args.parse(["--model", "m", "--effort", "high"])
        self.assertEqual((o.model, o.effort), ("m", "high"))
        o = cli_args.parse(["--auto", "do task"])
        self.assertTrue(o.autonomous)
        self.assertEqual(o.prompt, "do task")
        self.assertTrue(cli_args.parse(["--install-path"]).install_path)
        self.assertTrue(cli_args.parse(["--version"]).version)

    def test_unknown_flag_exits_2(self):
        err = io.StringIO()
        old = sys.stderr
        sys.stderr = err
        try:
            with self.assertRaises(SystemExit) as ctx:
                cli_args.parse(["--nope"])
        finally:
            sys.stderr = old
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("usage", err.getvalue().lower())


class PrintModeTests(unittest.TestCase):
    def opts(self, **kw):
        base = dict(prompt="hi", print_mode=True)
        base.update(kw)
        return cli_args.Options(**base)

    def test_print_mode_text_json_stream_json(self):
        events = [delta("Hel"), delta("lo")]
        result = TurnResult(text="Hello", status="completed")
        code, out = run(self.opts(), FakeSession(events, result))
        self.assertEqual((code, out), (0, "Hello\n"))
        code, out = run(self.opts(output_format="json"), FakeSession(events, result))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"result": "Hello", "status": "completed", "conversation_id": "conv-1"})
        code, out = run(self.opts(output_format="stream-json"), FakeSession(events, result))
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[0]), events[0])
        self.assertEqual(json.loads(lines[1]), events[1])
        self.assertEqual(json.loads(lines[2])["result"], "Hello")

    def test_print_mode_declines_approvals(self):
        s = FakeSession(result=TurnResult("x", "completed"), confirm={"id": "1"})
        run(self.opts(), s)
        self.assertEqual(s.answers, ["no"])

    def test_print_mode_appends_piped_stdin(self):
        s = FakeSession(result=TurnResult("x", "completed"))
        run(self.opts(), s, stdin=io.StringIO("data here"))
        self.assertEqual(s.calls[0]["text"], "hi\n\ndata here")
        s = FakeSession(result=TurnResult("x", "completed"))
        run(self.opts(), s, stdin=FakeTTY("ignored"))
        self.assertEqual(s.calls[0]["text"], "hi")
        s = FakeSession(result=TurnResult("x", "completed"))
        run(self.opts(autonomous=True), s, stdin=io.StringIO(""))
        self.assertEqual(s.calls[0], {"text": "hi", "autonomous": True})

    def test_print_mode_exit_codes(self):
        for status, expected in [("completed", 0), ("incomplete", 3), ("interrupted", 3),
                                 ("error", 1), ("cancelled", 130)]:
            code, _ = run(self.opts(), FakeSession(result=TurnResult("t", status)))
            self.assertEqual(code, expected, status)

    def test_print_mode_utf8_output(self):
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, "utf-8")
        code = print_mode.run(self.opts(), FakeSession(result=TurnResult("ação ✓ 🚀", "completed")),
                              out, FakeTTY(""))
        out.flush()
        self.assertEqual(code, 0)
        self.assertEqual(raw.getvalue().decode("utf-8").rstrip(), "ação ✓ 🚀")


class FakeRegistry:
    HKEY_CURRENT_USER = 1
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_EXPAND_SZ = 2

    def __init__(self, path):
        self.path = path
        self.writes = 0

    def OpenKey(self, root, sub, reserved=0, access=0):
        return object()

    def QueryValueEx(self, key, name):
        if self.path is None:
            raise FileNotFoundError
        return self.path, self.REG_EXPAND_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self.path = value
        self.writes += 1

    def CloseKey(self, key):
        pass


class InstallTests(unittest.TestCase):
    def test_add_to_user_path_appends_once(self):
        reg = FakeRegistry(r"C:\Windows;C:\Tools")
        self.assertTrue(install.add_to_user_path(r"C:\Verna\bin", registry=reg))
        self.assertEqual(reg.path, r"C:\Windows;C:\Tools;C:\Verna\bin")
        self.assertFalse(install.add_to_user_path(r"C:\Verna\bin", registry=reg))
        self.assertEqual(reg.writes, 1)
        reg = FakeRegistry(r"C:\X;c:\verna\BIN\ ")
        self.assertFalse(install.add_to_user_path(r"C:\Verna\bin", registry=reg))
        reg = FakeRegistry(r"C:\X;C:\Verna\bin" + "\\")
        self.assertFalse(install.add_to_user_path(r"C:\Verna\bin", registry=reg))
        self.assertEqual(reg.writes, 0)
        reg = FakeRegistry(None)
        self.assertTrue(install.add_to_user_path(r"C:\Verna\bin", registry=reg))
        self.assertEqual(reg.path, r"C:\Verna\bin")


if __name__ == "__main__":
    unittest.main()
