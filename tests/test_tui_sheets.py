"""Pickers and dialogs slide up from the bottom as sheets: title at the left, keys at the right."""
import time
import unittest

from App.cli import args as cli_args
from tests.test_tui_home import temp_settings, text_of
from tests.test_tui_palette import rich_session


class SheetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp_settings(self)

    def app(self, session):
        from App.tui.app import VernaApp
        return VernaApp(session, cli_args.Options())

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.02)
        await pilot.pause()

    def test_sheet_header(self):
        from App.tui.modals import sheet_header
        from App.tui.widgets import PALETTE
        line = sheet_header('Keys', (('esc', ' close'),), dict(PALETTE, foreground='#ffffff'), 30)
        self.assertEqual(len(line.plain), 30)
        self.assertTrue(line.plain.startswith('Keys ─'))
        self.assertTrue(line.plain.endswith('─ esc close'))

    async def check_sheet(self, app, pilot, title, last_hint):
        card = app.screen.query_one('.modal-card')
        await pilot.pause()
        self.assertEqual(card.region.bottom, app.size.height)
        header = text_of(card.query_one('.modal-title'))
        self.assertTrue(header.startswith(title), header)
        self.assertTrue(header.rstrip().endswith(last_hint), header)

    async def test_theme_picker_help_and_changes_are_sheets(self):
        from App.tui.changes import ChangesModal
        from App.tui.modals import HelpModal
        from App.tui.pickers import PickerModal
        session = rich_session('.')
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.action_theme()
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            await self.check_sheet(app, pilot, app.screen.heading, 'cancel')
            await pilot.press('escape')
            await pilot.press('f1')
            await self.wait_for(pilot, lambda: isinstance(app.screen, HelpModal))
            await self.check_sheet(app, pilot, 'Keys', 'close')
            await pilot.press('escape')
            await pilot.pause()
            app.push_screen(ChangesModal({'tasks': []}))
            await self.wait_for(pilot, lambda: isinstance(app.screen, ChangesModal))
            await self.check_sheet(app, pilot, 'Changes', 'close')


if __name__ == '__main__':
    unittest.main()
