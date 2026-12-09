"""Question delivery and response contracts, without inference or user data."""
import importlib.util
import json
import threading
import unittest
from unittest.mock import Mock, patch

from App.verna_core import VernaCore

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None
if _HAS_WEBVIEW:
    from App.verna_ui_bridge import Api
else:
    Api = None
from tools import tool_result
from tools.registry import TOOLS


class InteractiveMenuTests(unittest.TestCase):
    def test_ui_core_exposes_menu_immediately_but_headless_core_does_not(self):
        for callback in (None, Mock()):
            with self.subTest(ui=callback is not None):
                core = VernaCore(None, persistir=False, interact=callback)
                names = {s['function']['name'] for s in core._model_tools(TOOLS)}
                self.assertEqual('interactive_menu' in names, callback is not None)
                options = json.loads(core._executar_operacao('load_tools', {}, Mock()))
                item = next((o for o in options['available_tools'] if o['name'] == 'interactive_menu'), None)
                self.assertEqual(item is not None, callback is not None)
                if item:
                    self.assertTrue(item['loaded'])
                else:
                    with self.assertRaisesRegex(ValueError, 'Unavailable'):
                        core._executar_operacao('load_tools', {'names': ['interactive_menu']}, Mock())

    def test_open_question_reaches_callback_with_defaults_and_actual_answer(self):
        callback = Mock(return_value={'cancelled': False, 'answer': 'Amanhã às 9h', 'timed_out': False})
        core = VernaCore(None, persistir=False, interact=callback)
        result = core._executar_operacao('interactive_menu', {'question': '  Qual horário?  '}, Mock())
        callback.assert_called_once_with({'question': 'Qual horário?', 'options': [], 'allow_custom': True})
        self.assertEqual(json.loads(result)['answer'], 'Amanhã às 9h')
        self.assertIn('interactive_menu', core.historico[0]['content'])
        # The how-to lives in the tool's own description, not in the always-on guide.
        from tools.registry import TOOLS
        menu = next(t for t in TOOLS if t['function']['name'] == 'interactive_menu')['function']['description']
        self.assertIn('open-ended', menu)

    def test_model_tool_call_and_user_answer_complete_the_regular_chat_loop(self):
        callback = Mock(return_value={'cancelled': False, 'answer': 'Loja virtual', 'timed_out': False})
        core = VernaCore(None, persistir=False, interact=callback)
        calls = []

        def respond(payload, timeout):
            calls.append(payload)
            if len(calls) == 1:
                self.assertIn('interactive_menu', {s['function']['name'] for s in payload['tools']})
                return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [
                    {'function': {'name': 'interactive_menu', 'arguments': {
                        'question': 'Qual tipo de site?', 'options': ['Site pessoal', 'Loja virtual']}}}]}}
            result = next(m['content'] for m in reversed(payload['messages']) if m.get('role') == 'tool')
            self.assertEqual(tool_result.payload(result)['answer'], 'Loja virtual')
            return {'message': {'role': 'assistant', 'content': 'Vamos criar sua loja virtual.'}}

        with patch.object(core, '_preparar_toolkit'), \
             patch.object(core, '_consultar_com_recuperacao', side_effect=respond), \
             patch.object(core, '_run_recorded_tool', side_effect=lambda name, args, run: run()):
            result = core.enviar_mensagem('Me ajude a escolher um site antes de começar.')
        self.assertEqual(result, 'Vamos criar sua loja virtual.')
        callback.assert_called_once()

    def test_invalid_or_unanswerable_questions_never_reach_ui(self):
        callback = Mock()
        core = VernaCore(None, persistir=False, interact=callback)
        for args in ({'question': ' '}, {'question': 'Q', 'options': [], 'allow_custom': False},
                     {'question': 'Q', 'options': [' A ', 'A']}, {'question': 'Q', 'options': [' ']},
                     {'question': 'Q', 'allow_custom': 'true'}, {'question': 'Q', 'options': ['a'] * 13}):
            with self.subTest(args=args):
                try:
                    result = core._executar_operacao('interactive_menu', args, Mock())
                except ValueError:
                    pass
                else:
                    self.assertFalse(tool_result.normalize(result)['ok'])
        callback.assert_not_called()

    def make_api(self):
        api = Api.__new__(Api)
        api._window = Mock()
        api._confirm_lock = threading.Lock()
        api._dialog_lock = threading.Lock()
        api._menu_pending = None
        api._workspace_task = None
        api._mobile_event = Mock()
        return api

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_bridge_roundtrip_keeps_first_answer_and_rejects_stale_or_empty(self):
        api = self.make_api()

        def deliver(script):
            if script.startswith('window.vernaUI.onMenuNeeded('):
                payload = json.loads(script.split('(', 1)[1][:-1])
                self.assertEqual(payload['options'], [])
                self.assertTrue(payload['allow_custom'])
                self.assertFalse(api.responder_menu('wrong', 'Ignored'))
                self.assertFalse(api.responder_menu(payload['id'], '  '))
                self.assertTrue(api.responder_menu(payload['id'], 'Resposta real'))
                self.assertFalse(api.responder_menu(payload['id'], 'Resposta duplicada'))

        api._window.evaluate_js.side_effect = deliver
        result = api._interact({'question': 'Qual nome?'})
        self.assertEqual(result, {'cancelled': False, 'answer': 'Resposta real', 'timed_out': False})
        self.assertIsNone(api._menu_pending)
        self.assertIn('onMenuExpired', api._window.evaluate_js.call_args.args[0])

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_fixed_options_reject_custom_answers_and_cancellation_is_not_selection(self):
        api = self.make_api()

        def deliver(script):
            if script.startswith('window.vernaUI.onMenuNeeded('):
                payload = json.loads(script.split('(', 1)[1][:-1])
                self.assertFalse(api.responder_menu(payload['id'], 'Outra'))
                self.assertTrue(api.responder_menu(payload['id'], None))

        api._window.evaluate_js.side_effect = deliver
        result = api._interact({'question': 'Qual?', 'options': ['A', 'B'], 'allow_custom': False})
        self.assertEqual(result, {'cancelled': True, 'answer': None, 'timed_out': False})
        with patch('App.verna_ui_bridge.execution.wait', return_value=False):
            api._window.evaluate_js.side_effect = None
            result = api._interact({'question': 'Qual?'})
        self.assertEqual(result, {'cancelled': True, 'answer': None, 'timed_out': True})

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_delivery_errors_and_cancelled_owning_tasks_do_not_leave_pending_menu(self):
        api = self.make_api()
        api._window.evaluate_js.side_effect = RuntimeError('UI closed')
        with self.assertRaisesRegex(RuntimeError, 'UI closed'):
            api._interact({'question': 'Qual?'})
        self.assertIsNone(api._menu_pending)
        api._window.evaluate_js.reset_mock()
        self.assertTrue(api._interact({'question': 'Qual?'}, task_id='stale')['cancelled'])
        api._window.evaluate_js.assert_not_called()
        api._window = None
        self.assertTrue(api._interact({'question': 'Qual?'})['cancelled'])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
