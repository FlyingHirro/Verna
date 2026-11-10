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
        with patch('tools.model_config.BACKEND', 'llamacpp'):
            schemas = self.core._model_tools(TOOLS)
        self.assertEqual([s['function']['name'] for s in schemas], ['load_tools'])
        description = schemas[0]['function']['description']
        for schema in TOOLS:
            name = schema['function']['name']
            self.assertTrue(name == 'load_tools' or name in description)
        self.assertLess(len(json.dumps(schemas)), len(json.dumps(TOOLS)) / 4)
        self.assertEqual(TOOLS, original)

    def test_loading_does_not_execute_tool_and_keeps_exact_schema(self):
        other = VernaCore(None, persistir=False)
        with patch('App.verna_core.dispatch') as dispatch:
            result = json.loads(self.core._executar_operacao('load_tools', {'names': ['file_ops']}, Mock()))
        dispatch.assert_not_called()
        self.assertEqual(result['loaded'], ['file_ops'])
        schemas = self.core._model_tools(TOOLS)
        expected = next(s for s in TOOLS if s['function']['name'] == 'file_ops')
        self.assertIn(expected, schemas)
        self.assertNotIn(expected, other._model_tools(TOOLS))
        with patch('App.verna_core.dispatch') as dispatch:
            result = self.core._executar_operacao('file_ops', {'action': 'write', 'path': 'blocked.txt', 'text': 'test'}, Mock())
        self.assertEqual(tool_result.normalize(result)['status'], 'declined')
        dispatch.assert_not_called()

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
                name, args = 'load_tools', {'names': ['calculate']}
            elif len(seen) == 2:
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
        self.assertEqual([s['function']['name'] for s in seen[0]], ['load_tools'])
        self.assertIn(next(s for s in TOOLS if s['function']['name'] == 'calculate'), seen[1])

    def test_restricted_agents_cannot_discover_or_load_disallowed_tools(self):
        self.core._restrito = True
        self.core._nomes_de_tools = {'file_ops'}
        self.assertEqual([s['function']['name'] for s in self.core._model_tools(TOOLS)], ['file_ops'])
        result = self.core._executar_operacao('load_tools', {'names': ['write_file']}, Mock())
        self.assertIn('not available', result)
        self.assertEqual(self.core._loaded_tools, set())

    def test_small_toolkits_and_ollama_keep_full_schemas(self):
        self.assertEqual(tool_catalog.schemas_for_request(TOOLS[:3], set()), TOOLS[:3])
        with patch('tools.model_config.BACKEND', 'ollama'):
            self.assertEqual(self.core._model_tools(TOOLS), TOOLS)
        self.assertEqual(capabilities.required('load_tools', {}), frozenset({'read'}))


if __name__ == '__main__':
    unittest.main()
