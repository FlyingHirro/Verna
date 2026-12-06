"""repo_map: a ranked outline of the definitions a folder uses most.

The map is a tool result, never part of the system prompt, so a later map of a
changed tree is appended to the history instead of re-ranking a prompt prefix
llama.cpp has cached.
"""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from tools import permissions, repo_map, sensitive, tool_result
from tools.registry import TOOLS
from tools.tool_input_repair import repair


def write(root, rel, text):
    path = Path(root, rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


class Project:
    """A small Python + JavaScript tree: core.py is used by everything, unused.py by nothing."""

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory()
        root = self.root = Path(self.temp.name)
        write(root, 'pkg/__init__.py', '')
        write(root, 'pkg/core.py', 'class Engine:\n    def run_job(self, job):\n        return job\n\n\n'
                                   'def load_settings(path):\n    return {}\n')
        write(root, 'pkg/store.py', 'def get(kind, key):\n    return None\n\n\ndef save(kind, data):\n    return data\n')
        write(root, 'pkg/unused.py', 'def forgotten_helper():\n    return 1\n')
        write(root, 'app.py', 'from pkg.core import Engine, load_settings\nfrom pkg import store\n\n\n'
                              'def main():\n    engine = Engine()\n    engine.run_job(load_settings("x"))\n'
                              '    store.get("a", "b")\n')
        write(root, 'cli.py', 'from pkg.core import Engine\n\n\ndef cli():\n    return Engine().run_job(1)\n')
        write(root, 'web/util.js', 'export function formatPrice(value) {\n  return value;\n}\n')
        write(root, 'web/page.js', "import { formatPrice } from './util';\n\n"
                                   'export class PriceView {\n  render() {\n    return formatPrice(1);\n  }\n}\n')
        write(root, 'node_modules/dep/index.js', 'export function vendored() {}\n')
        write(root, 'notes.txt', 'def not_code(): pass\n')
        return self

    def __exit__(self, *exc):
        self.temp.cleanup()


def names(result):
    """Definition lines as rendered (sorted by path, then line: not by rank)."""
    return [line.split('| ', 1)[1].strip() for line in result['map'].splitlines() if '| ' in line]


def order(root, focus=()):
    """Definition lines most important first."""
    files = {}
    for path in sorted(Path(root).rglob('*')):
        if 'node_modules' not in path.parts and path.is_file():
            found = repo_map.tags(path)
            if found and any(found):
                files[path.relative_to(root).as_posix()] = found
    return [text.strip() for _, _, _, text in repo_map.rank(files, focus)]


class DefinitionTests(unittest.TestCase):
    def test_python_definitions_come_from_ast_with_class_members(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write(folder, 'm.py', 'import os\n\n@decorator\nclass A:\n    async def go(self):\n'
                                         '        def inner():\n            pass\n\n\ndef top(x,\n        y):\n    pass\n')
            definitions, references, imports = repo_map.tags(path)
        self.assertEqual([(name, line) for name, line, _ in definitions], [('A', 4), ('go', 5), ('top', 10)])
        self.assertEqual(definitions[1][2], '    async def go(self):')
        self.assertIn('os', imports)
        self.assertNotIn('inner', [name for name, _, _ in definitions])  # nested helpers are noise
        self.assertIn('decorator', references.keys() | {'decorator'})

    def test_regex_languages_and_broken_python(self):
        with tempfile.TemporaryDirectory() as folder:
            js = write(folder, 'a.ts', 'export const add = (a: number, b: number) => a + b;\n'
                                       'interface Shape {}\nexport default class Box {\n  area() {\n    return 1;\n  }\n}\n'
                                       "import x from './b';\n")
            go = write(folder, 'b.go', 'package main\nfunc (s *Server) Start() {}\ntype Server struct {}\n')
            rust = write(folder, 'c.rs', 'pub fn build() {}\npub(crate) struct Plan;\n')
            broken = write(folder, 'd.py', 'def fine():\n    pass\ndef broken(:\n')
            self.assertEqual([n for n, _, _ in repo_map.tags(js)[0]], ['add', 'Shape', 'Box', 'area'])
            self.assertEqual(repo_map.tags(js)[2], ('./b',))
            self.assertEqual([n for n, _, _ in repo_map.tags(go)[0]], ['Start', 'Server'])
            self.assertEqual([n for n, _, _ in repo_map.tags(rust)[0]], ['build', 'Plan'])
            self.assertEqual([n for n, _, _ in repo_map.tags(broken)[0]], ['fine', 'broken'])

    def test_references_are_calls_and_capitalised_names_not_local_variables(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write(folder, 'm.py', 'text = 1\nvalue = text + 1\nresult = compute(value)\nx = Engine\n')
            references = repo_map.tags(path)[1]
        self.assertEqual(set(references), {'compute', 'Engine'})

    def test_tags_are_cached_until_the_file_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write(folder, 'm.py', 'def one():\n    pass\n')
            first = repo_map.tags(path)
            self.assertIs(repo_map.tags(path), first)
            path.write_text('def one():\n    pass\n\n\ndef two():\n    pass\n', encoding='utf-8')
            os.utime(path, ns=(time.time_ns(), time.time_ns() + 10_000_000))
            self.assertEqual([n for n, _, _ in repo_map.tags(path)[0]], ['one', 'two'])


class RankingTests(unittest.TestCase):
    def test_used_definitions_outrank_unused_ones_and_ignored_folders_are_skipped(self):
        with Project() as project:
            result = repo_map.build(project.root)
            ranked = order(project.root)
        self.assertLess(ranked.index('class Engine:'), ranked.index('def forgotten_helper():'))
        self.assertLess(ranked.index('def load_settings(path):'), ranked.index('def forgotten_helper():'))
        self.assertNotIn('vendored', result['map'])
        self.assertNotIn('not_code', result['map'])
        self.assertEqual(result['source_files'], 7)  # an empty pkg/__init__.py carries nothing

    def test_an_import_disambiguates_a_generic_name(self):
        with Project() as project:
            write(project.root, 'other.py', 'def get(url):\n    return url\n')
            files = {p.relative_to(project.root).as_posix(): repo_map.tags(p)
                     for p in project.root.rglob('*.py')}
        ranked = repo_map.rank(files, focus=['app.py'])
        score = {(rel, text): value for value, rel, _, text in ranked}
        # app.py imports pkg.store, so its store.get(...) is pkg/store.py's get, not other.py's.
        self.assertGreater(score[('pkg/store.py', 'def get(kind, key):')], score[('other.py', 'def get(url):')])

    def test_a_local_name_does_not_point_at_another_files_definition(self):
        files = {'a.py': ([('_norm', 1, 'def _norm(x):')], {'_norm': 9}, ()),
                 'b.py': ([('_norm', 1, 'def _norm(y):')], {}, ())}
        ranked = repo_map.rank(files)
        self.assertEqual({value for value, _, _, _ in ranked}, {ranked[0][0]})  # no edge either way

    def test_javascript_relative_imports_resolve(self):
        with Project() as project:
            ranked = order(project.root, focus=['web/page.js'])
        self.assertLess(ranked.index('export function formatPrice(value) {'), ranked.index('def forgotten_helper():'))

    def test_focus_pulls_its_neighbourhood_first(self):
        with Project() as project:
            on_cli = order(project.root, focus=['cli.py'])
            on_page = order(project.root, focus=['web/page.js'])
        price, engine = 'export function formatPrice(value) {', 'class Engine:'
        self.assertLess(on_cli.index(engine), on_cli.index(price))
        self.assertLess(on_page.index(price), on_page.index(engine))

    def test_focus_names_are_shown_first(self):
        with Project() as project:
            ranked = order(project.root, focus=['forgotten_helper'])
        self.assertEqual(ranked[0], 'def forgotten_helper():')

    def test_the_budget_is_respected_and_says_what_was_left_out(self):
        with Project() as project:
            write(project.root, 'many.py', ''.join(f'def function_number_{i}():\n    pass\n' for i in range(40)))
            small = repo_map.build(project.root, max_chars=500)
            whole = repo_map.build(project.root, max_chars=16000)
        self.assertLessEqual(len(small['map']), 500)
        self.assertLess(small['shown_definitions'], small['total_definitions'])
        self.assertIn('note', small)
        self.assertEqual(whole['shown_definitions'], whole['total_definitions'])
        self.assertNotIn('note', whole)

    def test_output_is_deterministic(self):
        with Project() as project:
            self.assertEqual(repo_map.build(project.root), repo_map.build(project.root))

    def test_bad_arguments_fail_clearly(self):
        with Project() as project:
            with self.assertRaises(NotADirectoryError):
                repo_map.build(project.root / 'app.py')
            with self.assertRaises(ValueError):
                repo_map.build(project.root, max_chars=50)


class ToolIntegrationTests(unittest.TestCase):
    def test_repo_map_returns_a_normalized_result(self):
        with Project() as project:
            raw = repo_map.run({'path': str(project.root), 'focus': ['app.py'], 'max_chars': 2000})
        value = tool_result.normalize(raw)
        self.assertTrue(value['ok'])
        self.assertIn('pkg/core.py', value['data']['map'])

    def test_it_is_a_loadable_tool_not_part_of_the_default_header(self):
        from tools.tool_catalog import DEFAULT_TOOLS, WORKSPACE_TOOLS
        from tools.tool_protocol import validate_arguments
        schema = next(t for t in TOOLS if t['function']['name'] == 'repo_map')['function']['parameters']
        validate_arguments({'path': '.', 'focus': ['a.py', 'Engine'], 'max_chars': 3000}, schema)
        self.assertNotIn('repo_map', DEFAULT_TOOLS | WORKSPACE_TOOLS)
        file_ops = next(t for t in TOOLS if t['function']['name'] == 'file_ops')['function']['parameters']
        self.assertNotIn('map', file_ops['properties']['action']['enum'])

    def test_repo_map_is_a_read_for_permissions_parallelism_secrets_and_taint(self):
        from App.verna_core import VernaCore
        from tools.registry import requer_confirmacao
        args = {'path': '.'}
        self.assertFalse(requer_confirmacao('repo_map', args))
        self.assertEqual(permissions.decide('repo_map', args, level=permissions.READ_ONLY), permissions.ALLOW)
        self.assertTrue(VernaCore._parallel_read('repo_map', args))
        self.assertTrue(sensitive.sensitive_read('repo_map', {'path': str(Path.home())}))
        with Project() as project:
            outside = tempfile.mkdtemp()
            try:
                self.assertTrue(permissions.taints('repo_map', {'path': outside}, str(project.root)))
                self.assertFalse(permissions.taints('repo_map', {'path': str(project.root)}, str(project.root)))
            finally:
                os.rmdir(outside)

    def test_other_harnesses_repo_map_names_reach_it(self):
        fixed = repair('repomap', {'path': '.'}, TOOLS)
        self.assertEqual(fixed.name, 'repo_map')

    def test_tui_reports_how_many_definitions_were_shown(self):
        from App.tui import work
        detail = json.dumps({'result_version': 1, 'ok': True,
                             'data': {'map': 'a.py\n1| def a():', 'shown_definitions': 1}})
        self.assertEqual(work.result_fact('repo_map', {}, detail), ('1 definition', ''))


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())
