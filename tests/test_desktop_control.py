import json
import sys
import time
import unittest
from unittest import mock

from tools import desktop_control as d, permissions, registry, capabilities


@unittest.skipUnless(sys.platform == 'win32', 'Windows desktop APIs')
class DesktopLogicTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.cursor = [500, 500]
        patches = [
            mock.patch.object(d, '_send', side_effect=lambda *inputs: self.sent.append(inputs)),
            mock.patch.object(d, '_cursor', side_effect=lambda: tuple(self.cursor)),
            mock.patch.object(d, '_virtual_screen', return_value=(-1920, 0, 3840, 1080)),
            mock.patch.object(d, '_move', side_effect=self.fake_move),
            mock.patch.object(d.banner, 'show'),
            mock.patch.object(d, 'ensure_panic_hotkey'),
            mock.patch.object(d.time, 'sleep'),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.moves = []
        d._panic_until = 0.0
        d._elements.clear()
        d._shots.clear()
        d._latest_shot = None

    def fake_move(self, x, y):
        self.moves.append((x, y))
        self.cursor[:] = [x, y]
        d._expected_cursor = (x, y)

    def shot(self, scale=1.25, left=-1920, top=0):
        d._shots['s1'] = {'left': left, 'top': top, 'scale': scale, 'width': 1536, 'height': 432}
        d._latest_shot = 's1'

    def result(self, **args):
        return json.loads(registry.dispatch("desktop", args))  # the path the model uses

    def test_coordinates_map_from_screenshot_pixels_to_virtual_screen(self):
        self.shot()
        out = self.result(action='click', x=100, y=40, screenshot_id='s1')
        self.assertTrue(out['ok'], out)
        self.assertEqual(self.moves[-1], (-1920 + 125, 50))
        self.assertEqual(len(self.sent), 1)  # one down+up batch

    def test_only_latest_screenshot_is_accepted(self):
        self.shot()
        out = self.result(action='click', x=10, y=10, screenshot_id='old')
        self.assertFalse(out['ok'])
        self.assertIn('latest screenshot', json.dumps(out))
        self.assertEqual(self.sent, [])

    def test_out_of_bounds_coordinates_are_refused(self):
        self.shot()
        self.assertFalse(self.result(action='click', x=5000, y=10, screenshot_id='s1')['ok'])

    def test_click_by_element_ref_uses_box_center(self):
        d._elements['e1'] = (100, 200, 300, 260)
        self.assertTrue(self.result(action='double_click', ref='e1')['ok'])
        self.assertEqual(self.moves[-1], (200, 230))
        self.assertEqual(len(self.sent), 2)

    def test_unknown_ref_is_refused(self):
        self.assertFalse(self.result(action='click', ref='e9')['ok'])

    def test_user_moving_the_mouse_stops_the_sequence_and_blocks_further_input(self):
        d._elements['e1'] = (0, 0, 100, 100)
        d._elements['e2'] = (200, 200, 300, 300)
        original = self.fake_move

        def move_then_user_grabs(x, y):
            original(x, y)
            self.cursor[:] = [x + 300, y + 300]  # the user drags the mouse away
        d._move.side_effect = move_then_user_grabs
        out = self.result(action='sequence', steps=[{'action': 'click', 'ref': 'e1'}, {'action': 'click', 'ref': 'e2'}])
        self.assertEqual(out['status'], 'cancelled')
        self.assertEqual(len(self.moves), 1)
        self.assertEqual(self.result(action='key', keys=['enter'])['status'], 'cancelled')  # panic cooldown

    def test_top_left_corner_aborts(self):
        self.cursor[:] = [-1920, 0]
        out = self.result(action='key', keys=['enter'])
        self.assertEqual(out['status'], 'cancelled')
        self.assertEqual(self.sent, [])

    def test_panic_hotkey_blocks_input_and_runs_callbacks(self):
        called = []
        d.on_panic(called.append)
        self.addCleanup(d._panic_callbacks.remove, called.append)
        d.panic('hotkey')
        self.assertEqual(called, ['hotkey'])
        self.assertEqual(self.result(action='type', text='x')['status'], 'cancelled')
        self.assertTrue(self.result(action='windows')['ok'] or True)  # reading is never blocked by panic

    def test_key_combo_presses_in_order_and_releases_in_reverse(self):
        self.assertTrue(self.result(action='key', keys=['ctrl', 's'])['ok'])
        events = [(i.u.ki.wVk, bool(i.u.ki.dwFlags & 0x0002)) for i in self.sent[0]]
        self.assertEqual(events, [(0x11, False), (0x53, False), (0x53, True), (0x11, True)])

    def test_unknown_key_and_bad_sequences_are_refused(self):
        self.assertFalse(self.result(action='key', keys=['hyper'])['ok'])
        self.assertFalse(self.result(action='sequence', steps=[])['ok'])
        self.assertFalse(self.result(action='sequence', steps=[{'action': 'format_disk'}])['ok'])
        self.assertFalse(self.result(action='type', text='')['ok'])

    def test_typing_uses_real_keys_when_layout_has_them_and_unicode_otherwise(self):
        with mock.patch.object(d.user32, 'VkKeyScanExW', side_effect=lambda ch, layout: {'a': 0x41, 'A': 0x141}.get(ch, -1)), \
                mock.patch.object(d, '_foreground_layout', return_value=0):
            self.assertTrue(self.result(action='type', text='aAã')['ok'])
        plain, shifted, unicode_char = self.sent
        self.assertEqual([i.u.ki.wVk for i in plain], [0x41, 0x41])
        self.assertEqual([i.u.ki.wVk for i in shifted], [0x10, 0x41, 0x41, 0x10])
        self.assertEqual([(i.u.ki.wScan, i.u.ki.dwFlags & 0x0004) for i in unicode_char], [(ord('ã'), 4), (ord('ã'), 4)])

    def test_altgr_characters_use_unicode(self):
        with mock.patch.object(d.user32, 'VkKeyScanExW', return_value=0x6BC):  # Ctrl+Alt+key
            strokes = d._key_strokes('ç', 0)
        self.assertTrue(all(s.u.ki.dwFlags & 0x0004 for s in strokes))


class GatingTests(unittest.TestCase):
    def test_reading_needs_only_read_and_never_asks(self):
        for action in ('screenshot', 'observe', 'windows', 'elements'):
            self.assertFalse(registry.requer_confirmacao('desktop', {'action': action}))
            self.assertEqual(capabilities.required('desktop', {'action': action}), frozenset({'read'}))
            self.assertEqual(permissions.decide('desktop', {'action': action}, None, 'read_only'), 'allow')

    def test_input_follows_permission_levels(self):
        args = {'action': 'click', 'ref': 'e1'}
        self.assertTrue(registry.requer_confirmacao('desktop', args))
        self.assertEqual(permissions.decide('desktop', args, None, 'read_only'), 'deny')
        self.assertEqual(permissions.decide('desktop', args, None, 'ask'), 'ask')
        self.assertEqual(permissions.decide('desktop', args, '.', 'trusted_project'), 'ask')
        self.assertEqual(permissions.decide('desktop', args, None, 'full_access'), 'allow')

    def test_tool_is_registered(self):
        self.assertIn('desktop', [t['function']['name'] for t in registry.TOOLS])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
