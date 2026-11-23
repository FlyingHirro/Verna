"""Native grammar compatibility must not weaken local argument validation."""
import copy
import unittest

from tools.file_ops import SCHEMA as FILE_OPS
from tools.tool_catalog import SCHEMA as LOADER
from tools.execute_code import SCHEMA as CODE
from tools.llamacpp_backend.provider_client import LlamaCppClient
from tools.tool_protocol import validate_arguments


class NativeToolSchemaTests(unittest.TestCase):
    def test_native_request_exposes_properties_without_conflicting_alternatives(self):
        tools=[FILE_OPS,LOADER,CODE]
        original=copy.deepcopy(tools)
        runtime={'aliases':['fixture'],'server_alias':'fixture','context':8192,
                 'draft_tokens':0,'thinking_default':True,'family':'qwen35'}
        with LlamaCppClient('http://127.0.0.1',runtime) as client:
            body=client.build_request('fixture',[],tools=tools)
        parameters=body['tools'][0]['function']['parameters']
        self.assertNotIn('anyOf',parameters)
        self.assertEqual(parameters['properties'],FILE_OPS['function']['parameters']['properties'])
        self.assertEqual(parameters['required'],['action','path'])
        self.assertNotIn('oneOf',body['tools'][1]['function']['parameters'])
        self.assertEqual(body['tools'][2],CODE)
        self.assertEqual(tools,original)
        # The execution contract still rejects empty calls and missing regex/text.
        for args in ({},{'action':'grep','path':'.'},{'action':'write','path':'a'}):
            with self.subTest(args=args),self.assertRaises(ValueError):
                validate_arguments(args,FILE_OPS['function']['parameters'])
        validate_arguments({'action':'read','path':'a'},FILE_OPS['function']['parameters'])
        with self.assertRaises(ValueError):
            validate_arguments({'names':['file_ops'],'query':'files'},LOADER['function']['parameters'])


if __name__=='__main__':unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
