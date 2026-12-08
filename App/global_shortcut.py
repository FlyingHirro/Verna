"""A desktop-wide keyboard shortcut on Linux, through the XDG GlobalShortcuts portal.

Wayland does not let an application grab keys for itself. The portal asks the compositor
instead: KDE and GNOME show a dialog to accept the suggested keys; Hyprland lists the
shortcut (``hyprctl globalshortcuts``) and the user binds it in hyprland.conf with
``bind = CTRL ALT, V, global, verna:voice``. Windows uses RegisterHotKey instead
(App/voice_conversation.py).

Everything runs on a private D-Bus connection with its own GLib main loop thread, so it
works whether or not GTK's loop is running and never touches pywebview's connection.
"""
import itertools
import threading

PORTAL = 'org.freedesktop.portal.Desktop'
PORTAL_PATH = '/org/freedesktop/portal/desktop'
SHORTCUTS = 'org.freedesktop.portal.GlobalShortcuts'
APP_ID = 'verna'  # matches verna.desktop (verna --install-desktop); unregistered, the portal guesses
RESPONSE_SECONDS = 4.0
_tokens = itertools.count(1)


class ShortcutError(RuntimeError):
    pass


class PortalShortcut:
    """One shortcut. ``start()`` returns once the portal answered (or after a few seconds)."""

    def __init__(self, shortcut_id, description, preferred_trigger, on_activate):
        self.shortcut_id = shortcut_id
        self.description = description
        self.preferred_trigger = preferred_trigger
        self.on_activate = on_activate
        self.app_id = None            # 'verna' once registered with the portal
        self.trigger = ''             # what the compositor reports, e.g. 'Ctrl+Alt+V'; '' when unbound
        self.state = 'off'            # off | starting | bound | waiting | error
        self.error = None
        self._thread = None
        self._loop = None
        self._context = None
        self._bus = None
        self._session = None
        self._ready = threading.Event()

    # --- public ---------------------------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return self.status()
        self.state, self.error, self.trigger = 'starting', None, ''
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name=f'verna-shortcut-{self.shortcut_id}', daemon=True)
        self._thread.start()
        if not self._ready.wait(RESPONSE_SECONDS):
            self.state = 'waiting'    # KDE/GNOME: a dialog is waiting for the user
        return self.status()

    def stop(self):
        loop, context, bus, session = self._loop, self._context, self._bus, self._session
        if loop is None:
            return
        def close():
            if bus is not None and session:
                try:
                    bus.call_sync(PORTAL, session, 'org.freedesktop.portal.Session', 'Close',
                                  None, None, 0, 2000, None)
                except Exception:
                    pass
            loop.quit()
            return False
        context.invoke_full(0, close)
        if self._thread:
            self._thread.join(3)
        self._thread = self._loop = self._context = self._bus = self._session = None
        self.state = 'off'

    def status(self):
        return {'state': self.state, 'trigger': self.trigger, 'app_id': self.app_id, 'error': self.error}

    # --- portal conversation (runs on the shortcut thread) -----------------------------
    def _run(self):
        try:
            from gi.repository import Gio, GLib
        except ImportError:
            self._fail('PyGObject não está instalado (python-gobject).')
            return
        self._context = GLib.MainContext.new()
        self._context.push_thread_default()
        self._loop = GLib.MainLoop.new(self._context, False)
        try:
            address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
            flags = (Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                     | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION)
            self._bus = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
            self._register(Gio, GLib)
            self._bus.signal_subscribe(PORTAL, SHORTCUTS, 'Activated', PORTAL_PATH, None,
                                       Gio.DBusSignalFlags.NONE, self._activated)
            self._bus.signal_subscribe(PORTAL, SHORTCUTS, 'ShortcutsChanged', PORTAL_PATH, None,
                                       Gio.DBusSignalFlags.NONE, self._changed)
            token = self._token()
            self._request(Gio, GLib, 'CreateSession', GLib.Variant('(a{sv})', ({
                'handle_token': GLib.Variant('s', token),
                'session_handle_token': GLib.Variant('s', self._token())},)), token, self._created)
        except Exception as exc:
            self._fail(_describe(exc))
            self._context.pop_thread_default()
            return
        self._loop.run()
        self._context.pop_thread_default()

    def _register(self, Gio, GLib):
        """Name the app 'verna' so Hyprland shows verna:voice; needs verna.desktop installed."""
        try:
            self._bus.call_sync(PORTAL, PORTAL_PATH, 'org.freedesktop.host.portal.Registry', 'Register',
                                GLib.Variant('(sa{sv})', (APP_ID, {})), None, Gio.DBusCallFlags.NONE, 3000, None)
            self.app_id = APP_ID
        except Exception:
            self.app_id = None  # Older portal or no desktop entry: the portal names the app itself.

    def _token(self):
        return f'verna{next(_tokens)}'

    def _request(self, Gio, GLib, method, parameters, token, then):
        sender = self._bus.get_unique_name()[1:].replace('.', '_')
        path = f'{PORTAL_PATH}/request/{sender}/{token}'
        def on_response(_bus, _sender, _path, _iface, _signal, args, subscription=None):
            code, results = args.unpack()
            self._bus.signal_unsubscribe(holder[0])
            if code != 0:
                self._fail('O sistema recusou o atalho.' if code == 1 else 'O portal cancelou o pedido do atalho.')
                return
            try:
                then(Gio, GLib, results)
            except Exception as exc:
                self._fail(_describe(exc))
        # Subscribed before the call, so a fast answer is never missed.
        holder = [self._bus.signal_subscribe(PORTAL, 'org.freedesktop.portal.Request', 'Response', path, None,
                                             Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)]
        self._bus.call_sync(PORTAL, PORTAL_PATH, SHORTCUTS, method, parameters, None,
                            Gio.DBusCallFlags.NONE, 10000, None)

    def _created(self, Gio, GLib, results):
        self._session = results['session_handle']
        token = self._token()
        shortcuts = [(self.shortcut_id, {'description': GLib.Variant('s', self.description),
                                         'preferred_trigger': GLib.Variant('s', self.preferred_trigger)})]
        self._request(Gio, GLib, 'BindShortcuts', GLib.Variant('(oa(sa{sv})sa{sv})', (
            self._session, shortcuts, '', {'handle_token': GLib.Variant('s', token)})), token, self._bound)

    def _bound(self, Gio, GLib, results):
        self._read_trigger(results.get('shortcuts') or [])
        self.state = 'bound'
        self._ready.set()

    def _read_trigger(self, shortcuts):
        for shortcut_id, properties in shortcuts:
            if shortcut_id == self.shortcut_id:
                self.trigger = str(properties.get('trigger_description') or '')

    def _changed(self, _bus, _sender, _path, _iface, _signal, args):
        session, shortcuts = args.unpack()
        if session == self._session:
            self._read_trigger(shortcuts)

    def _activated(self, _bus, _sender, _path, _iface, _signal, args):
        session, shortcut_id = args.unpack()[:2]
        if session != self._session or shortcut_id != self.shortcut_id:
            return
        # Off the portal thread: the callback may open the microphone or wait on locks.
        threading.Thread(target=self._fire, name='verna-shortcut-activated', daemon=True).start()

    def _fire(self):
        try:
            self.on_activate()
        except Exception as exc:
            print(f'[shortcut] {self.shortcut_id}: {type(exc).__name__}: {exc}')

    def _fail(self, message):
        self.state, self.error = 'error', message
        self._ready.set()
        print(f'[shortcut] {self.shortcut_id}: {message}')
        if self._loop is not None:
            self._loop.quit()


def _describe(exc):
    text = str(exc)
    if 'ServiceUnknown' in text or 'was not provided by any .service' in text or 'UnknownInterface' in text \
            or 'No such interface' in text:
        return ('Este ambiente não oferece atalhos globais (portal GlobalShortcuts). '
                'Instale o xdg-desktop-portal do seu desktop (KDE, GNOME 48+ ou Hyprland).')
    return text
