"""The prompt's slash-command autofill: the matching commands above the input box.

Up/Down move the highlight (the panel slides one row at a time, so a press past the last shown
row is never wasted), Enter or Tab completes the highlighted command (Enter sends once the token
is a whole command), the list hides when the command is finished, Esc closes it, and Tab cycles
the turn modes only while the box is empty.
"""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from App.cli import args as cli_args
from App.cli import commands
from tests.test_tui_home import FakeSession
from tests.test_tui_palette import rich_session


class AutofillTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = self.dir.name
        patcher = mock.patch('App.tui.app.settings_path', return_value=Path(self.dir.name) / 'cli-tui.json')
        patcher.start()
        self.addCleanup(patcher.stop)

    def app(self, session=None, **options):
        from App.tui.app import VernaApp
        return VernaApp(session or FakeSession(), cli_args.Options(**options))

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.02)
        await pilot.pause()

    def hints(self, app):
        return app.screen.query_one('#command-hints')

    def prompt(self, app):
        return app.screen.query_one('#prompt')

    def test_every_command_has_a_name_and_a_description(self):
        from App.tui.app import TUI_COMMANDS
        from App.tui.widgets import command_entries
        entries = command_entries()
        names = [name for name, _args, _what in entries]
        self.assertEqual(names, sorted(set(commands.COMMANDS) | set(commands.PASSTHROUGH) | set(TUI_COMMANDS)))
        self.assertTrue(all(what.strip() for _name, _args, what in entries), entries)
        self.assertEqual(dict((name, args) for name, args, _what in entries)['rename'], '<title>')
        self.assertEqual(dict((name, args) for name, args, _what in entries)['keep'], '[note]')  # Night shift.

    async def test_slash_lists_the_commands_and_filters_as_you_type(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertFalse(self.hints(app).visible)
            await pilot.press(*'/')
            await pilot.pause()
            hints = self.hints(app)
            self.assertTrue(hints.visible)
            names = [entry[0] for entry in hints.candidates]
            self.assertEqual(names, sorted(names))
            self.assertIn('status', names)
            lines = hints.plain.splitlines()
            self.assertEqual(len(lines), hints.MAX_LINES + 1)  # The shown commands + the hidden count.
            self.assertTrue(lines[0].startswith('> /'), lines[0])
            self.assertTrue(lines[-1].endswith(f'{len(names) - hints.MAX_LINES} more'), lines[-1])
            await pilot.press(*'st')
            await pilot.pause()
            self.assertEqual([entry[0] for entry in hints.candidates], ['status'])
            await pilot.press(*'hello')  # '/sthello' matches nothing.
            await pilot.pause()
            self.assertFalse(hints.visible)
            self.prompt(app).clear()
            await pilot.pause()
            self.assertFalse(hints.visible)

    async def test_enter_completes_a_partial_command_then_runs_it(self):
        from App.tui.widgets import CommandOutput
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'/st')
            await pilot.pause()
            self.assertTrue(self.hints(app).pending())
            await pilot.press('enter')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text, '/status')
            self.assertEqual(session.calls, [])  # Completed, not sent.
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.chat is not None and app.chat.is_mounted)
            self.assertTrue(list(app.chat.transcript.query(CommandOutput)))
            self.assertEqual(session.calls, [])  # /status never reaches the model.

    async def test_command_that_needs_an_argument_gets_a_space(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'/re')
            await pilot.pause()
            self.assertEqual([entry[0] for entry in self.hints(app).candidates],
                             ['rename', 'restart', 'resume'])
            await pilot.press('enter')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text, '/rename ')

    async def test_up_and_down_move_the_highlight(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            hints = self.hints(app)
            await pilot.press(*'/')
            await pilot.pause()
            first = hints.chosen()[0]
            await pilot.press('down')
            await pilot.pause()
            second = hints.chosen()[0]
            self.assertNotEqual(first, second)
            self.assertEqual(hints.window()[0], 0)  # Still the first slice: the rows did not move.
            self.assertTrue(hints.plain.splitlines()[hints.selected - hints.window()[0]]
                            .startswith('> /' + second))
            await pilot.press('up')
            await pilot.pause()
            self.assertEqual(hints.chosen()[0], first)
            await pilot.press('enter')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text.rstrip(), '/' + first)  # commands that take an argument add a space
            self.assertEqual(app.mode, 'chat')  # Tab on an empty box still cycles modes; these do not.

    def highlighted_line(self, hints):
        """The rendered row carrying the highlight, or None when it is off the shown slice."""
        start, stop = hints.window()
        offset = hints.selected - start
        if not 0 <= offset < stop - start:
            return None
        return hints.plain.splitlines()[offset]

    async def test_every_shown_row_fits_the_panel(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            hints = self.hints(app)
            await pilot.press(*'/')
            await pilot.pause()
            self.assertGreater(len(hints.candidates), hints.MAX_LINES)
            self.assertEqual(hints.rows(), hints.MAX_LINES)
            self.assertLessEqual(len(hints.plain.splitlines()), hints.content_region.height)
            self.assertTrue(all(len(line) <= hints.content_region.width for line in hints.plain.splitlines()),
                            'a row must fit the panel width, not wrap into a hidden line')
            self.assertTrue(self.highlighted_line(hints).startswith('> /' + hints.chosen()[0]))

    async def test_the_highlight_is_a_solid_bar_across_the_row(self):
        from rich.style import Style
        from App.tui.widgets import palette
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'/')
            await pilot.pause()
            hints = self.hints(app)
            content = hints.content(palette(app))
            styles = [span.style if isinstance(span.style, Style) else Style.parse(str(span.style))
                      for span in content.spans]
            bars = [style for style in styles if style.bgcolor is not None]
            self.assertEqual(len(bars), 1)  # Only the selected row gets a background.
            self.assertTrue(bars[0].bold)
            self.assertEqual(str(bars[0]).lower(),
                             f"bold {str(app.theme_variables['background']).lower()}"
                             f" on {str(app.theme_variables['secondary']).lower()}")
            row = next(span for span, style in zip(content.spans, styles) if style == bars[0])
            self.assertEqual(row.start, 0)  # The bar starts at the '>' and fills the panel width.
            self.assertEqual(row.end, hints.content_region.width)
            self.assertEqual(content.plain.splitlines()[hints.selected - hints.window()[0]].rstrip(),
                             self.highlighted_line(hints).rstrip())

    async def test_the_panel_slides_one_row_per_press_past_the_last_shown_row(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            hints = self.hints(app)
            await pilot.press(*'/')
            await pilot.pause()
            rows = hints.rows()
            self.assertEqual(hints.window()[0], 0)
            for _ in range(rows - 1):  # Still inside the first slice: the rows do not move.
                await pilot.press('down')
                await pilot.pause()
            self.assertEqual(hints.selected, rows - 1)
            self.assertEqual(hints.window()[0], 0)
            # The press on the last shown row lands on the next command and slides by exactly one.
            await pilot.press('down')
            await pilot.pause()
            self.assertEqual(hints.selected, rows)
            self.assertEqual(hints.window()[0], 1)
            self.assertTrue(self.highlighted_line(hints).startswith('> /' + hints.chosen()[0]))
            for _ in range(3):
                await pilot.press('down')
                await pilot.pause()
                self.assertEqual(hints.window()[0], hints.selected - rows + 1)
                self.assertTrue(self.highlighted_line(hints).startswith('> /' + hints.chosen()[0]))
            for _ in range(len(hints.candidates) - 1 - hints.selected):
                await pilot.press('down')
                await pilot.pause()
            self.assertEqual(hints.selected, len(hints.candidates) - 1)
            self.assertTrue(self.highlighted_line(hints).startswith('> /' + hints.chosen()[0]))
            await pilot.press('down')  # Wraps to the first command; the panel slides back.
            await pilot.pause()
            self.assertEqual(hints.selected, 0)
            self.assertEqual(hints.window()[0], 0)
            self.assertTrue(self.highlighted_line(hints).startswith('> /' + hints.chosen()[0]))

    async def test_a_short_terminal_shows_fewer_rows_and_keeps_the_highlight(self):
        app = self.app()
        async with app.run_test(size=(90, 16)) as pilot:
            await pilot.pause()
            await pilot.press(*'/')
            await pilot.pause()
            hints = self.hints(app)
            self.assertLess(hints.rows(), hints.MAX_LINES)  # The panel gives room to the prompt.
            self.assertLessEqual(hints.rows() + hints.RESERVE, hints.room())
            self.assertLessEqual(len(hints.plain.splitlines()), hints.content_region.height)
            self.assertLess(self.prompt(app).region.y, app.size.height)  # The box you type in is on screen.
            for _ in range(hints.rows() + 3):
                await pilot.press('down')
                await pilot.pause()
                self.assertTrue(self.highlighted_line(hints).startswith('> /' + hints.chosen()[0]),
                                self.highlighted_line(hints))

    async def test_tab_completes_the_command_being_typed(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'/st')
            await pilot.pause()
            await pilot.press('tab')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text, '/status')
            self.assertEqual(app.mode, 'chat')  # Completed, not sent, and the mode stayed put.
            self.assertFalse(self.hints(app).visible)  # A whole command: the list steps out.

    async def test_the_list_hides_when_the_command_is_fully_typed(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'/stat')
            await pilot.pause()
            self.assertTrue(self.hints(app).visible)
            await pilot.press('u', 's')  # '/status' is a whole command now.
            await pilot.pause()
            self.assertFalse(self.hints(app).visible)
            await pilot.press(*'us')  # Typing arguments after it keeps it hidden.
            await pilot.pause()
            self.assertFalse(self.hints(app).visible)
            for _ in range(4):  # '/statusus' back to '/stat'.
                await pilot.press('backspace')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text, '/stat')
            self.assertTrue(self.hints(app).visible)  # Back to a partial token: it returns.

    async def test_a_slash_after_blank_space_still_lists_commands(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press('space', *'/st')
            await pilot.pause()
            self.assertTrue(self.hints(app).visible)
            self.assertEqual([entry[0] for entry in self.hints(app).candidates], ['status'])

    async def test_tab_reopens_a_closed_list_and_completes_it(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'/mo')
            await pilot.pause()
            await pilot.press('escape')
            await pilot.pause()
            self.assertFalse(self.hints(app).visible)
            await pilot.press('tab')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text, '/model ')  # /model takes an argument.
            self.assertEqual(app.mode, 'chat')

    async def test_tab_cycles_modes_only_when_the_box_is_empty(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertEqual(app.mode, 'chat')
            await pilot.press('tab')
            await pilot.pause()
            self.assertEqual(app.mode, 'auto')
            await pilot.press(*'fix the failing tests')
            await pilot.pause()
            await pilot.press('tab')
            await pilot.pause()
            self.assertEqual(app.mode, 'auto')  # Typing a prompt: Tab leaves the mode alone.
            self.assertEqual(self.prompt(app).text, 'fix the failing tests')
            self.prompt(app).clear()
            await pilot.pause()
            await pilot.press('tab')
            await pilot.pause()
            self.assertEqual(app.mode, 'plan')

    async def test_tab_does_not_change_the_mode_inside_a_dialog(self):
        from textual.screen import ModalScreen
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press('f1')
            await self.wait_for(pilot, lambda: isinstance(app.screen, ModalScreen))
            await pilot.press('tab')
            await pilot.pause()
            self.assertEqual(app.mode, 'chat')  # Tab still moves focus inside dialogs.
            await pilot.press('escape')
            await pilot.pause()
            self.assertEqual(app.mode, 'chat')

    async def test_escape_closes_the_list_and_keeps_the_text(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'/mo')
            await pilot.pause()
            self.assertTrue(self.hints(app).visible)
            await pilot.press('escape')
            await pilot.pause()
            self.assertFalse(self.hints(app).visible)
            self.assertEqual(self.prompt(app).text, '/mo')

    async def test_chat_screen_shows_the_list_and_esc_closes_it(self):
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'hi')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.turns_finished > 0)
            self.assertEqual(session.calls[0]['text'], 'hi')
            await pilot.press(*'/')
            await pilot.pause()
            self.assertTrue(self.hints(app).visible)
            await pilot.press('escape')
            await pilot.pause()
            self.assertFalse(self.hints(app).visible)
            self.assertEqual(len(session.calls), 1)  # Esc interrupted nothing, sent nothing.


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
