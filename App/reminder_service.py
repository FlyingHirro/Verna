"""Background notification delivery while the desktop app is running."""
import base64
import json
import os
import subprocess
import threading
from pathlib import Path
from xml.sax.saxutils import escape
from tools import action_log, reminders


def windows_toast(item):
    if os.name != "nt":
        raise RuntimeError("Windows notifications are unavailable on this system.")
    import winreg
    # Register the unpackaged desktop app's display name for Windows notifications.
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\AppUserModelId\Verna") as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Verna")
        winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(Path(__file__).parent / "ui" / "verna-logo.png"))
    xml = ('<toast duration="long"><visual><binding template="ToastGeneric">'
           '<text>' + escape(item.get('title', 'Lembrete da Verna')) + '</text><text>' + escape(item["texto"][:1000]) +
           '</text><text>' + escape(item.get('hint', 'Abra Lembretes na Verna para concluir ou adiar.')) + '</text>'
           '</binding></visual></toast>')
    # User text is XML data in an environment variable, never PowerShell code.
    env = dict(os.environ, VERNA_TOAST_XML=base64.b64encode(xml.encode("utf-8")).decode("ascii"),
               VERNA_TOAST_TAG=str(item["id"]))
    script = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:VERNA_TOAST_XML)))
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$toast.Tag = $env:VERNA_TOAST_TAG
$toast.Group = 'reminders'
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Verna')
if ($null -ne $notifier.Setting -and $notifier.Setting.ToString() -ne 'Enabled') { throw ('Notifications: ' + $notifier.Setting) }
$notifier.Show($toast)
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            env=env, capture_output=True, timeout=15,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[:1500])


class ReminderScheduler:
    def __init__(self, deliver, poll_seconds=5):
        self.deliver = deliver
        self.poll_seconds = poll_seconds
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name="verna-reminders")
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)

    def tick(self):
        for _ in range(10):
            if self.stop_event.is_set():
                break
            item = reminders.claim_due()
            if item is None:
                break
            action_id = action_log.begin("reminder_notification", {"id": item["id"], "texto": item["texto"]}, agent="scheduler")
            try:
                delivery = self.deliver(item)
                if not delivery.get("channels"):
                    raise RuntimeError(delivery.get("error", "No notification channel available."))
            except Exception as exc:
                reminders.finish_delivery(item, error=str(exc))
                action_log.finish(action_id, {"error": str(exc)}, status="error")
                continue
            # Delivered. Recording it is retried on its own: treating a locked
            # database here as a failed delivery re-sent the reminder a minute later.
            for attempt in range(3):
                try:
                    reminders.finish_delivery(item, delivery=json.dumps(delivery, ensure_ascii=False))
                    break
                except Exception as exc:
                    if attempt == 2:
                        print(f"[reminders] Delivered #{item['id']} but could not record it: {type(exc).__name__}: {exc}")
                    elif self.stop_event.wait(0.5):
                        break
            try:
                action_log.finish(action_id, delivery)
            except Exception as exc:
                print(f"[action log] Cannot record result: {exc}")

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:
                print(f"[reminders] {type(exc).__name__}: {exc}")
            self.stop_event.wait(self.poll_seconds)
