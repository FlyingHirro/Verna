"""Ribbon (top line) and hint line (bottom line) of the full-screen app."""
import unittest


class BarsTests(unittest.TestCase):
    def test_meter(self):
        from App.tui import bars
        self.assertEqual(bars.meter(13400, 32768), (4, 41))
        self.assertEqual(bars.meter(None, 32768), (0, None))
        self.assertEqual(bars.meter(99999, 1000), (10, 100))
        self.assertEqual(bars.meter(0, 0), (0, None))

    def test_meter_text(self):
        from App.tui import bars
        self.assertEqual(bars.meter_text(13400, 32768), '▰▰▰▰▱▱▱▱▱▱ 41%')
        self.assertEqual(bars.meter_text(None, None), '')

    def test_ribbon_right(self):
        from App.tui import bars
        wide = bars.ribbon_right('QFN', 'Strata', 13400, 32768, cached=92, rate=38, generating=False, narrow=False)
        self.assertEqual(wide, 'QFN · Strata   ▰▰▰▰▱▱▱▱▱▱ 41%   92% cached')
        busy = bars.ribbon_right('QFN', 'Strata', 13400, 32768, cached=92, rate=38, generating=True, narrow=False)
        self.assertEqual(busy, 'QFN · Strata   ▰▰▰▰▱▱▱▱▱▱ 41%   38 tok/s')
        narrow = bars.ribbon_right('QFN', 'Strata', 13400, 32768, cached=92, rate=38, generating=False, narrow=True)
        self.assertEqual(narrow, '▰▰▰▰▱▱▱▱▱▱ 41%')
        bare = bars.ribbon_right('QFN', '', None, None, cached=None, rate=None, generating=False, narrow=False)
        self.assertEqual(bare, 'QFN')

    def test_hint_parts(self):
        from App.tui import bars
        self.assertEqual(bars.hint_parts('chat', 'idle', 'home'), ('chat', 'tab to switch', '@ file   ! shell   / command'))
        self.assertEqual(bars.hint_parts('chat', 'idle', 'chat'), ('chat', 'tab to switch', '/ finder   ctrl+g glance'))
        self.assertEqual(bars.hint_parts('auto', 'working', 'chat'), ('auto', '', 'esc stop   ctrl+t thinking   ctrl+o expand'))
        self.assertEqual(bars.hint_parts('auto', 'queued', 'chat')[1], 'sends when this turn ends')
        self.assertEqual(bars.hint_parts('plan', 'idle', 'chat')[1], 'reads only')
        self.assertEqual(bars.hint_parts('plan', 'working', 'chat')[1], 'reads only')
        self.assertEqual(bars.hint_parts('chat', 'behind', 'chat')[1], 'queued behind another request')
        self.assertEqual(bars.hint_parts('chat', 'interrupting', 'chat'), ('chat', 'interrupting…', 'esc give up'))
        self.assertEqual(bars.hint_parts('chat', 'waiting', 'chat', [('y', 'once'), ('n', 'no')]),
                         ('waiting on you', '', 'y once   n no'))

    def test_strip_text(self):
        from App.tui import bars
        steps = [('A', 'completed'), ('B', 'in_progress'), ('C', None)]
        text = bars.strip_text(steps, 60)
        self.assertTrue(text.startswith('plan  ● A   ◐ B   ○ C'), text)
        self.assertTrue(text.endswith('1/3'), text)
        self.assertEqual(len(text), 60)

    def test_strip_text_squeezes_done_steps_then_cuts(self):
        from App.tui import bars
        steps = [('Find the exit path', 'completed'), ('Wait on the child', 'in_progress'),
                 ('Update the docs', None)]
        text = bars.strip_text(steps, 48)
        self.assertEqual(len(text), 48)
        self.assertIn('1 done', text)
        self.assertIn('◐ Wait on the child', text)
        tight = bars.strip_text(steps, 36)
        self.assertEqual(len(tight), 36)
        self.assertIn('…', tight)
        self.assertTrue(tight.endswith('1/3'))


if __name__ == '__main__':
    unittest.main()
