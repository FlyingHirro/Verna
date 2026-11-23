"""Keep the chat path light: no entrance motion on history, no idle loops, no blur over the chat."""
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
import unittest
from playwright.sync_api import sync_playwright

from tests.test_frontend_quality import BRIDGE, QuietHandler

ROOT = Path(__file__).resolve().parents[1]

MESSAGE_ANIMATIONS = "document.getAnimations().filter(a=>a.effect?.target?.closest?.('.msg')).length"
RUNNING_LOOPS = """document.getAnimations().filter(a=>a.playState==='running'
    && a.effect?.getComputedTiming?.().iterations===Infinity).length"""


class FrontendPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=str(ROOT / 'App/ui')))
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True)
        except Exception:
            cls.server.shutdown()
            cls.server.server_close()
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join(timeout=2)

    def setUp(self):
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 1000})
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.emulate_media(reduced_motion='no-preference')
        self.page.add_init_script(BRIDGE)
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/index.html')
        self.page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        self.page.wait_for_function('conversaAtivaId === 1 && historyOffset === 130')

    def test_history_renders_without_entrance_animation_and_arrivals_still_animate(self):
        self.assertEqual(self.page.evaluate(MESSAGE_ANIMATIONS), 0)
        self.page.evaluate('''() => { renderedConversation = null; readingPositions.delete(1);
            carregarMensagens(__messages.slice(130), null, {offset:130,total:250}); }''')
        self.assertEqual(self.page.evaluate(MESSAGE_ANIMATIONS), 0)
        self.page.evaluate('loadEarlierMessages(10)')
        self.page.wait_for_function('historyOffset === 10')
        self.assertEqual(self.page.evaluate(MESSAGE_ANIMATIONS), 0)

        self.page.evaluate("addMessage('assistant', 'New arrival')")
        names = self.page.evaluate('''document.getAnimations()
            .filter(a=>a.effect?.target?.classList?.contains('msg-arriving')).map(a=>a.animationName)''')
        self.assertEqual(names, ['verna-arrive'])
        uses_blur = self.page.evaluate('''[...document.styleSheets].some(sheet => { try {
            return [...sheet.cssRules].some(r => r.name === 'verna-arrive' && r.cssText.includes('blur'));
        } catch { return false; } })''')
        self.assertFalse(uses_blur)
        self.assertEqual(self.errors, [])

    def test_idle_window_runs_no_animation_loops(self):
        self.page.wait_for_timeout(1500)
        self.assertEqual(self.page.evaluate(RUNNING_LOOPS), 0)
        self.page.evaluate("setStatus('thinking', 'Pensando')")
        self.assertGreater(self.page.evaluate(RUNNING_LOOPS), 0)
        self.page.evaluate("setStatus('', 'Ociosa')")
        self.assertEqual(self.page.evaluate(RUNNING_LOOPS), 0)
        self.assertEqual(self.errors, [])

    def test_chat_surfaces_do_not_blur_the_backdrop(self):
        self.page.locator('#input').fill('x')
        filters = self.page.evaluate('''[...document.querySelectorAll('.composer, .attach-chip, .tool-popup')]
            .map(e => getComputedStyle(e).backdropFilter)''')
        self.assertTrue(filters)
        self.assertTrue(all(value == 'none' for value in filters), filters)
        self.assertEqual(self.errors, [])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
