import io
import json
import os
import sys
import unittest



from App.cli import args as cli_args
from App.cli import install, print_mode
from App.cli.session_types import TurnResult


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

    def test_inline_flag_removed(self):
        self.assertFalse(hasattr(cli_args.Options(), "inline"))
        err = io.StringIO()
        with patch.object(sys, "stderr", err), self.assertRaises(SystemExit) as ctx:
            cli_args.parse(["--inline"])
        self.assertEqual(ctx.exception.code, 2)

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

    def test_print_json_exposes_scoped_evidence(self):
        ledger = {'checks': [{'scope': 'selected', 'passed': True}], 'uncovered': ['main.py']}
        result = TurnResult(text='Needs full verification', status='incomplete', ledger=ledger)
        for fmt in ('json', 'stream-json'):
            code, out = run(self.opts(output_format=fmt), FakeSession([], result))
            self.assertNotEqual(code, 0)
            self.assertEqual(json.loads(out)['ledger'], ledger)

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
        s = FakeSession(result=TurnResult("x", "completed"),
                        confirm={"id": "1", "name": "run_command", "args": {"command": "dir"},
                                 "conversation_id": 41, "task_id": "t1"})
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


# --- part 6b: print-mode carry-overs, Session, model flag, entry point, shim -------------

import queue
import threading
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch

from App.cli.client import HostClient, HostError, HostLost
from tools import permissions


class FlushCounter(io.StringIO):
    def __init__(self):
        super().__init__()
        self.flushed_at = []

    def flush(self):
        self.flushed_at.append(self.getvalue().count("\n"))
        super().flush()


class PrintModeCarryOverTests(unittest.TestCase):
    def test_print_mode_stream_json_flushes_each_event(self):
        out = FlushCounter()
        options = cli_args.Options(prompt="hi", print_mode=True, output_format="stream-json")
        print_mode.run(options, FakeSession([delta("a"), delta("b")], TurnResult("ab", "completed")), out, FakeTTY(""))
        self.assertEqual(out.flushed_at[:2], [1, 2])

    def test_print_mode_without_prompt_or_stdin_exits_2(self):
        err = io.StringIO()
        session = FakeSession(result=TurnResult("x", "completed"))
        with patch.object(sys, "stderr", err):
            code, out = run(cli_args.Options(print_mode=True), session, stdin=FakeTTY(""))
        self.assertEqual(code, 2)
        self.assertEqual(session.calls, [])
        self.assertIn("prompt", err.getvalue().lower())


class FakeClient:
    """In-memory stand-in for HostClient: ``script(client, request_id)`` runs on send."""

    def __init__(self, script=None, on_cancel=None, models=None):
        self.queue = queue.Queue()
        self.script = script
        self.on_cancel = on_cancel
        self.model_list = models or []
        self.client_id = None
        self.conversation_id = None
        self.opened = None
        self.sent = []
        self.confirms = []
        self.menus = []
        self.cancels = 0
        self.selected = []
        self.streams_opened = 0
        self.closed = False
        self.send_error = None
        self.seq = 0

    def open_session(self, folder, conversation_id=None, continue_latest=False):
        self.opened = (folder, conversation_id, continue_latest)
        self.client_id = "c1"
        self.conversation_id = conversation_id
        return {"client_id": "c1", "conversation_id": conversation_id, "folder": folder, "project": None}

    def events(self, after=0):
        self.streams_opened += 1
        while True:
            item = self.queue.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    def close_events(self):
        self.closed = True
        self.queue.put(None)

    def push(self, event_kind, /, **data):
        self.seq += 1  # The host's wire shape: {"seq", "kind", "data"}.
        self.queue.put({"seq": self.seq, "kind": event_kind, "data": data})

    def send(self, text, *, attachments=(), autonomous=False, deep=False, thinking=None, permission):
        request_id = f"r{len(self.sent) + 1}"
        self.sent.append({"text": text, "attachments": list(attachments), "autonomous": autonomous, "deep": deep,
                          "thinking": thinking, "permission": permission})
        if self.script:
            self.script(self, request_id)
        if self.send_error:
            raise self.send_error
        self.conversation_id = self.conversation_id or 41
        return request_id

    def cancel(self):
        self.cancels += 1
        if self.on_cancel:
            self.on_cancel(self)
        return {"ok": True}

    def confirm(self, id, answer):
        self.confirms.append((id, answer))
        return {"ok": True}

    def menu(self, id, value):
        self.menus.append((id, value))
        return {"ok": True}

    def models(self):
        return {"directory": "C:/models", "models": self.model_list, "loaded": True}

    def set_model(self, path):
        self.selected.append(path)
        return {"ok": True}

    def thinking(self):
        return {"options": [{"value": "low"}, {"value": "high"}], "current": "low"}


class FakeConnection:
    def __init__(self, client):
        self.client = client
        self.owner = "desktop"
        self.owned = None
        self.closed = False

    def close(self):
        self.closed = True
        self.client.close_events()


def text_event(text, request_id, kind="delta"):
    return {"kind": kind, "text": text, "ui_request_id": request_id, "conversation_id": 41}


class SessionTests(unittest.TestCase):
    def setUp(self):
        level = patch.object(permissions, "get_level", return_value=permissions.ASK)
        level.start()
        self.addCleanup(level.stop)
        self.sessions = []

    def session(self, client, **options):
        from App.cli.session import Session
        session = Session(FakeConnection(client), "C:/proj", cli_args.Options(**options))
        self.sessions.append(session)
        self.addCleanup(session.close)
        return session

    def turn(self, session, text="hi", on_event=None, on_confirm=None, on_menu=None, **kw):
        events = []
        result = session.run_turn(text, on_event=on_event or events.append,
                                  on_confirm=on_confirm or (lambda e: "no"), on_menu=on_menu or (lambda e: None), **kw)
        return result, events

    def test_session_opens_stream_and_session_options(self):
        client = FakeClient()
        session = self.session(client, continue_latest=True)
        self.assertEqual(client.opened, ("C:/proj", None, True))
        deadline = time.monotonic() + 2
        while client.streams_opened == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(client.streams_opened, 1)  # Opened right away, before any turn.
        self.assertEqual(session.permission, permissions.ASK)
        client2 = FakeClient()
        self.session(client2, resume="12", permission=permissions.READ_ONLY)
        self.assertEqual(client2.opened, ("C:/proj", 12, False))
        self.assertEqual(self.sessions[-1].permission, permissions.READ_ONLY)
        client3 = FakeClient()
        self.session(client3, resume=True)  # Bare -r: the app shows a picker; nothing resumed here.
        self.assertEqual(client3.opened, ("C:/proj", None, False))
        session.close()
        self.assertTrue(client.closed)

    def test_session_run_turn_collects_text_and_finishes(self):
        def script(client, rid):
            client.push("text", **text_event("Hel", rid))
            client.push("text", **text_event("other", "someone-else"))
            client.push("finished", request_id="old", status="completed", result="stale")
            client.push("text", **text_event("lo", rid))
            client.push("finished", request_id=rid, conversation_id=41, status="completed", result="")

        client = FakeClient(script)
        session = self.session(client)
        session.deep_next = True
        session.effort = "high"
        result, events = self.turn(session, "hello", autonomous=True)
        self.assertEqual(result, TurnResult("Hello", "completed"))
        self.assertEqual(client.sent[0], {"text": "hello", "attachments": [], "autonomous": True, "deep": True,
                                          "thinking": "high", "permission": permissions.ASK})
        self.assertFalse(session.deep_next)
        self.assertEqual(session.conversation_id, 41)
        self.assertEqual([e["data"].get("text") for e in events if e["kind"] == "text"], ["Hel", "lo"])
        self.assertEqual(events[-1]["kind"], "finished")
        # A final result from the host wins over the streamed deltas.
        client.script = lambda c, rid: (c.push("text", **text_event("partial", rid)),
                                        c.push("finished", request_id=rid, status="incomplete", result="Final"))
        result, _ = self.turn(session)
        self.assertEqual(result, TurnResult("Final", "incomplete"))

    def test_session_answers_confirm_and_menu(self):
        def script(client, rid):
            client.push("confirm", id="k1", name="run_command", args={"command": "dir"})
            client.push("menu", id="m1", question="Pick", options=["a", "b"], allow_custom=False)
            client.push("finished", request_id=rid, status="completed", result="ok")

        client = FakeClient(script)
        session = self.session(client)
        seen = []
        result, _ = self.turn(session, on_confirm=lambda d: seen.append(d["name"]) or "conversation",
                              on_menu=lambda d: seen.append(d["question"]) or "b")
        self.assertEqual(result.status, "completed")
        self.assertEqual(seen, ["run_command", "Pick"])
        self.assertEqual(client.confirms, [("k1", "conversation")])
        self.assertEqual(client.menus, [("m1", "b")])

    def test_closed_before_prompt_opens_expires_it(self):
        def script(client, rid):
            client.push("confirm_closed", id="k1")
            client.push("confirm", id="k1", name="run_command", args={"command": "dir"},
                        conversation_id=41, task_id="t1")
            client.push("finished", request_id="r1", status="cancelled", result="")

        client = FakeClient(script)
        session = self.session(client)
        expired = []
        session.on_expired = expired.append

        def confirm(data):
            raise AssertionError("an expired prompt must not open")

        result, _ = self.turn(session, on_confirm=confirm)
        self.assertEqual(client.confirms, [("k1", "no")])
        self.assertEqual(expired, ["k1"])

    def test_session_reports_expired_open_prompt(self):
        def script(client, rid):
            client.push("confirm", id="k1", name="run_command", args={"command": "dir"},
                        conversation_id=41, task_id="t1")

        client = FakeClient(script)
        session = self.session(client)
        expired = threading.Event()
        seen = []
        session.on_expired = lambda pending_id: seen.append(pending_id) or expired.set()

        def confirm(data):
            client.push("confirm_closed", id=data["id"])  # The host timed the approval out.
            self.assertTrue(expired.wait(5), "on_expired was not called for the open prompt")
            client.push("finished", request_id="r1", status="cancelled", result="")
            return "no"

        result, _ = self.turn(session, on_confirm=confirm)
        self.assertEqual(seen, ["k1"])
        self.assertEqual(result.status, "cancelled")

    def test_session_marks_lost_on_host_closing_while_idle(self):
        client = FakeClient()
        session = self.session(client)
        lost = threading.Event()
        session.on_lost = lost.set
        client.push("host_closing", instance="abc")
        self.assertTrue(lost.wait(5))
        self.assertTrue(session.lost)

    def test_session_keyboard_interrupt_cancels_and_drains(self):
        def script(client, rid):
            client.rid = rid
            client.push("text", **text_event("Partial", rid))

        def on_cancel(client):
            client.push("text", **text_event(" more", client.rid))
            client.push("finished", request_id=client.rid, status="completed", result="Tarefa cancelada.")

        client = FakeClient(script, on_cancel)
        session = self.session(client)
        interrupted = []

        def on_event(event):
            if event["kind"] == "text" and not interrupted:
                interrupted.append(True)
                raise KeyboardInterrupt

        result, _ = self.turn(session, on_event=on_event)
        self.assertEqual(client.cancels, 1)
        self.assertEqual(result, TurnResult("Partial more", "cancelled"))
        self.assertFalse(session.lost)

    def test_session_host_lost_marks_interrupted(self):
        def script(client, rid):
            client.push("text", **text_event("Half", rid))
            client.queue.put(HostLost("The Verna engine closed the connection."))

        from App.cli import session as session_module
        client = FakeClient(script)
        with patch.object(session_module, "RESUME_WINDOW", 0):  # No reconnect attempt: lost at once.
            session = self.session(client)
            result, _ = self.turn(session)
        self.assertEqual(result, TurnResult("Half", "interrupted"))
        self.assertTrue(session.lost)
        result, _ = self.turn(session)
        self.assertEqual(result.status, "interrupted")
        self.assertEqual(len(client.sent), 1)  # A lost session never sends again.

    def test_a_dropped_stream_reopens_after_the_last_event_and_the_turn_goes_on(self):
        afters = []

        class Flaky(FakeClient):
            def events(self, after=0):
                afters.append(after)
                yield from super().events(after)

        def script(client, rid):
            client.push("text", **text_event("Half", rid))
            client.queue.put(HostLost("The Verna engine closed the connection."))  # A short drop...
            client.push("text", **text_event(" done", rid))  # ...then the same stream resumes.
            client.push("finished", request_id=rid, status="completed", result="Half done")

        client = Flaky(script)
        session = self.session(client)
        result, _ = self.turn(session)
        self.assertEqual(result, TurnResult("Half done", "completed"))
        self.assertFalse(session.lost)
        self.assertEqual(afters[-1], 1)  # Reopened after the last event seen, so nothing repeats.

    def test_session_cancel_gives_up_after_deadline(self):
        from App.cli import session as session_module
        grace = patch.object(session_module, "CANCEL_GRACE", 0.4)
        grace.start()
        self.addCleanup(grace.stop)

        def script(client, rid):
            client.push("text", **text_event("Partial", rid))

        client = FakeClient(script)  # cancel() never leads to a finished event (a tool ignores it).
        session = self.session(client)
        started = time.monotonic()
        result, _ = self.turn(session, on_event=lambda e: (_ for _ in ()).throw(KeyboardInterrupt))
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(result, TurnResult("Partial", "cancelled"))
        self.assertEqual(client.cancels, 1)
        self.assertTrue(session.turn_detached)
        client.script = None
        client.send_error = HostError("Wait for the current answer to finish or cancel it.", 409)
        result, _ = self.turn(session)
        self.assertEqual(result, TurnResult("Wait for the current answer to finish or cancel it.", "error"))

    def test_session_second_ctrl_c_gives_up_immediately(self):
        from App.cli import session as session_module
        grace = patch.object(session_module, "CANCEL_GRACE", 60)
        grace.start()
        self.addCleanup(grace.stop)

        def script(client, rid):
            client.rid = rid
            client.push("text", **text_event("One", rid))

        client = FakeClient(script, on_cancel=lambda c: c.push("text", **text_event(" two", c.rid)))

        def on_event(event):
            raise KeyboardInterrupt

        session = self.session(client)
        started = time.monotonic()
        result, _ = self.turn(session, on_event=on_event)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(result, TurnResult("One two", "cancelled"))
        self.assertEqual(client.cancels, 1)
        self.assertTrue(session.turn_detached)

    def test_session_ctrl_c_during_send_never_escapes(self):
        import _thread

        def interrupt(client, rid):
            client.rid = rid
            _thread.interrupt_main()  # A real Ctrl+C reaches the main thread while send is in flight.
            time.sleep(0.6)

        def on_cancel(client):
            client.push("finished", request_id=client.rid, status="completed", result="x")

        client = FakeClient(interrupt, on_cancel)
        session = self.session(client)
        result, _ = self.turn(session)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(client.cancels, 1)  # The host had accepted the message: cancelled and drained.
        self.assertFalse(session.turn_detached)
        client.send_error = HostError("Write a message.", 400)
        result, _ = self.turn(session)
        self.assertEqual(result, TurnResult("", "cancelled"))  # Not accepted: nothing to cancel.
        self.assertEqual(client.cancels, 1)

    def _cancel_from_thread(self, session, times=1, delay=0.2):
        def fire():
            time.sleep(delay)
            for _ in range(times):
                session.cancel()

        thread = threading.Thread(target=fire, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)

    def test_session_cancel_from_another_thread_cancels_once_and_drains(self):
        def script(client, rid):
            client.rid = rid
            client.push("text", **text_event("Partial", rid))

        def on_cancel(client):
            client.push("text", **text_event(" more", client.rid))
            client.push("finished", request_id=client.rid, status="completed", result="Tarefa cancelada.")

        client = FakeClient(script, on_cancel)
        session = self.session(client)
        self.assertFalse(session.cancel())  # No turn running: nothing to cancel.
        self._cancel_from_thread(session)
        result, _ = self.turn(session)
        self.assertEqual(result, TurnResult("Partial more", "cancelled"))
        self.assertEqual(client.cancels, 1)
        self.assertFalse(session.turn_detached)

    def test_session_cancel_starts_deadline_and_second_call_gives_up(self):
        from App.cli import session as session_module

        def script(client, rid):
            client.push("text", **text_event("Partial", rid))

        with patch.object(session_module, "CANCEL_GRACE", 0.4):
            client = FakeClient(script)  # The host never finishes the cancelled turn.
            session = self.session(client)
            self._cancel_from_thread(session)
            started = time.monotonic()
            result, _ = self.turn(session)
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual((result, client.cancels, session.turn_detached),
                             (TurnResult("Partial", "cancelled"), 1, True))
        with patch.object(session_module, "CANCEL_GRACE", 60):
            client = FakeClient(script)
            session = self.session(client)
            self._cancel_from_thread(session, times=2)
            started = time.monotonic()
            result, _ = self.turn(session)
            self.assertLess(time.monotonic() - started, 5)  # Gave up at once, not after 60 s.
            self.assertEqual((result.status, client.cancels, session.turn_detached), ("cancelled", 1, True))

    def test_session_cancel_during_send_cancels_once_accepted(self):
        holder = {}

        def script(client, rid):
            client.rid = rid
            self.assertTrue(holder["session"].cancel())  # The host has not answered the send yet.
            self.assertEqual(client.cancels, 0)

        def on_cancel(client):
            client.push("finished", request_id=client.rid, status="completed", result="x")

        client = FakeClient(script, on_cancel)
        session = holder["session"] = self.session(client)
        result, _ = self.turn(session)
        self.assertEqual((result.status, client.cancels, session.turn_detached), ("cancelled", 1, False))

    def test_session_keeps_idle_events(self):
        client = FakeClient()
        session = self.session(client)
        client.push("model", path="C:/m.gguf", unloaded=False)
        for i in range(250):
            client.push("progress", text=str(i))
        deadline = time.monotonic() + 2
        while client.queue.qsize() and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        events = session.take_idle_events()
        self.assertEqual(len(events), 200)
        self.assertEqual(events[-1]["data"]["text"], "249")
        self.assertEqual(session.take_idle_events(), [])
        client.push("model", path="C:/n.gguf", unloaded=False)
        time.sleep(0.1)
        self.assertEqual([e["kind"] for e in session.take_idle_events()], ["model"])

    def test_session_close_before_stream_opens_stops_reader(self):
        class SlowStream(FakeClient):
            """Like HostClient: close_events only reaches a stream once it is registered."""
            registered = False

            def events(self, after=0):
                time.sleep(0.3)  # Connecting; a close_events now finds no stream to shut.
                self.registered = True
                yield from super().events(after)

            def close_events(self):
                self.closed = True
                if self.registered:
                    self.queue.put(None)

        client = SlowStream()
        session = self.session(client)
        session.close()
        self.assertFalse(session._reader.is_alive())

    def test_run_turn_permission_override_is_per_turn(self):
        client = FakeClient(lambda c, rid: c.push("finished", request_id=rid, status="completed", result="ok"))
        session = self.session(client)
        result, _ = self.turn(session, permission=permissions.READ_ONLY)
        self.assertEqual(result.status, "completed")
        self.assertEqual(client.sent[-1]["permission"], permissions.READ_ONLY)
        self.assertEqual(session.permission, permissions.ASK)  # The session's own level is unchanged.
        self.turn(session)
        self.assertEqual(client.sent[-1]["permission"], permissions.ASK)
        self.turn(session, permission=None)
        self.assertEqual(client.sent[-1]["permission"], permissions.ASK)

    def test_model_flag_resolution(self):
        from App.cli.session import ModelChoiceError, resolve_model
        base = r"C:\models" if os.name == "nt" else "/models"
        models = [{"path": os.path.join(base, "Qwen3-8B-Q4.gguf"), "name": "Qwen3 8B"},
                  {"path": os.path.join(base, "gemma-3-4b.gguf"), "name": "Gemma 3"},
                  {"path": os.path.join(base, "sub", "gemma-3-4b-it.gguf"), "name": "Gemma 3"}]
        if os.name == "nt":  # Paths compare without case on Windows only.
            self.assertEqual(resolve_model(r"c:\MODELS\qwen3-8b-q4.gguf", models), models[0]["path"])
        self.assertEqual(resolve_model(models[0]["path"], models), models[0]["path"])
        self.assertEqual(resolve_model("QWEN3-8B-Q4", models), models[0]["path"])
        self.assertEqual(resolve_model("qwen3 8b", models), models[0]["path"])
        self.assertEqual(resolve_model("gemma-3-4b", models), models[1]["path"])
        with self.assertRaises(ModelChoiceError) as ctx:
            resolve_model("gemma 3", models)
        self.assertIn("gemma-3-4b.gguf", str(ctx.exception))
        self.assertIn("gemma-3-4b-it.gguf", str(ctx.exception))
        with self.assertRaises(ModelChoiceError) as ctx:
            resolve_model("llama", models)
        self.assertIn("Qwen3-8B-Q4.gguf", str(ctx.exception))
        client = FakeClient(models=models)
        session = self.session(client)
        self.assertEqual(session.select_model("qwen3-8b-q4"), models[0]["path"])
        self.assertEqual(client.selected, [models[0]["path"]])
        session.set_effort("HIGH")
        self.assertEqual(session.effort, "high")
        with self.assertRaises(ValueError) as ctx:
            session.set_effort("extreme")
        self.assertIn("low", str(ctx.exception))

    def test_model_flag_resolution_for_a_windows_host_paths(self):
        # A host on Windows sends paths this POSIX terminal cannot split with Path alone.
        from App.cli.commands import model_label
        from App.cli.session import resolve_model
        models = [{"path": r"C:\models\Qwen3-8B-Q4.gguf", "name": "Qwen3 8B"},
                  {"path": r"C:\models\sub\gemma-3-4b-it.gguf", "name": "Gemma 3"}]
        self.assertEqual(resolve_model(r"C:\models\Qwen3-8B-Q4.gguf", models), models[0]["path"])
        self.assertEqual(resolve_model("qwen3-8b-q4", models), models[0]["path"])
        self.assertEqual(resolve_model("gemma-3-4b-it", models), models[1]["path"])
        self.assertEqual(model_label(r"C:\models\gemma-3-4b-it.gguf"), "gemma-3-4b-it")
        self.assertEqual(model_label("gemma-3-4b-it.gguf"), "gemma-3-4b-it")


def make_engine(run):
    engine = Mock()
    engine._cores = {}
    listeners = []
    engine.publish = lambda kind, data: [fn(kind, data) for fn in list(listeners)]
    engine._add_listener.side_effect = lambda fn: listeners.append(fn) or (lambda: listeners.remove(fn))
    engine._run_desktop_task.side_effect = run
    engine.obter_opcoes_nivel_thinking.return_value = [{"value": "low"}, {"value": "high"}]
    engine.obter_nivel_thinking.return_value = "low"
    engine.listar_modelos.return_value = {"directory": "C:/models", "models": []}
    return engine


class MainTests(unittest.TestCase):
    def setUp(self):
        from tools import conversation_store as chats, workspace_store as store
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for p in (patch.object(chats, "DB_PATH", str(root / "chats.db")),
                  patch.object(store, "DB_PATH", root / "workspace.db"),
                  patch.object(permissions, "get_level", return_value=permissions.ASK)):
            p.start()
            self.addCleanup(p.stop)
        self.folder = root / "proj"
        self.folder.mkdir()

    def call_main(self, argv, connect, stdin=None):
        from App import verna_cli
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "stdout", out), patch.object(sys, "stderr", err), \
                patch.object(sys, "stdin", stdin if stdin is not None else FakeTTY("")):
            code = verna_cli.main(argv, connect=connect, folder=str(self.folder))
        return code, out.getvalue(), err.getvalue()

    def test_main_print_mode_end_to_end(self):
        from App.cli.bootstrap import Connection
        from App.local_host import LocalHost

        def run_task(cid, text, attachments, deep, autonomous, **kw):
            for piece in ("Hello ", "from Verna"):
                engine.publish("text", {"kind": "delta", "text": piece, "conversation_id": cid,
                                        "ui_request_id": kw["ui_request_id"]})
            return "Hello from Verna"

        engine = make_engine(run_task)
        host = LocalHost(engine, "desktop", Path(self.temp.name) / "cli-host.json")
        host.start()
        self.addCleanup(host.stop)
        connections = []

        def connect(folder):
            self.assertEqual(folder, str(self.folder))
            connection = Connection(HostClient(f"http://127.0.0.1:{host.port}", host.token), "desktop", None, folder)
            connections.append(connection)
            return connection

        code, out, err = self.call_main(["-p", "hi"], connect)
        self.assertEqual((code, out, err), (0, "Hello from Verna\n", ""))
        kw = engine._run_desktop_task.call_args.kwargs
        self.assertEqual(kw["permission_level"], permissions.ASK)
        self.assertEqual(kw["working_folder"].lower(), str(self.folder).lower())
        self.assertTrue(connections[0]._closed)
        code, out, _ = self.call_main(["-p", "hi", "--output-format", "json", "--effort", "high"], connect)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["result"], "Hello from Verna")
        self.assertEqual(engine._run_desktop_task.call_args.kwargs["thinking"], "high")
        code, _, err = self.call_main(["-p", "hi", "--effort", "extreme"], connect)
        self.assertEqual(code, 2)
        self.assertIn("extreme", err)

    def test_engine_prints_never_reach_cli_output(self):
        from App.cli.bootstrap import Connection
        from App.local_host import LocalHost

        def run_task(cid, text, attachments, deep, autonomous, **kw):
            print("[tool protocol] native tool call parsed")  # Engine diagnostics in an owner process.
            engine.publish("text", {"kind": "delta", "text": "Hello", "conversation_id": cid,
                                    "ui_request_id": kw["ui_request_id"]})
            return "Hello"

        engine = make_engine(run_task)
        host = LocalHost(engine, "cli", Path(self.temp.name) / "cli-host.json")
        host.start()
        self.addCleanup(host.stop)

        def connect(folder):
            print("[services] engine warm-up")
            return Connection(HostClient(f"http://127.0.0.1:{host.port}", host.token), "cli", None, folder)

        for fmt in ("json", "stream-json"):
            log = io.StringIO()
            out, err = io.StringIO(), io.StringIO()
            with patch.object(sys, "stdout", out), patch.object(sys, "stderr", err), \
                    patch.object(sys, "stdin", FakeTTY("")):
                from App import verna_cli
                code = verna_cli.main(["-p", "hi", "--output-format", fmt], connect=connect,
                                      folder=str(self.folder), engine_log=log)
                self.assertIs(sys.stdout, out)  # Restored.
            self.assertEqual(code, 0, err.getvalue())
            lines = out.getvalue().splitlines()
            self.assertTrue(all(json.loads(line) for line in lines), out.getvalue())  # Every line is JSON.
            self.assertEqual(json.loads(lines[-1])["result"], "Hello")
            self.assertIn("[tool protocol]", log.getvalue())
            self.assertIn("[services]", log.getvalue())

    def test_model_flag_says_loading_and_desktop_effect(self):
        path = r"C:\models\qwen.gguf" if os.name == "nt" else "/models/qwen.gguf"
        client = FakeClient(models=[{"path": path, "name": "Qwen", "selected": False}],
                            script=lambda c, rid: c.push("finished", request_id=rid, status="completed", result="ok"))
        code, out, err = self.call_main(["-p", "hi", "--model", "qwen"], lambda folder: FakeConnection(client))
        self.assertEqual((code, out), (0, "ok\n"))
        self.assertIn("Loading qwen…", err)
        self.assertIn("desktop app", err)  # FakeConnection's owner is the desktop.
        self.assertEqual(client.selected, [path])

    def test_main_print_without_prompt_exits_2_before_connecting(self):
        connect = Mock(side_effect=AssertionError("must not connect"))
        code, out, err = self.call_main(["-p"], connect)
        self.assertEqual(code, 2)
        self.assertIn("prompt", err.lower())
        connect.assert_not_called()

    def test_main_version(self):
        connect = Mock(side_effect=AssertionError("must not connect"))
        code, out, _ = self.call_main(["--version"], connect)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("verna "))

    def test_interactive_launches_tui(self):
        import App.tui
        calls = []

        def fake_tui(session, options, *, stdout=None, connect=None, session_factory=None):
            calls.append(("tui", session.folder, options.prompt, connect))
            return 4

        client = FakeClient()
        connect = lambda folder: FakeConnection(client)  # noqa: E731
        with patch.object(App.tui, "run_tui", fake_tui):
            code, out, err = self.call_main([], connect)
            self.assertEqual((code, err), (4, ""))
            code2, _, _ = self.call_main(["hello"], connect)
            code3, _, _ = self.call_main(["-p", "hi"], lambda folder: FakeConnection(FakeClient(
                lambda c, rid: c.push("finished", request_id=rid, status="completed", result="ok"))))
        self.assertEqual(code2, 4)
        self.assertEqual(code3, 0)  # Print mode never opens the TUI.
        self.assertEqual(calls, [("tui", str(self.folder), None, connect),
                                 ("tui", str(self.folder), "hello", connect)])
        self.assertTrue(client.closed)  # The session and connection are closed after the TUI exits.

    def test_restart_exit_code_relaunches_the_process(self):
        import App.tui
        import subprocess
        from App import verna_cli
        launched = []

        def fake_tui(session, options, **kw):
            return App.tui.RESTART_EXIT_CODE

        class FakeChild:
            waits = 0

            def wait(self):
                FakeChild.waits += 1
                if FakeChild.waits == 1:
                    raise KeyboardInterrupt  # Ctrl+C while waiting does not leave the terminal early.
                return 3

        def fake_popen(command, *a, **kw):
            launched.append(command)
            return FakeChild()

        with patch.object(App.tui, "run_tui", fake_tui), patch.object(subprocess, "Popen", fake_popen):
            code, out, err = self.call_main(["fix the failing tests"], lambda folder: FakeConnection(FakeClient()))
        # The old process waits for the new one and leaves with its code, so the shell
        # does not get its prompt back while the new TUI still owns the console.
        self.assertEqual((code, out, FakeChild.waits), (3, "", 2))
        self.assertIn("Restarting", err)
        self.assertEqual(launched[0][0], sys.executable)
        self.assertEqual(launched[0][1], str(Path(verna_cli.__file__).resolve()))
        self.assertEqual(launched[0][2:], ["fix the failing tests"])  # Same arguments, quoted by Popen.

    def test_interactive_without_textual_says_to_install_requirements(self):
        blocked = {name: None for name in list(sys.modules) if name == "textual" or name.startswith("textual.")}
        blocked["textual"] = None  # A None entry makes "import textual" raise ModuleNotFoundError.
        client = FakeClient()
        with patch.dict(sys.modules, blocked):
            for name in [n for n in sys.modules if n == "App.tui" or n.startswith("App.tui.")]:
                del sys.modules[name]
            code, out, err = self.call_main([], lambda folder: FakeConnection(client))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("textual", err)
        self.assertIn("pip install -r requirements.txt", err)
        self.assertNotIn("--inline", err)
        self.assertTrue(client.closed)

    def test_main_exit_codes(self):
        def failing(exc):
            def connect(folder):
                raise exc
            return connect

        code, _, err = self.call_main(["-p", "hi"], failing(HostLost("Could not reach the running Verna engine.")))
        self.assertEqual(code, 1)
        self.assertIn("Could not reach", err)
        self.assertEqual(self.call_main(["-p", "hi"], failing(KeyboardInterrupt()))[0], 130)

        client = FakeClient()
        client.open_session = Mock(side_effect=HostError("Conversation not found.", 400))
        code, _, err = self.call_main(["-p", "hi", "-r", "5"], lambda folder: FakeConnection(client))
        self.assertEqual(code, 1)
        self.assertIn("Conversation not found.", err)

        client = FakeClient(models=[{"path": r"C:\models\qwen.gguf", "name": "Qwen"}])
        code, _, err = self.call_main(["-p", "hi", "--model", "llama"], lambda folder: FakeConnection(client))
        self.assertEqual(code, 2)
        self.assertIn("qwen.gguf", err)
        self.assertTrue(client.closed)

        code, _, err = self.call_main(["-p", "hi", "-r", "abc"], lambda folder: FakeConnection(FakeClient()))
        self.assertEqual(code, 2)
        self.assertIn("abc", err)

        refuse = Mock(side_effect=AssertionError("must not connect"))
        code, _, err = self.call_main(["-p", "hi", "-r"], refuse)
        self.assertEqual(code, 2)
        self.assertIn("--resume", err)
        refuse.assert_not_called()


class ShimTests(unittest.TestCase):
    def test_shim_passes_cwd_and_args(self):
        # bin/verna.cmd on Windows, the bin/verna shell script elsewhere.
        shim = Path(__file__).resolve().parent.parent / "bin" / ("verna.cmd" if os.name == "nt" else "verna")
        with tempfile.TemporaryDirectory(suffix=" pasta ação") as cwd:
            env = {**os.environ, "VERNA_PYTHON": sys.executable}
            proc = subprocess.run([str(shim), "--version"], cwd=cwd, env=env, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertTrue(proc.stdout.decode("utf-8").startswith("verna "), proc.stdout)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == "__main__":
    unittest.main()
