"""An approved skill suggestion naming an existing skill rewrites it, with a rollback copy."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from App import learning
from tools import skills, workspace_store

OLD = '---\ndescription: Use when tests break\nwhen: broken tests\n---\n1. Run the suite\n'


class SkillRewrite(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for patcher in (patch.object(skills, 'SKILLS_DIR', Path(temp.name) / 'skills'),
                        patch.object(workspace_store, 'DB_PATH', Path(temp.name) / 'workspace.db')):
            patcher.start()
            self.addCleanup(patcher.stop)
        folder = skills.SKILLS_DIR / 'fix-tests'
        folder.mkdir(parents=True)
        (folder / 'SKILL.md').write_text(OLD, encoding='utf-8')

    def test_suggestion_naming_an_existing_skill_is_marked_an_update(self):
        item = learning._valid_skill({'name': 'fix-tests', 'description': 'Use when tests blow up',
                                      'when': ['broken tests'], 'body': '1. Run pytest'})
        self.assertIsNotNone(item)
        self.assertTrue(item['update'])
        fresh = learning._valid_skill({'name': 'ship-it', 'description': 'Use when shipping',
                                       'when': ['ship'], 'body': '1. Tag'})
        self.assertFalse(fresh['update'])

    def test_approval_rewrites_and_backs_up_the_old_text(self):
        state = learning._state()
        state['pending'].append({'id': 's1', 'kind': 'skill', 'name': 'fix-tests',
                                 'text': 'Use when tests blow up', 'when': ['broken tests'],
                                 'body': '1. Run pytest', 'update': True})
        learning._save(state)
        result = learning.approve('s1')
        self.assertEqual(result['applied'], 'skill_update')
        written = (skills.SKILLS_DIR / 'fix-tests' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('Run pytest', written)
        self.assertNotIn('Run the suite', written)
        backups = workspace_store.get('setting', 'skill_backups')
        self.assertEqual(backups['backups'][0]['name'], 'fix-tests')
        self.assertIn('Run the suite', backups['backups'][0]['text'])

    def test_plain_write_still_refuses_names_in_use(self):
        with self.assertRaises(ValueError):
            learning.write_skill('fix-tests', 'Use when tests break', ['broken tests'], '1. Run the suite')

    def test_new_skill_still_written_normally(self):
        path = learning.write_skill('ship-it', 'Use when shipping', ['ship'], '1. Tag')
        self.assertTrue(Path(path['path']).is_file())
        self.assertEqual(skills.read('ship-it')['name'], 'ship-it')
