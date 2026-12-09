"""Desktop rendering of visual browser observations, without a live account."""
import base64
import io
import json
import threading
import unittest
from unittest.mock import Mock

from tests import test_frontend_quality as frontend


class BrowserVisionFrontendTests(unittest.TestCase):
    setUpClass = classmethod(frontend.FrontendTests.setUpClass.__func__)
    tearDownClass = classmethod(frontend.FrontendTests.tearDownClass.__func__)
    setUp = frontend.FrontendTests.setUp

    def image(self):
        from PIL import Image
        data = io.BytesIO()
        Image.new('RGB',(80,40),'navy').save(data,format='JPEG')
        return 'data:image/jpeg;base64,'+base64.b64encode(data.getvalue()).decode('ascii')

    def test_execution_card_renders_browser_image_and_description_as_text(self):
        payload = {'nome':'browser','call_id':'visual1','status':'returned','resultado':'Snapshot available',
                   'browser_visual':{'image':self.image(),'description':'Dia 22 · Mês Novembro · Ano 2000 <script>bad()</script>',
                                     'analysis_status':'ok'}}
        self.page.evaluate('p=>{vernaUI.onToolStart({nome:"browser",args:"observe",call_id:p.call_id});vernaUI.onToolResult(p)}',payload)
        card = self.page.locator('.execution-event[data-call=visual1]')
        self.page.locator('#openExecution').click()
        card.locator('summary').click()
        image = card.locator('.browser-visual img')
        self.assertTrue(image.is_visible())
        self.page.wait_for_function('''() => {
            const image=document.querySelector('[data-call=visual1] .browser-visual img');
            return image?.complete && image.naturalWidth===80;
        }''')
        self.assertTrue(image.evaluate('(e)=>e.complete && e.naturalWidth===80'))
        self.assertIn('Analisada pela visão',card.locator('.browser-visual').inner_text())
        self.assertIn('<script>bad()</script>',card.locator('figcaption').inner_text())
        self.assertEqual(card.locator('script').count(),0)
        self.assertEqual(self.errors,[])

    def test_external_image_url_is_not_rendered_and_failure_caption_is_honest(self):
        for call, image, status, description in [
                ('unsafe', 'https://invalid.example/image.jpg', 'ok', ''),
                ('unavailable', self.image(), 'error', 'Sem projetor de visão'),
                ('partial', self.image(), 'partial', 'O campo Mês está vazio.')]:
            payload = {'nome':'browser','call_id':call,'status':'returned','resultado':'State',
                       'browser_visual':{'image':image,'description':description,'analysis_status':status}}
            self.page.evaluate('p=>{vernaUI.onToolStart({nome:"browser",args:"observe",call_id:p.call_id});vernaUI.onToolResult(p)}',payload)
        self.assertEqual(self.page.locator('[data-call=unsafe] .browser-visual').count(),0)
        self.assertIn('análise indisponível',self.page.locator('[data-call=unavailable] .browser-visual').text_content())
        self.assertIn('Análise visual parcial', self.page.locator('[data-call=partial] .browser-visual').text_content())
        self.assertIn('O campo Mês está vazio.', self.page.locator('[data-call=partial] figcaption').text_content())
        self.assertEqual(self.errors,[])


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

@unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
class BrowserVisionBridgeTests(unittest.TestCase):
    def test_bridge_adds_thumbnail_separately_from_model_result(self):
        from App.verna_ui_bridge import Api
        from tools import tool_result
        from unittest.mock import patch
        api = Api.__new__(Api)
        api._window = Mock()
        api._state_lock = threading.RLock()
        api._tool_ui_calls = {}
        api.conversation_id_ativa = 1
        visual = {'image':'data:image/jpeg;base64,ZmFrZQ==','analysis_status':'ok','description':'Visible fixture'}
        with patch('tools.browser_vision.ui_preview',return_value=visual):
            api._on_tool_start('browser',{'action':'observe'})
            api._on_tool_result('browser',tool_result.dumps({'visual':{'path':'fixture.png'}}))
        call = api._window.evaluate_js.call_args.args[0]
        payload = json.loads(call.removeprefix('window.vernaUI.onToolResult(').removesuffix(')'))
        self.assertEqual(payload['browser_visual'],visual)
        self.assertNotIn('base64',payload['resultado'])
        self.assertIsNotNone(payload['call_id'])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
