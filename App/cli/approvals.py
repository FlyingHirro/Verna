"""Inline approval prompts (confirm and menu) for the Verna terminal."""
import contextlib
import difflib
import threading

from prompt_toolkit import PromptSession, print_formatted_text
from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl

MAX_PREVIEW_LINES = 20
EXPIRED_TEXT = 'That request expired.'


class _Expired:
    def __repr__(self):
        return '<expired>'


EXPIRED = _Expired()  # Result of a prompt closed by expire().
_active_lock = threading.Lock()
_active = {'app': None, 'expired': False}


def expire():
    """Close the approval or menu prompt that is open now, from any thread: its request expired."""
    with _active_lock:
        app = _active['app']
        _active['expired'] = True
    if app is None:
        return False
    loop = app.loop

    def close():
        if app.is_running and app.future is not None and not app.future.done():
            app.exit(result=EXPIRED)

    if loop is not None:
        try:
            loop.call_soon_threadsafe(close)
        except RuntimeError:
            pass  # That prompt already ended.
    return True


@contextlib.contextmanager
def _tracked(app):
    with _active_lock:
        _active['app'], _active['expired'] = app, False
    try:
        yield
    finally:
        with _active_lock:
            _active['app'] = None


def _close_if_expired(app):
    with _active_lock:
        expired = _active['expired'] and _active['app'] is app
    if expired:
        app.exit(result=EXPIRED)


def _say_expired(output):
    print_formatted_text(FormattedText([('ansiyellow', EXPIRED_TEXT + '\n')]), output=output)


def _head(text, limit=MAX_PREVIEW_LINES):
    lines = str(text).splitlines()
    out = lines[:limit]
    if len(lines) > limit:
        out.append(f'… ({len(lines) - limit} more lines)')
    return out


def _preview(name, args):
    """Return list of (style, line) for the action preview."""
    args = args or {}
    out = []
    edits = args.get('edits')
    if edits:
        for e in edits:
            old = str(e.get('find', e.get('old', '')))
            new = str(e.get('replacement', e.get('replace', e.get('new', ''))))
            diff = difflib.unified_diff(old.splitlines(), new.splitlines(), 'before', 'after', lineterm='', n=1)
            for line in diff:
                style = 'ansigreen' if line.startswith('+') and not line.startswith('+++') else \
                    'ansired' if line.startswith('-') and not line.startswith('---') else ''
                out.append((style, line))
    elif args.get('content') is not None:
        out.extend(('', l) for l in _head(args['content']))
    elif name == 'run_command' or args.get('command'):
        out.append(('', '$ ' + str(args.get('command', ''))))
    elif name == 'execute_code' or args.get('code'):
        out.extend(('', l) for l in _head(args.get('code', '')))
    return out


def _target(args):
    args = args or {}
    for k in ('path', 'file', 'filename', 'url', 'target', 'destination'):
        if args.get(k):
            return str(args[k])
    return ''


def _run(app_kwargs, bindings, render, input=None, output=None):
    app = Application(layout=Layout(Window(FormattedTextControl(render), dont_extend_height=True)),
                      key_bindings=bindings, full_screen=False, input=input, output=output, **app_kwargs)
    with _tracked(app):
        return app.run(pre_run=lambda: _close_if_expired(app))


def confirm_header(event):
    """'Verna wants to run: <tool> (<action>) -> <target>' for a confirm event's data."""
    name = event.get('nome') or event.get('name') or 'tool'
    args = event.get('args') if isinstance(event.get('args'), dict) else {}
    action = args.get('action') or args.get('operation') or ''
    target = _target(args)
    return f'Verna wants to run: {name}' + (f' ({action})' if action else '') + (f' -> {target}' if target else '')


def ask_confirm(event, *, input=None, output=None):
    """Return 'yes' | 'conversation' | 'no' for a confirm event's ``data``.

    'no' too when expire() closed the prompt (it then says the request expired)."""
    name = event.get('nome') or event.get('name') or 'tool'
    args = event.get('args') if isinstance(event.get('args'), dict) else {}
    lines = [('bold', confirm_header(event))]
    lines.extend(_preview(name, args))
    print_formatted_text(FormattedText([(s, l + '\n') if i == len(lines) - 1 else (s, l + '\n')
                                        for i, (s, l) in enumerate(lines)]), output=output)

    kb = KeyBindings()

    def answer(value):
        def handler(ev):
            ev.app.exit(result=value)
        return handler

    for key, value in (('y', 'yes'), ('Y', 'yes'), ('a', 'conversation'), ('A', 'conversation'),
                       ('n', 'no'), ('N', 'no'), ('c-c', 'no')):
        kb.add(key)(answer(value))
    kb.add('escape', eager=True)(answer('no'))

    prompt = [('bold', 'Allow? '), ('', '[y] yes  [a] always this conversation  [n] no  (Esc = no) ')]
    answer = _run({}, kb, lambda: prompt, input=input, output=output)
    if answer is EXPIRED:
        _say_expired(output)
        return 'no'
    return answer


def ask_menu(event, *, input=None, output=None):
    """Arrow-key menu for a menu event's ``data``. Returns the chosen option, custom
    text, or None (Esc, or expire() closed it)."""
    title = event.get('question') or event.get('title') or event.get('prompt') or ''
    options = []
    for o in event.get('options') or []:
        options.append(str(o.get('label', o.get('value', o))) if isinstance(o, dict) else str(o))
    allow_custom = bool(event.get('allow_custom'))
    custom_label = 'Type your own answer…'
    items = options + ([custom_label] if allow_custom else [])
    if not items:
        return None
    if title:
        print_formatted_text(FormattedText([('bold', str(title) + '\n')]), output=output)

    state = {'i': 0}
    kb = KeyBindings()

    @kb.add('up')
    @kb.add('k')
    def _up(ev):
        state['i'] = (state['i'] - 1) % len(items)

    @kb.add('down')
    @kb.add('j')
    def _down(ev):
        state['i'] = (state['i'] + 1) % len(items)

    @kb.add('enter')
    def _enter(ev):
        ev.app.exit(result=state['i'])

    @kb.add('escape', eager=True)
    @kb.add('c-c')
    def _esc(ev):
        ev.app.exit(result=None)

    def render():
        frags = []
        for n, label in enumerate(items):
            sel = n == state['i']
            frags.append(('bold' if sel else '', ('> ' if sel else '  ') + label + '\n'))
        return frags[:-1] + [(frags[-1][0], frags[-1][1].rstrip('\n'))]

    idx = _run({}, kb, render, input=input, output=output)
    if idx is EXPIRED:
        _say_expired(output)
        return None
    if idx is None:
        return None
    if allow_custom and idx == len(items) - 1:
        session = PromptSession(input=input, output=output)
        try:
            with _tracked(session.app):
                text = session.prompt('> ', pre_run=lambda: _close_if_expired(session.app))
        except (KeyboardInterrupt, EOFError):
            return None
        if text is EXPIRED:
            _say_expired(output)
            return None
        return text.strip() or None
    return options[idx]
