"""llama.cpp and Strata updaters; GitHub, downloads and processes are mocked."""
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx

from tools import backend_updates as updates


def release_zip(build):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('llama-server.exe', f'fake server {build}')
        archive.writestr('hip/ggml-hip.dll', 'fake hip')
        archive.writestr('ggml-base.dll', 'base')
    return buffer.getvalue()


def asset(name, data=b'', digest=None):
    return {'name': name, 'size': len(data), 'browser_download_url': f'https://example.invalid/{name}',
            'digest': digest if digest is not None else 'sha256:' + hashlib.sha256(data).hexdigest()}


def releases(build=12638, data=None, digest=None):
    data = release_zip(build) if data is None else data
    return [
        {'tag_name': 'v1.0.0', 'prerelease': False, 'assets': [asset('llama-v1.0.0-bin-win-rocm-10.0-x64.zip')]},
        {'tag_name': f'b{build}', 'prerelease': True, 'assets': [
            asset(f'llama-b{build}-bin-win-vulkan-x64.zip'),
            asset(f'llama-b{build}-bin-win-rocm-10.0-x64.zip', data, digest),
            asset(f'cudart-llama-bin-win-cuda-12.4-x64.zip')]},
        {'tag_name': 'b12635', 'prerelease': True, 'assets': [asset('llama-b12635-bin-win-rocm-10.0-x64.zip')]},
    ]


def github(listing, payload):
    def handler(request):
        if request.url.host == 'api.github.com':
            return httpx.Response(200, json=listing)
        return httpx.Response(200, content=payload)
    return lambda: httpx.Client(transport=httpx.MockTransport(handler))


def version_runner(build_for_path):
    def run(command, **kwargs):
        build = build_for_path(Path(command[0]))
        if build is None:
            return subprocess.CompletedProcess(command, 1, '', 'missing DLL')
        return subprocess.CompletedProcess(command, 0, '', f'version: 1.0.0-dev (build {build}, commit abc1234)\n')
    return run


class LlamaCppUpdateTests(unittest.TestCase):
    """The Windows build (zip, .exe, .dll), whatever system runs the tests."""
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        platform = patch.object(updates, 'PLATFORM', 'windows')
        platform.start()
        self.addCleanup(platform.stop)

    def tearDown(self):
        self.directory.cleanup()

    def test_installed_parses_version_output(self):
        with patch('subprocess.run', side_effect=version_runner(lambda path: 12623)):
            self.assertEqual(updates.llamacpp_installed('C:/x/llama-server.exe'), {'build': 12623, 'commit': 'abc1234'})

    def test_latest_picks_highest_b_tag_and_win_rocm_asset(self):
        latest = updates.llamacpp_latest(http_factory=github(releases(12638), b''))
        self.assertEqual(latest['build'], 12638)
        self.assertEqual(latest['tag'], 'b12638')
        self.assertEqual(latest['asset'], 'llama-b12638-bin-win-rocm-10.0-x64.zip')
        self.assertEqual(len(latest['sha256']), 64)

    def test_install_extracts_tests_and_switches_config(self):
        latest = updates.llamacpp_latest(http_factory=github(releases(12638), b''))
        lines = []
        with patch('subprocess.run', side_effect=version_runner(lambda path: 12638)), \
             patch('tools.llamacpp_backend.factory.update_settings') as save:
            result = updates.llamacpp_install(latest, self.root, lines.append,
                                              http_factory=github([], release_zip(12638)))
        folder = self.root / 'llamacpp-rocm-b12638'
        self.assertEqual(result['build'], 12638)
        self.assertEqual(Path(result['executable']), folder / 'llama-server.exe')
        self.assertEqual(Path(result['backend']), folder / 'hip/ggml-hip.dll')
        save.assert_called_once_with({'executable': result['executable'], 'backend': result['backend'], 'load': False})
        self.assertEqual(list(self.root.glob('.download-*')), [])
        self.assertTrue(lines)

    def test_digest_mismatch_keeps_config(self):
        latest = updates.llamacpp_latest(http_factory=github(releases(12638, digest='sha256:' + '0' * 64), b''))
        with patch('subprocess.run', side_effect=version_runner(lambda path: 12638)), \
             patch('tools.llamacpp_backend.factory.update_settings') as save:
            with self.assertRaises(updates.UpdateError) as caught:
                updates.llamacpp_install(latest, self.root, lambda line: None,
                                         http_factory=github([], release_zip(12638)))
        save.assert_not_called()
        self.assertIn('SHA-256', str(caught.exception))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_failed_test_start_keeps_config(self):
        latest = updates.llamacpp_latest(http_factory=github(releases(12638), b''))
        with patch('subprocess.run', side_effect=version_runner(lambda path: None)), \
             patch('tools.llamacpp_backend.factory.update_settings') as save:
            with self.assertRaises(updates.UpdateError):
                updates.llamacpp_install(latest, self.root, lambda line: None,
                                         http_factory=github([], release_zip(12638)))
        save.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_failure_after_config_points_at_new_build_keeps_the_folder(self):
        # update_settings can save the config and then fail closing the old runtime: the
        # folder the config now names must survive, or no working llama.cpp is left.
        latest = updates.llamacpp_latest(http_factory=github(releases(12638), b''))
        folder = self.root / 'llamacpp-rocm-b12638'
        saved = {}
        def save_then_fail(changes):
            saved.update(changes)
            raise RuntimeError('could not stop the old server')
        with patch('subprocess.run', side_effect=version_runner(lambda path: 12638)), \
             patch('tools.llamacpp_backend.factory.update_settings', side_effect=save_then_fail), \
             patch('tools.llamacpp_backend.factory.configuration', side_effect=lambda: {'executable': saved.get('executable')}):
            with self.assertRaises(RuntimeError):
                updates.llamacpp_install(latest, self.root, lambda line: None,
                                         http_factory=github([], release_zip(12638)))
        self.assertTrue((folder / 'llama-server.exe').is_file())

    def test_zip_with_parent_paths_is_refused(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('../evil.exe', 'x')
        data = buffer.getvalue()
        latest = updates.llamacpp_latest(http_factory=github(releases(12638, data=data), b''))
        with patch('tools.llamacpp_backend.factory.update_settings') as save:
            with self.assertRaises(updates.UpdateError):
                updates.llamacpp_install(latest, self.root, lambda line: None, http_factory=github([], data))
        save.assert_not_called()
        self.assertFalse((self.root.parent / 'evil.exe').exists())

    def test_builds_lists_installed_folders_newest_first(self):
        for build in (12556, 12623):
            folder = self.root / f'llamacpp-rocm-b{build}'
            (folder / 'hip').mkdir(parents=True)
            (folder / 'llama-server.exe').write_text('x')
            (folder / 'hip/ggml-hip.dll').write_text('x')
        (self.root / 'llamacpp').mkdir()
        self.assertEqual([b['build'] for b in updates.llamacpp_builds(self.root)], [12623, 12556])


def release_tar(build, backend=True):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
        files = {f'llama-b{build}/llama-server': f'fake server {build}'}
        if backend:
            files[f'llama-b{build}/libggml-hip.so'] = 'fake hip'
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def linux_releases(build, data):
    return [{'tag_name': f'b{build}', 'prerelease': True, 'assets': [
        asset(f'llama-b{build}-bin-ubuntu-vulkan-x64.tar.gz'),
        asset(f'llama-b{build}-bin-win-rocm-10.0-x64.zip'),
        asset(f'llama-b{build}-bin-ubuntu-rocm-10.0-x64.tar.gz', data)]}]


class LinuxLlamaCppUpdateTests(unittest.TestCase):
    """The Ubuntu ROCm build: a tar.gz with llama-server and libggml-hip.so."""
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        platform = patch.object(updates, 'PLATFORM', 'linux')
        platform.start()
        self.addCleanup(platform.stop)

    def install(self, data):
        latest = updates.llamacpp_latest(http_factory=github(linux_releases(13068, data), b''))
        self.assertEqual(latest['asset'], 'llama-b13068-bin-ubuntu-rocm-10.0-x64.tar.gz')
        with patch('subprocess.run', side_effect=version_runner(lambda path: 13068)), \
             patch('tools.llamacpp_backend.factory.update_settings') as save:
            result = updates.llamacpp_install(latest, self.root, lambda line: None,
                                              http_factory=github([], data))
        return result, save

    def test_installs_the_ubuntu_rocm_tarball_keeping_the_execute_bit(self):
        result, save = self.install(release_tar(13068))
        folder = self.root / 'llamacpp-rocm-b13068'
        server = folder / 'llama-b13068' / 'llama-server'
        self.assertEqual(Path(result['executable']), server)
        self.assertEqual(Path(result['backend']), folder / 'llama-b13068' / 'libggml-hip.so')
        if os.name != 'nt':
            self.assertTrue(server.stat().st_mode & 0o100)
        save.assert_called_once_with({'executable': str(server), 'backend': result['backend'], 'load': False})
        self.assertEqual([build['build'] for build in updates.llamacpp_builds(self.root)], [13068])
        self.assertEqual(updates.runtime_root({'executable': str(server)}), self.root)

    def test_a_server_without_a_separate_backend_library_is_accepted(self):
        result, save = self.install(release_tar(13068, backend=False))
        self.assertEqual(result['backend'], '')

    def test_tar_with_parent_paths_is_refused(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            info = tarfile.TarInfo('../escape')
            info.size = 1
            archive.addfile(info, io.BytesIO(b'x'))
        with self.assertRaises(updates.UpdateError):
            self.install(buffer.getvalue())
        self.assertFalse((self.root.parent / 'escape').exists())

    def test_default_runtime_folder_follows_xdg(self):
        with patch.dict('os.environ', {'XDG_DATA_HOME': str(self.root)}):
            self.assertEqual(updates.runtime_root({}), self.root / 'verna' / 'runtime')


class StrataUpdateTests(unittest.TestCase):
    CHECK = {'ok': True, 'engine': {'installed': {'version': '0.1.66'}, 'offered': {'version': '0.1.67'}, 'status': 'update'},
             'control': {'installed': '0.1.66', 'offered': '0.1.66', 'status': 'current'}, 'serving': []}

    def test_strata_check_reduces_cli_payload(self):
        with patch('tools.strata_backend.cli.run_json', return_value=self.CHECK) as run:
            result = updates.strata_check()
        self.assertEqual(run.call_args[0][0], ['update', '--check'])
        self.assertEqual(result, {'engine': {'installed': '0.1.66', 'offered': '0.1.67', 'status': 'update'},
                                  'control': {'installed': '0.1.66', 'offered': '0.1.66', 'status': 'current'}})

    def test_strata_install_streams_and_invalidates(self):
        def stream(args, timeout, on_line, configured=None):
            on_line({'stage': 'download', 'pct': 50})
            return {'ok': True}
        lines = []
        with patch('tools.strata_backend.cli.stream_jsonl', side_effect=stream) as run, \
             patch('tools.strata_backend.factory._lifecycle') as life:
            updates.strata_install(lines.append)
        self.assertEqual(run.call_args[0][0], ['update', '--yes', '--stop-model', '--start-again', '--output', 'jsonl'])
        self.assertEqual(lines, ['download 50%'])
        life.invalidate.assert_called_once()


class JobTests(unittest.TestCase):
    def test_update_refused_while_generating(self):
        jobs = updates.UpdateJobs()
        with patch.object(updates, 'llamacpp_latest') as latest:
            result = jobs.start('llamacpp', busy=lambda: True)
        self.assertEqual(result, {'ok': False, 'error': 'Aguarde a geração terminar antes de atualizar.'})
        latest.assert_not_called()

    def test_second_job_refused_while_running(self):
        jobs = updates.UpdateJobs()
        release = threading.Event()
        with patch.object(updates, '_run_strata', side_effect=lambda progress: release.wait(5) and {'ok': True}):
            self.assertTrue(jobs.start('strata', busy=lambda: False)['ok'])
            self.assertEqual(jobs.start('llamacpp', busy=lambda: False),
                             {'ok': False, 'error': 'Já existe uma atualização em andamento.'})
            self.assertEqual(jobs.status()['state'], 'running')
            release.set()
            for _ in range(100):
                if jobs.status()['state'] != 'running':
                    break
                time.sleep(.02)
        self.assertEqual(jobs.status()['state'], 'done')

    def test_failed_job_reports_error(self):
        jobs = updates.UpdateJobs()
        with patch.object(updates, '_run_strata', side_effect=updates.UpdateError('sem rede')):
            jobs.start('strata', busy=lambda: False)
            for _ in range(100):
                if jobs.status()['state'] != 'running':
                    break
                time.sleep(.02)
        self.assertEqual((jobs.status()['state'], jobs.status()['error']), ('error', 'sem rede'))

    def test_unknown_kind_refused(self):
        self.assertFalse(updates.UpdateJobs().start('ollama', busy=lambda: False)['ok'])


class StreamJsonlTests(unittest.TestCase):
    def test_stream_jsonl_reports_lines_and_returns_last(self):
        from tools.strata_backend import cli
        script = Path(tempfile.mkdtemp()) / 'fake_strata.py'
        script.write_text('import json\nprint(json.dumps({"stage": "a"}))\nprint("noise")\nprint(json.dumps({"ok": True, "done": 1}))\n')
        seen = []
        import sys
        with patch.object(cli, 'locate', return_value=Path(sys.executable)):
            last = cli.stream_jsonl([str(script)], 30, seen.append)
        self.assertEqual(seen, [{'stage': 'a'}, {'ok': True, 'done': 1}])
        self.assertEqual(last, {'ok': True, 'done': 1})

    def test_stream_jsonl_timeout_after_progress_says_timeout(self):
        from tools.strata_backend import cli
        script = Path(tempfile.mkdtemp()) / 'slow_strata.py'
        script.write_text('import json, sys, time\nprint(json.dumps({"stage": "a"}), flush=True)\ntime.sleep(10)\n')
        import sys
        with patch.object(cli, 'locate', return_value=Path(sys.executable)):
            with self.assertRaises(cli.StrataError) as caught:
                cli.stream_jsonl([str(script)], 1, lambda event: None)
        self.assertEqual(str(caught.exception), 'Strata não respondeu em 1s.')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
