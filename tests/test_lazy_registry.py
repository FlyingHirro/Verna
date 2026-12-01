"""Tool schemas come from a source-keyed cache; a tool's module is imported on its first call.

Importing every tool module (matplotlib, playwright, httpx, pypdf...) made starting the
engine take seconds. The cache holds only schemas and is keyed by the hash of every
tools/*.py file, so any edit falls back to a full discovery that rewrites it.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(code):
    done = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    lines = done.stdout.strip().splitlines()
    return lines[-1] if lines else ''


def warm():
    run('import tools.registry')  # a first import after any tool edit builds the cache


class LazyRegistry(unittest.TestCase):
    def test_a_warm_start_registers_every_tool_without_importing_heavy_modules(self):
        warm()
        loaded = json.loads(run('import json, sys, tools.registry as r; '
                                'print(json.dumps([m for m in ("matplotlib", "playwright.sync_api", "pypdf", '
                                '"googleapiclient.discovery", "tools.chart_generator", "tools.fetch_page_js") '
                                'if m in sys.modules]))'))
        self.assertEqual(loaded, [])

    def test_cached_schemas_equal_a_full_discovery(self):
        cached = run('import json, tools.registry as r; print(json.dumps(r.TOOLS, sort_keys=True))')
        full = run('import json, tools.registry as r; r._discover(use_cache=False); '
                   'print(json.dumps(r.TOOLS, sort_keys=True))')
        self.assertEqual(json.loads(cached), json.loads(full))

    def test_a_lazily_registered_tool_runs_and_imports_its_module_then(self):
        warm()
        out = json.loads(run('import json, sys, tools.registry as r; before = "tools.calculate" in sys.modules; '
                             'res = r.dispatch("calculate", {"expression": "2*21"}); '
                             'print(json.dumps([before, "tools.calculate" in sys.modules, "42" in res]))'))
        self.assertEqual(out, [False, True, True])

    def test_the_fingerprint_changes_when_any_tool_source_changes(self):
        from tools import registry
        base = registry._fingerprint({'a.py': b'x = 1', 'b.py': b'y = 2'})
        self.assertNotEqual(base, registry._fingerprint({'a.py': b'x = 1', 'b.py': b'y = 3'}))
        self.assertNotEqual(base, registry._fingerprint({'a.py': b'x = 1', 'b.py': b'y = 2', 'c.py': b''}))
        self.assertEqual(base, registry._fingerprint({'b.py': b'y = 2', 'a.py': b'x = 1'}))


if __name__ == '__main__':
    unittest.main()
