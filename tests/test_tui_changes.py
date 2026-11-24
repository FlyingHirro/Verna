"""The changes view, the undo screen and the side panel's changes count."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from App.cli import args as cli_args
from App.cli.client import HostError
from tests.test_tui_chat import delta
from tests.test_tui_palette import rich_session

DIFF = '--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old line\n+new line\n'


def sample():
    return {'tasks': [
        {'task_id': 't1', 'objective': 'First task',
         'files': [{'path': 'old.txt', 'state': 'modified', 'diff': None}]},
        {'task_id': 't2', 'objective': 'Fix the bug',
         'files': [{'path': 'a.py', 'state': 'modified', 'diff': DIFF},
                   {'path': 'b.bin', 'state': 'modified', 'diff': None},
                   {'path': 'c.py', 'state': 'created', 'diff': '+x\n'}]},
    ]}


class ChangesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = self.dir.name
        patcher = mock.patch('App.tui.app.settings_path', return_value=Path(self.folder) / 'cli-tui.json')
        patcher.start()
        self.addCleanup(patcher.stop)

    def app(self, session):
        from App.tui.app import VernaApp
        return VernaApp(session, cli_args.Options())

    def session(self, script=(), undo=None):
        session = rich_session(self.folder, script)
        session.client.diffs_asked = []

        def changes(diffs=True):
            session.client.diffs_asked.append(diffs)
            return sample()

        session.client.changes = changes
        session.client.undo_calls = []

        def do_undo(task_id, paths):
            session.client.undo_calls.append((task_id, list(paths)))
            if isinstance(undo, Exception):
                raise undo
            return undo or {'results': [{'path': p, 'ok': True, 'state': 'restored'} for p in paths]}

        session.client.undo = do_undo
        return session

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.02)
        await pilot.pause()

    async def type_line(self, pilot, text):
        await pilot.press(*text)
        await pilot.press('enter')

    async def test_changes_modal_shows_diff(self):
        from App.tui.changes import NO_PREVIEW, ChangesModal
        app = self.app(self.session())
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/changes')
            await self.wait_for(pilot, lambda: isinstance(app.screen, ChangesModal))
            modal = app.screen
            self.assertEqual(modal.stage, 'tasks')
            await pilot.press('enter')  # First task -> its files.
            await pilot.pause()
            self.assertEqual((modal.stage, modal.task_index), ('files', 0))
            await pilot.press('enter')
            await pilot.pause()
            self.assertEqual(modal.stage, 'diff')
            self.assertEqual(modal.diff_plain, NO_PREVIEW)
            await pilot.press('escape', 'escape')  # Back to the tasks.
            await pilot.pause()
            await pilot.press('down', 'enter', 'enter')  # 'Fix the bug' -> a.py
            await pilot.pause()
            self.assertEqual(modal.stage, 'diff')
            self.assertIn('+new line', modal.diff_plain)
            self.assertIn('-old line', modal.diff_plain)
            from App.tui.changes import diff_text
            from App.tui.widgets import palette
            colours = palette(app)
            text = diff_text(DIFF, colours)
            styles = {text.plain[s.start:s.end].strip(): str(s.style) for s in text.spans}
            self.assertEqual(styles['+new line'], colours['success'])
            self.assertEqual(styles['-old line'], colours['error'])
            await pilot.press('escape', 'escape', 'escape')
            await pilot.pause()
            self.assertFalse(isinstance(app.screen, ChangesModal))

    async def test_undo_modal_restores_selected(self):
        from App.tui.changes import UndoModal
        session = self.session()
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/undo')
            await self.wait_for(pilot, lambda: isinstance(app.screen, UndoModal))
            modal = app.screen
            self.assertEqual(modal.tasks[modal.task_index]['task_id'], 't2')  # The last task.
            self.assertEqual(modal.selected_paths, ['a.py', 'b.bin', 'c.py'])  # All ticked.
            await pilot.press('down', 'space')  # Untick b.bin.
            await pilot.pause()
            self.assertEqual(modal.selected_paths, ['a.py', 'c.py'])
            await pilot.press('r')
            await self.wait_for(pilot, lambda: modal.results is not None)
            self.assertEqual(session.client.undo_calls, [('t2', ['a.py', 'c.py'])])
            self.assertIn('a.py', modal.results_plain)
            self.assertIn('c.py', modal.results_plain)
            self.assertNotIn('b.bin', modal.results_plain)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, UndoModal))

    async def test_escape_while_restoring_waits_for_results(self):
        import threading
        from App.tui.changes import UndoModal
        session = self.session()
        gate = threading.Event()
        fast = session.client.undo

        def slow(task_id, paths):
            gate.wait(5)
            return fast(task_id, paths)

        session.client.undo = slow
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/undo')
            await self.wait_for(pilot, lambda: isinstance(app.screen, UndoModal))
            modal = app.screen
            await pilot.press('r')
            await self.wait_for(pilot, lambda: modal.busy)
            await pilot.press('escape')
            await pilot.pause()
            self.assertIs(app.screen, modal)
            self.assertIn('Restoring', modal.results_plain)
            gate.set()
            await self.wait_for(pilot, lambda: modal.results is not None)
            self.assertIn('a.py', modal.results_plain)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, UndoModal))

    async def test_undo_modal_switches_task_with_arrows(self):
        from App.tui.changes import UndoModal
        session = self.session()
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/undo')
            await self.wait_for(pilot, lambda: isinstance(app.screen, UndoModal))
            modal = app.screen
            await pilot.press('left')
            await pilot.pause()
            self.assertEqual(modal.selected_paths, ['old.txt'])
            await pilot.press('r')
            await self.wait_for(pilot, lambda: modal.results is not None)
            self.assertEqual(session.client.undo_calls, [('t1', ['old.txt'])])
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, UndoModal))

    async def test_undo_refused_shows_error(self):
        from App.tui.changes import UndoModal
        session = self.session(undo=HostError('Wait for the current answer to finish.', 409))
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/undo')
            await self.wait_for(pilot, lambda: isinstance(app.screen, UndoModal))
            modal = app.screen
            await pilot.press('r')
            await self.wait_for(pilot, lambda: bool(modal.error))
            self.assertIn('Wait for the current answer to finish.', modal.results_plain)
            self.assertIsNone(modal.results)
            self.assertFalse(modal.busy)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, UndoModal))

    async def test_side_panel_counts_changes(self):
        from tests.test_tui_home import text_of
        session = self.session([delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'hi')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            panel = app.chat.query_one('#side-changes')
            await self.wait_for(pilot, lambda: '4 files' in text_of(panel))
            self.assertTrue(session.client.diffs_asked)
            self.assertNotIn(True, session.client.diffs_asked)  # The count never fetches diffs.
            session.client.changes = lambda diffs=True: {'tasks': []}
            app.refresh_changes()
            await self.wait_for(pilot, lambda: '0 files' in text_of(panel))

    async def test_palette_has_changes_and_undo(self):
        from App.tui import palette
        app = self.app(self.session())
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            names = {e.name for e in palette.entries(app)}
            self.assertLessEqual({'Changes', 'Undo'}, names)


from tests.inference_isolation import isolate_module  # noqa: E402

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
