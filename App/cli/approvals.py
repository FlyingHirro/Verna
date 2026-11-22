"""Inline approval prompts (confirm and menu) for the Verna terminal."""
import difflib

from prompt_toolkit import PromptSession, print_formatted_text
from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl

MAX_PREVIEW_LINES = 20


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
    return app.run()


def ask_confirm(event, *, input=None, output=None):
    """Return 'yes' | 'conversation' | 'no'."""
    name = event.get('nome') or event.get('name') or 'tool'
    args = event.get('args') or {}
    action = args.get('action') or args.get('operation') or ''
    target = _target(args)
    header = f'Verna wants to run: {name}' + (f' ({action})' if action else '') + (f' -> {target}' if target else '')
    lines = [('bold', header)]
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
    return _run({}, kb, lambda: prompt, input=input, output=output)


def ask_menu(event, *, input=None, output=None):
    """Arrow-key menu. Returns the chosen option, custom text, or None (Esc)."""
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
    if idx is None:
        return None
    if allow_custom and idx == len(items) - 1:
        try:
            text = PromptSession(input=input, output=output).prompt('> ')
        except (KeyboardInterrupt, EOFError):
            return None
        return text.strip() or None
    return options[idx]
