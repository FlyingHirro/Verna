"""The desktop window's operating-system integration on Linux: opening and revealing files,
notifications, screen capture, file-dialog filters, read-aloud voices, the global shortcut,
routine triggers, VRAM, volume and the application-menu entry. System calls are mocked."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools import desktop_os


class FileDialogFilterTests(unittest.TestCase):
    def test_every_filter_is_one_pywebview_accepts_on_both_systems(self):
        from webview.util import parse_file_type
        for windows in (True, False):
            with patch.object(desktop_os, 'WINDOWS', windows):
                for kind in ('projector', 'draft_model', 'embedding_model', 'executable', 'backend'):
                    for item in desktop_os.file_types(kind):
                        parse_file_type(item)  # raises ValueError before the dialog would open

    def test_linux_executables_are_not_hidden_by_an_extension(self):
        with patch.object(desktop_os, 'WINDOWS', False):
            self.assertEqual(desktop_os.file_types('executable'), ('Todos os arquivos (*)',))
            self.assertIn('Backend GPU (*.so;*.so.*)', desktop_os.file_types('backend'))
        with patch.object(desktop_os, 'WINDOWS', True):
            self.assertEqual(desktop_os.file_types('backend'), ('Backend GPU (*.dll)',))
        self.assertIsNone(desktop_os.file_types('anything'))


@unittest.skipIf(os.name == 'nt', 'Linux behaviour')
class OpenAndRevealTests(unittest.TestCase):
    def test_open_uses_xdg_open_detached(self):
        with patch('shutil.which', return_value='/usr/bin/xdg-open'), \
             patch.object(desktop_os, 'start_detached') as start:
            desktop_os.open_path('/tmp/file.pdf')
        start.assert_called_once_with(['/usr/bin/xdg-open', '/tmp/file.pdf'])

    def test_open_without_xdg_utils_says_what_to_install(self):
        with patch('shutil.which', return_value=None), self.assertRaises(RuntimeError) as caught:
            desktop_os.open_path('/tmp/file.pdf')
        self.assertIn('xdg-utils', str(caught.exception))

    def test_reveal_selects_the_file_through_the_file_manager_interface(self):
        with patch.object(desktop_os, '_session_bus_call') as call, patch.object(desktop_os, 'open_path') as fallback:
            desktop_os.reveal_path('/tmp/out/report.pdf')
        name, path, interface, method, (signature, values) = call.call_args.args
        self.assertEqual((interface, method, signature), ('org.freedesktop.FileManager1', 'ShowItems', '(ass)'))
        self.assertEqual(values, (['file:///tmp/out/report.pdf'], ''))
        fallback.assert_not_called()

    def test_reveal_falls_back_to_opening_the_folder(self):
        with patch.object(desktop_os, '_session_bus_call', side_effect=RuntimeError('no file manager')), \
             patch.object(desktop_os, 'open_path') as fallback:
            desktop_os.reveal_path('/tmp/out/report.pdf')
        fallback.assert_called_once_with(Path('/tmp/out'))


@unittest.skipIf(os.name == 'nt', 'Linux behaviour')
class NotificationTests(unittest.TestCase):
    item = {'id': 7, 'texto': 'Pagar a conta', 'title': 'Lembrete da Verna'}

    def test_freedesktop_notification_carries_title_text_and_hint(self):
        with patch.object(desktop_os, '_session_bus_call', return_value=(5,)) as call:
            self.assertEqual(desktop_os.notify(self.item), 'desktop')
        name, path, interface, method, (signature, values) = call.call_args.args[:5]
        self.assertEqual((interface, method), ('org.freedesktop.Notifications', 'Notify'))
        app, replaces, icon, title, body, actions, hints, timeout = values
        self.assertEqual((app, title, timeout), ('Verna', 'Lembrete da Verna', 0))
        self.assertTrue(body.startswith('Pagar a conta'))
        self.assertIn('Abra Lembretes', body)
        self.assertEqual(hints['desktop-entry'].unpack(), 'verna')

    def test_without_pygobject_notify_send_is_used(self):
        done = subprocess.CompletedProcess([], 0, b'', b'')
        with patch.object(desktop_os, '_session_bus_call', side_effect=ImportError('gi')), \
             patch('shutil.which', return_value='/usr/bin/notify-send'), \
             patch('subprocess.run', return_value=done) as run:
            self.assertEqual(desktop_os.notify(self.item), 'desktop')
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], '/usr/bin/notify-send')
        self.assertEqual(argv[-3:-1], ['--', 'Lembrete da Verna'])

    def test_a_silent_notification_service_is_an_error(self):
        with patch.object(desktop_os, '_session_bus_call', side_effect=RuntimeError('ServiceUnknown')), \
             self.assertRaises(RuntimeError):
            desktop_os.notify(self.item)

    def test_reminders_report_the_desktop_channel(self):
        from App.verna_ui_bridge import Api
        bridge = object.__new__(Api)
        bridge._window = Mock()
        bridge._window.evaluate_js.return_value = True
        with patch.object(desktop_os, 'notify', return_value='desktop'):
            self.assertEqual(bridge._deliver_reminder(self.item), {'channels': ['app', 'desktop']})
        with patch.object(desktop_os, 'notify', side_effect=RuntimeError('no daemon')):
            delivery = bridge._deliver_reminder(self.item)
        self.assertEqual(delivery['channels'], ['app'])
        self.assertEqual(delivery['system_error'], 'no daemon')


@unittest.skipIf(os.name == 'nt', 'Linux behaviour')
class ScreenCaptureTests(unittest.TestCase):
    def test_wayland_uses_a_compositor_tool_not_xwayland(self):
        from PIL import Image
        def fake_grim(argv, **kwargs):
            Image.new('RGB', (64, 32), 'red').save(argv[-1])
            return subprocess.CompletedProcess(argv, 0, b'', b'')
        with patch.dict(os.environ, {'WAYLAND_DISPLAY': 'wayland-1'}), \
             patch('shutil.which', side_effect=lambda name: '/usr/bin/grim' if name == 'grim' else None), \
             patch('subprocess.run', side_effect=fake_grim) as run, \
             patch('PIL.ImageGrab.grab') as xgrab:
            image = desktop_os.grab_screen()
        self.assertEqual(image.size, (64, 32))
        self.assertEqual(run.call_args.args[0][0], '/usr/bin/grim')
        xgrab.assert_not_called()

    def test_wayland_without_a_capture_tool_names_one(self):
        with patch.dict(os.environ, {'WAYLAND_DISPLAY': 'wayland-1'}), patch('shutil.which', return_value=None), \
             self.assertRaises(RuntimeError) as caught:
            desktop_os.grab_screen()
        self.assertIn('grim', str(caught.exception))

    def test_x11_keeps_pillow(self):
        env = {key: value for key, value in os.environ.items() if key != 'WAYLAND_DISPLAY'}
        with patch.dict(os.environ, env, clear=True), patch('PIL.ImageGrab.grab', return_value='image') as grab:
            self.assertEqual(desktop_os.grab_screen(), 'image')
        grab.assert_called_once_with()


@unittest.skipIf(os.name == 'nt', 'Linux behaviour')
class ReadAloudTests(unittest.TestCase):
    def setUp(self):
        from App.voice_service import VoiceService
        self.service = VoiceService()

    def test_voices_are_the_piper_catalog(self):
        voices = self.service.voices()
        names = [voice['name'] for voice in voices]
        self.assertIn('en_US-amy-medium', names)
        amy = voices[names.index('en_US-amy-medium')]
        self.assertEqual(amy['language'], 'en-US')
        self.assertIn('Amy', amy['label'])

    def test_speak_plays_the_chosen_voice_with_piper_and_stop_stops_it(self):
        speaker = Mock()
        with patch('App.voice_service.store.get', return_value={'name': 'en_US-lessac-medium', 'piper': 'pt_BR-faber-medium'}), \
             patch('App.voice_tts.PiperSpeaker', return_value=speaker) as make:
            self.assertEqual(self.service.speak('Hello'), {'speaking': True, 'voice': 'en_US-lessac-medium'})
        make.assert_called_once_with(voice='en_US-lessac-medium')
        speaker.say.assert_called_once_with('Hello')
        self.assertTrue(self.service.stop_speech())
        speaker.stop.assert_called_once_with()
        self.assertIsNone(self.service.speaker)

    def test_without_a_choice_an_english_voice_reads(self):
        with patch('App.voice_service.store.get', return_value={}), patch('App.voice_tts.PiperSpeaker') as make:
            self.assertTrue(self.service.speak('Hi')['voice'].startswith('en_US'))
        self.assertTrue(make.call_args.kwargs['voice'].startswith('en_US'))

    def test_a_fixed_voice_overrides_the_hands_free_choice(self):
        from App.voice_tts import PiperSpeaker
        speaker = PiperSpeaker(voice='en_US-amy-medium')
        piper = Mock()
        with patch('App.voice_tts.download'), patch.dict('sys.modules', {'piper': piper}), \
             patch('tools.workspace_store.get', return_value={'piper': 'pt_BR-faber-medium'}):
            speaker._voice()
        piper.PiperVoice.load.assert_called_once()
        self.assertIn('en_US-amy-medium', str(piper.PiperVoice.load.call_args.args[0]))


class VoiceSelectionTests(unittest.TestCase):
    def test_choosing_a_reading_voice_keeps_the_hands_free_voice(self):
        from App.workspace_features import WorkspaceFeatures
        features = object.__new__(WorkspaceFeatures)
        features._voice = Mock()
        features._voice.voices.return_value = [{'name': 'en_US-amy-medium', 'language': 'en-US'}]
        features.conversation_id_ativa = None
        saved = {}
        with patch('App.workspace_features.store.get', return_value={'piper': 'pt_BR-cadu-medium'}), \
             patch('App.workspace_features.store.save', side_effect=lambda kind, value, key: saved.update(value)):
            features._workspace_action('voice_select', {'name': 'en_US-amy-medium'})
        self.assertEqual(saved, {'piper': 'pt_BR-cadu-medium', 'name': 'en_US-amy-medium'})


@unittest.skipIf(os.name == 'nt', 'Linux behaviour')
class GlobalShortcutTests(unittest.TestCase):
    def hands(self):
        from App.voice_conversation import HandsFree
        return HandsFree(lambda *a: '', lambda *a: None, Mock(speaking=False))

    def test_the_hotkey_uses_the_portal_and_stops_it(self):
        hands = self.hands()
        portal = Mock()
        portal.status.return_value = {'state': 'bound', 'trigger': 'Ctrl+Alt+V', 'app_id': 'verna', 'error': None}
        with patch('App.global_shortcut.PortalShortcut', return_value=portal) as make:
            status = hands.configure(False, True)
        self.assertEqual(make.call_args.args[:3], ('voice', 'Verna: falar ou interromper', 'CTRL+ALT+v'))
        self.assertEqual(make.call_args.args[3], hands.hotkey)
        portal.start.assert_called_once_with()
        self.assertEqual(status['hotkey_note'], 'Atalho ativo: Ctrl+Alt+V.')
        hands.configure(False, False)
        portal.stop.assert_called_once_with()
        self.assertIsNone(hands.portal_shortcut)

    def test_hyprland_is_told_the_bind_line(self):
        hands = self.hands()
        portal = Mock()
        portal.status.return_value = {'state': 'bound', 'trigger': '', 'app_id': 'verna', 'error': None}
        with patch('App.global_shortcut.PortalShortcut', return_value=portal), \
             patch.dict(os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': 'x'}):
            note = hands.configure(False, True)['hotkey_note']
        self.assertIn('bind = CTRL ALT, V, global, verna:voice', note)
        self.assertIn('hl.dsp.global("verna:voice")', note)
        portal.status.return_value = {'state': 'bound', 'trigger': '', 'app_id': None, 'error': None}
        with patch.dict(os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': 'x'}):
            self.assertIn('verna --install-desktop', hands.status()['hotkey_note'])
        portal.status.return_value = {'state': 'error', 'trigger': '', 'app_id': None, 'error': 'sem portal'}
        self.assertEqual(hands.status()['hotkey_note'], 'Atalho indisponível: sem portal')
        hands.configure(False, False)
        self.assertNotIn('hotkey_note', hands.status())

    def test_only_this_sessions_shortcut_fires(self):
        from App.global_shortcut import PortalShortcut
        fired = []
        shortcut = PortalShortcut('voice', 'd', 'CTRL+ALT+v', lambda: fired.append(1))
        shortcut._session = '/session/a'
        args = lambda session, name: Mock(unpack=lambda: (session, name, 0, {}))
        with patch('threading.Thread') as thread:
            shortcut._activated(None, None, None, None, None, args('/session/b', 'voice'))
            shortcut._activated(None, None, None, None, None, args('/session/a', 'other'))
            thread.assert_not_called()
            shortcut._activated(None, None, None, None, None, args('/session/a', 'voice'))
            thread.assert_called_once()
        shortcut._fire()
        self.assertEqual(fired, [1])

    def test_trigger_description_is_read_from_the_portal_answer(self):
        from App.global_shortcut import PortalShortcut
        shortcut = PortalShortcut('voice', 'd', 'CTRL+ALT+v', lambda: None)
        shortcut._session = '/s'
        shortcut._changed(None, None, None, None, None,
                          Mock(unpack=lambda: ('/s', [('voice', {'trigger_description': 'Ctrl+Alt+V'})])))
        self.assertEqual(shortcut.trigger, 'Ctrl+Alt+V')

    def test_a_missing_portal_is_explained(self):
        from App.global_shortcut import _describe
        self.assertIn('xdg-desktop-portal', _describe(RuntimeError('GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown')))


@unittest.skipIf(os.name == 'nt', 'Linux behaviour')
class RoutineTriggerTests(unittest.TestCase):
    def test_a_locker_process_or_logind_means_locked(self):
        from App import event_triggers
        probe = event_triggers.SystemProbe()
        with patch.object(event_triggers.SystemProbe, 'process_names', return_value={'bash', 'hyprlock'}):
            self.assertTrue(probe.locked())
        with patch.object(event_triggers.SystemProbe, 'process_names', return_value={'bash'}), \
             patch.object(event_triggers, '_logind_locked', return_value=False):
            self.assertFalse(probe.locked())
        with patch.dict(os.environ, {'XDG_SESSION_ID': '3'}), \
             patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'yes\n', '')):
            self.assertTrue(event_triggers._logind_locked())

    def test_udisks_mounts_are_removable_drives(self):
        from App import event_triggers
        part = lambda device, mount: Mock(device=device, mountpoint=mount, opts='rw')
        with patch('psutil.disk_partitions', return_value=[part('/dev/nvme0n1p2', '/'),
                                                            part('/dev/sdb1', '/run/media/hiro/PENDRIVE')]), \
             patch.object(event_triggers, '_linux_removable', wraps=event_triggers._linux_removable):
            self.assertEqual(event_triggers.SystemProbe.removable_drives(), {'/run/media/hiro/PENDRIVE'})


class VramTests(unittest.TestCase):
    def test_amdgpu_counters_are_summed(self):
        from tools.inference_metrics import linux_vram
        with tempfile.TemporaryDirectory() as root:
            for card, used, total in (('card0', 100, 1000), ('card1', 20, 500)):
                device = Path(root) / card / 'device'
                device.mkdir(parents=True)
                (device / 'mem_info_vram_used').write_text(str(used))
                (device / 'mem_info_vram_total').write_text(str(total))
            (Path(root) / 'card1-DP-1' / 'device').mkdir(parents=True)  # a connector: no counters
            self.assertEqual(linux_vram(root), (120, 1500))

    def test_nvidia_smi_when_sysfs_has_nothing(self):
        from tools.inference_metrics import linux_vram
        with tempfile.TemporaryDirectory() as root, patch('shutil.which', return_value='/usr/bin/nvidia-smi'), \
             patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, '1024, 8192\n', '')):
            self.assertEqual(linux_vram(root), (1024 * 2 ** 20, 8192 * 2 ** 20))


@unittest.skipIf(os.name == 'nt', 'Linux behaviour')
class SystemToolTests(unittest.TestCase):
    def test_volume_through_wpctl(self):
        from tools import system_control
        calls = []
        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, 'Volume: 0.42 [MUTED]\n', '')
        with patch('shutil.which', side_effect=lambda name: '/usr/bin/wpctl' if name == 'wpctl' else None), \
             patch('subprocess.run', side_effect=run):
            self.assertEqual(system_control.run_volume_control({'acao': 'get'}), 'Volume atual: 42% (mudo)')
            self.assertEqual(system_control.run_volume_control({'acao': 'set', 'nivel': 130}), 'Volume ajustado para 100%')
            self.assertEqual(system_control.run_volume_control({'acao': 'mute'}), 'Volume mudo.')
        self.assertEqual(calls[1], ('wpctl', 'set-volume', '@DEFAULT_AUDIO_SINK@', '1.00'))
        self.assertEqual(calls[2], ('wpctl', 'set-mute', '@DEFAULT_AUDIO_SINK@', '1'))

    def test_volume_through_pactl(self):
        from tools import system_control
        outputs = {'get-sink-volume': 'Volume: front-left: 26214 /  40% / -23.88 dB\n', 'get-sink-mute': 'Mute: no\n'}
        with patch('shutil.which', side_effect=lambda name: '/usr/bin/pactl' if name == 'pactl' else None), \
             patch('subprocess.run', side_effect=lambda argv, **k: subprocess.CompletedProcess(argv, 0, outputs.get(argv[1], ''), '')):
            self.assertEqual(system_control.run_volume_control({'acao': 'get'}), 'Volume atual: 40%')

    def test_open_app_starts_a_command_or_an_installed_app(self):
        from tools import system_control
        with patch('shutil.which', side_effect=lambda name: '/usr/bin/firefox' if name == 'firefox' else None), \
             patch.object(desktop_os, 'start_detached') as start:
            self.assertEqual(system_control.run_open_app({'name': 'firefox --new-window'}), "Opened 'firefox --new-window'")
        start.assert_called_once_with(['firefox', '--new-window'])
        with patch('shutil.which', side_effect=lambda name: '/usr/bin/gtk-launch' if name == 'gtk-launch' else None), \
             patch.object(system_control, '_desktop_entry_exists', return_value=True), \
             patch.object(desktop_os, 'start_detached') as start:
            system_control.run_open_app({'name': 'org.gnome.Calculator.desktop'})
        start.assert_called_once_with(['/usr/bin/gtk-launch', 'org.gnome.Calculator'])
        with patch('shutil.which', return_value=None):
            self.assertEqual(system_control.run_open_app({'name': 'nothing-here'}), "Error: 'nothing-here' not found")


class DesktopEntryTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'POSIX path quoting')
    def test_entry_is_written_once_and_a_foreign_one_is_kept(self):
        from App.cli import install
        with tempfile.TemporaryDirectory() as root:
            launcher = Path(root) / 'my apps' / 'bin' / 'verna-desktop'
            launcher.parent.mkdir(parents=True)
            launcher.write_text('#!/bin/sh\n')
            folder = Path(root) / 'applications'
            self.assertTrue(install.install_desktop_entry(launcher, Path(root) / 'icon.png', folder))
            text = (folder / 'verna.desktop').read_text()
            self.assertIn(f'Exec="{launcher.resolve()}"', text)
            self.assertIn('StartupWMClass=verna', text)
            self.assertFalse(install.install_desktop_entry(launcher, Path(root) / 'icon.png', folder))
            (folder / 'verna.desktop').write_text('[Desktop Entry]\nName=Someone else\n')
            with self.assertRaises(FileExistsError):
                install.install_desktop_entry(launcher, Path(root) / 'icon.png', folder)

    @unittest.skipIf(os.name == 'nt', 'POSIX path quoting')
    def test_exec_quotes_characters_the_desktop_spec_reserves(self):
        from App.cli import install
        self.assertIn(r'Exec="/a/\$b\"c/verna-desktop"', install.desktop_entry('/a/$b"c/verna-desktop', '/i.png'))

    def test_the_flag_parses(self):
        from App.cli.args import parse
        self.assertTrue(parse(['--install-desktop']).install_desktop)

    def test_linux_launcher_is_executable_and_runs_the_bridge(self):
        launcher = Path(__file__).resolve().parents[1] / 'bin' / 'verna-desktop'
        self.assertIn('App/verna_ui_bridge.py', launcher.read_text())
        if os.name != 'nt':
            self.assertTrue(os.access(launcher, os.X_OK))


if __name__ == '__main__':
    unittest.main()
