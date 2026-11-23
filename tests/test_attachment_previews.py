"""Bounded, content-aware previews for sent and saved attachments."""
from pathlib import Path
import base64
import io
import tempfile
import unittest
from unittest.mock import Mock
from PIL import Image
from App.contextual_files import describe


class AttachmentPreviews(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.api=Mock()
        self.api._register_artifact.side_effect=lambda path,cid,task: {'id':'fixture','name':path.name}

    def test_image_preview_is_readable_bounded_and_preserves_transparency(self):
        path=self.root/'Idle.png'
        Image.new('RGBA',(1200,800),(255,0,0,100)).save(path)
        meta=describe(self.api,path,1)
        self.assertEqual(meta['kind'],'image')
        with Image.open(io.BytesIO(base64.b64decode(meta['thumbnail'].split(',')[1]))) as preview:
            self.assertEqual(preview.size,(640,427))
            self.assertEqual(preview.mode,'RGBA')
            self.assertEqual(preview.getpixel((0,0))[3],100)

    def test_text_preview_is_bounded_and_keeps_literal_content(self):
        path=self.root/'message.txt'
        content='<script>alert(1)</script>\n'+'texto '*2000
        path.write_text(content,encoding='utf-8')
        meta=describe(self.api,path,1)
        self.assertEqual(meta['kind'],'text')
        self.assertTrue(meta['text_preview'].startswith('<script>'))
        self.assertLess(len(meta['text_preview']),4100)
        self.assertTrue(meta['text_preview'].endswith('…'))

    def test_binary_files_do_not_get_text_previews(self):
        path=self.root/'binary.dat';path.write_bytes(b'\x00\x01data')
        meta=describe(self.api,path,1)
        self.assertEqual(meta['kind'],'file')
        self.assertIsNone(meta['text_preview'])
        self.assertFalse(meta['supported'])

    def test_broken_image_keeps_its_type_without_fabricating_preview(self):
        path=self.root/'bad.png';path.write_bytes(b'not an image')
        meta=describe(self.api,path,1)
        self.assertEqual(meta['kind'],'image')
        self.assertIsNone(meta['thumbnail'])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
