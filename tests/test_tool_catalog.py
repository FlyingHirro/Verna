"""Regression coverage for the initial-context cost and progressive tool loading."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

from App.verna_core import VernaCore, SCHEMA_CONCLUIR_AUTONOMO
from tools.registry import TOOLS
from tools import tool_catalog, tool_result, capabilities


class ToolCatalogTests(unittest.TestCase):
    def setUp(self):
        self.core = VernaCore(None, persistir=False)

    def test_initial_schemas_are_small_and_every_tool_is_discoverable(self):
        original = copy.deepcopy(TOOLS)
        schemas = self.core._model_tools(TOOLS)
        self.assertEqual([s['function']['name'] for s in schemas], ['load_tools', 'execute_code', 'file_ops', 'skills'])
        description = json.dumps(tool_catalog.options(TOOLS))
        supplied = {s['function']['name'] for s in schemas}
        for schema in TOOLS:
            name = schema['function']['name']
            self.assertTrue(name in supplied or name in description)
        self.assertLess(len(json.dumps(schemas)), len(json.dumps(TOOLS)) / 4)
        self.assertEqual(TOOLS, original)

    def test_loader_requires_a_specific_selection_and_advertises_valid_names(self):
        from tools.tool_protocol import validate_arguments
        schemas = self.core._model_tools(TOOLS)
        loader = schemas[0]['function']
        params = loader['parameters']
        self.assertIn('no arguments: {}', loader['description'])
        self.assertNotIn('enum', params['properties']['names']['items'])
        for args in ({'names':'file_ops'}, {'names':[]}, {'tools':['file_ops']},
                     {'names':['file_ops'],'query':'files'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_arguments(args, params)
        for args in ({}, {'names':['file_ops']}, {'query':'search the web','limit':2}):
            validate_arguments(args, params)

    def test_empty_call_lists_options_without_loading_or_executing(self):
        with patch('App.verna_core.dispatch') as dispatch:
            for _ in range(3):
                result = tool_result.payload(self.core._executar_uma_chamada('load_tools', {}))
                choices = {o['name']: o for o in result['available_tools']}
                self.assertEqual(set(choices), {s['function']['name'] for s in TOOLS} - {'load_tools', 'interactive_menu'})
                self.assertTrue(choices['execute_code']['loaded'])
                self.assertTrue(choices['file_ops']['loaded'])
                self.assertFalse(choices['calculate']['loaded'])
                self.assertEqual(self.core._loaded_tools, set())
        dispatch.assert_not_called()
        core = VernaCore(None,persistir=False,tool_allowlist={'load_tools','calculate'})
        result = tool_result.payload(core._executar_uma_chamada('load_tools', {}))
        self.assertEqual([o['name'] for o in result['available_tools']], ['calculate'])
        result = json.loads(tool_catalog.run({}))
        self.assertEqual({o['name'] for o in result['available_tools']}, set(choices) | {'interactive_menu'})

    def test_default_code_schema_is_available_immediately_without_dispatch(self):
        code = next(s for s in TOOLS if s['function']['name'] == 'execute_code')
        with patch('App.verna_core.dispatch') as dispatch:
            self.assertIn(code, self.core._model_tools(TOOLS))
            self.assertIn(code, VernaCore(None,persistir=False)._model_tools(TOOLS))
        dispatch.assert_not_called()
        # Defaults must not expand an integration's allowed tools.
        allowed = {s['function']['name'] for s in TOOLS} - {'execute_code'}
        restricted = VernaCore(None,persistir=False,tool_allowlist=allowed)
        scoped = restricted._model_tools(TOOLS)
        self.assertNotIn(code, scoped)
        self.assertNotIn('execute_code', {o['name'] for o in tool_catalog.options([s for s in TOOLS if s['function']['name'] in allowed])['available_tools']})

    def test_loading_does_not_execute_tool_and_keeps_exact_schema(self):
        other = VernaCore(None, persistir=False)
        with patch('App.verna_core.dispatch') as dispatch:
            result = json.loads(self.core._executar_operacao('load_tools', {'names': ['file_ops']}, Mock()))
        dispatch.assert_not_called()
        self.assertEqual(result['loaded'], ['file_ops'])
        schemas = self.core._model_tools(TOOLS)
        expected = next(s for s in TOOLS if s['function']['name'] == 'file_ops')
        self.assertIn(expected, schemas)
        self.assertIn(expected, other._model_tools(TOOLS))  # file_ops is also preloaded.
        with patch('App.verna_core.dispatch') as dispatch:
            # Loading a schema does not approve actions that require confirmation.
            result = self.core._executar_operacao('file_ops', {'action': 'delete', 'path': 'blocked.txt'}, Mock())
        self.assertEqual(tool_result.normalize(result)['status'], 'declined')
        dispatch.assert_not_called()

    def test_loading_is_not_blocked_by_previous_failed_attempts(self):
        args = {'names': ['file_ops']}
        fingerprint = self.core._call_fingerprint('load_tools', args)
        self.core._failed_attempts[fingerprint] = {'count': 20, 'status': 'error'}
        with patch('App.verna_core.dispatch') as dispatch:
            for _ in range(3):
                result = tool_result.normalize(self.core._executar_uma_chamada('load_tools', args))
                self.assertTrue(result['ok'], result)
                self.assertEqual(result['data']['loaded'], ['file_ops'])
        dispatch.assert_not_called()

    def test_invalid_loading_arguments_stay_correctable_after_repeated_failures(self):
        args = {'names': 'file_ops'}
        fingerprint = self.core._call_fingerprint('load_tools', args)
        self.core._failed_attempts[fingerprint] = {'count': 20, 'status': 'error'}
        result = tool_result.normalize(self.core._executar_uma_chamada('load_tools', args))
        self.assertEqual(result['status'], 'error')
        self.assertNotIn('Repeated failed', str(result))
        result = tool_result.normalize(self.core._executar_uma_chamada('load_tools', {'names':['file_ops']}))
        self.assertTrue(result['ok'], result)

    def test_unknown_names_do_not_partially_activate_tools(self):
        with self.assertRaises(ValueError):
            self.core._executar_operacao('load_tools', {'names': ['file_ops', 'invented']}, Mock())
        self.assertEqual(self.core._loaded_tools, set())
        for value in ([], None, 'file_ops', [1]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tool_catalog.select(TOOLS, value)

    def test_autonomous_finalizer_remains_directly_available(self):
        schemas = self.core._model_tools(TOOLS + [SCHEMA_CONCLUIR_AUTONOMO])
        self.assertIn(SCHEMA_CONCLUIR_AUTONOMO, schemas)

    def test_normal_turn_loads_then_executes_using_the_full_schema(self):
        seen = []
        def response(payload, timeout):
            seen.append(copy.deepcopy(payload['tools']))
            if len(seen) == 1:
                name, args = 'load_tools', {}
            elif len(seen) == 2:
                options = tool_result.payload(next(m['content'] for m in reversed(payload['messages']) if m.get('role') == 'tool'))
                self.assertIn('calculate', {o['name'] for o in options['available_tools']})
                name, args = 'load_tools', {'names': ['calculate']}
            elif len(seen) == 3:
                name, args = 'calculate', {'expression': '193 * 27 - 41'}
            else:
                return {'message': {'role': 'assistant', 'content': '5170'}}
            return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [
                {'function': {'name': name, 'arguments': args}}]}}
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=response), \
             patch.object(self.core, '_run_recorded_tool', side_effect=lambda n, a, fn: fn()), \
             patch('App.verna_core.dispatch', return_value='5170') as dispatch:
            answer = self.core.enviar_mensagem('Use calculate to compute 193 * 27 - 41.')
        self.assertEqual(answer, '5170')
        dispatch.assert_called_once_with('calculate', {'expression': '193 * 27 - 41'})
        self.assertEqual([s['function']['name'] for s in seen[0]], ['load_tools', 'execute_code', 'file_ops', 'skills'])
        self.assertIn(next(s for s in TOOLS if s['function']['name'] == 'calculate'), seen[2])

    def test_restricted_agents_cannot_discover_or_load_disallowed_tools(self):
        self.core._restrito = True
        self.core._nomes_de_tools = {'file_ops'}
        self.assertEqual([s['function']['name'] for s in self.core._model_tools(TOOLS)], ['file_ops'])
        result = self.core._executar_operacao('load_tools', {'names': ['write_file']}, Mock())
        self.assertIn('not available', result)
        self.assertEqual(self.core._loaded_tools, set())

    def test_working_folder_preloads_command_and_test_tools(self):
        names = lambda core: [s['function']['name'] for s in core._model_tools(TOOLS)]
        self.assertNotIn('run_command', names(self.core))
        for attribute in ('_project_folder', '_session_folder'):
            with self.subTest(attribute=attribute):
                core = VernaCore(None, persistir=False)
                setattr(core, attribute, 'C:/work/project')
                self.assertTrue({'run_command', 'run_tests', 'update_plan'} <= set(names(core)))
                listed = {o['name']: o['loaded'] for o in json.loads(
                    core._executar_operacao('load_tools', {}, Mock()))['available_tools']}
                self.assertTrue(listed['run_command'])
        restricted = VernaCore(None, persistir=False, tool_allowlist={'load_tools', 'file_ops', 'calculate'})
        restricted._project_folder = 'C:/work/project'
        self.assertNotIn('run_command', names(restricted))

    def test_direct_call_to_an_unloaded_tool_runs_and_loads_its_schema(self):
        self.assertNotIn('calculate', [s['function']['name'] for s in self.core._model_tools(TOOLS)])
        self.core._executar_chamadas([('calculate', {'expression': '2 + 3'})])
        outcome = tool_result.normalize(self.core.historico[-1]['content'])
        self.assertTrue(outcome['ok'], outcome)
        self.assertIn('5', json.dumps(outcome['data']))
        self.assertIn('calculate', [s['function']['name'] for s in self.core._model_tools(TOOLS)])

    def test_small_toolkits_keep_full_schemas(self):
        self.assertEqual(tool_catalog.schemas_for_request(TOOLS[:3], set()), TOOLS[:3])
        self.assertEqual(capabilities.required('load_tools', {}), frozenset({'read'}))

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
