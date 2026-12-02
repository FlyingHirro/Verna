"""The Ctrl+P command palette: every CLI slash command (``App.cli.commands.COMMANDS``) plus the
full-screen app's own actions, with fuzzy search and key hints."""
from dataclasses import dataclass
from typing import Callable

from rich.text import Text
from textual.content import Content
from textual.command import DiscoveryHit, Hit, Hits, Provider

from App.cli import commands
from App.tui.widgets import palette

DESCRIPTIONS = {
    'help': 'Show the commands',
    'model': 'Switch the model (or unload it)',
    'effort': 'Thinking effort for this session',
    'permissions': "This session's permission level",
    'tools': 'List the available tools',
    'new': 'Start a new conversation',
    'clear': 'Start a new conversation',
    'resume': "Open one of this folder's conversations",
    'rename': 'Rename the conversation',
    'auto': 'Run an autonomous task',
    'deep': 'Deep research for the next message',
    'status': 'Engine, model, context, queue, folder',
    'context': 'Context usage',
    'history': 'Show the conversation again',
    'exit': 'Leave Verna',
    'quit': 'Leave Verna',
}
COMMAND_KEYS = {'model': 'ctrl+k', 'resume': 'ctrl+l', 'help': 'f1', 'exit': 'ctrl+d', 'quit': 'ctrl+d'}
TUI_COMMAND_KEYS = {'sessions': 'ctrl+l', 'glance': 'ctrl+g', 'side': 'ctrl+b', 'keys': 'f1', 'files': '@'}
NEEDS_TEXT =frozenset({'rename', 'auto'})  # Put into the prompt so the rest can be typed.


@dataclass
class Entry:
    name: str
    help: str
    key: str
    run: Callable[[], object]


def entries(app) -> list:
    """The palette's commands for ``app`` (a VernaApp), TUI actions first."""
    items = [
        Entry('Sessions', "This folder's conversations", 'ctrl+l', app.action_sessions),
        Entry('Model', 'Switch the model', 'ctrl+k', app.action_model),
        Entry('Backend', 'Switch the inference backend: llama.cpp or Strata', '', app.action_backend),
        Entry('Files', 'Attach a file (@)', '@', app.action_files),
        Entry('Skills', 'Browse skills, turn them on or off', '', app.action_skills),
        Entry('Changes', 'Files changed in this conversation, with diffs', '', app.action_changes),
        Entry('Undo', 'Restore files Verna changed', '', app.action_undo),
        Entry('Theme', 'Verna dark, light or high contrast', '', app.action_theme),
        Entry('Glance', 'Session details, changes and running commands', 'ctrl+g', app.action_toggle_glance),
        Entry('Toggle deep research', 'Deep research for the next message', '', app.action_toggle_deep),
        Entry('Copy last answer', 'Put the last answer on the clipboard', '', app.action_copy),
        Entry('Export conversation', 'Write the conversation to a Markdown file here', '', app.action_export),
        Entry('Keys', 'Every key binding', 'f1', app.action_help),
    ]
    for name in commands.COMMANDS:
        if name in NEEDS_TEXT:
            run = (lambda name=name: app.prefill(f'/{name} '))
        else:
            run = (lambda name=name: app.run_command_line(f'/{name}'))
        items.append(Entry('/' + name, DESCRIPTIONS.get(name, ''), COMMAND_KEYS.get(name, ''), run))
    from App.tui.app import TUI_COMMAND_HELP  # Here: App.tui.app imports this module.
    for name, _args, what in TUI_COMMAND_HELP:  # The app's own slash commands, as typed.
        what = what.split(' (')[0]  # The key goes in its own column.
        items.append(Entry('/' + name, what[:1].upper() + what[1:], TUI_COMMAND_KEYS.get(name, ''),
                           lambda name=name: app.run_command_line(f'/{name}')))
    return items


def _display(app, entry: Entry, name: Content) -> Content:
    """The command name (matched letters highlighted) and its key in the muted colour."""
    if not entry.key:
        return name
    return name + Content.from_rich_text(Text('  ' + entry.key, style=palette(app)['verna-muted']))


class VernaCommands(Provider):
    """Command palette provider for ``VernaApp``."""

    async def discover(self) -> Hits:
        for entry in entries(self.app):
            yield DiscoveryHit(_display(self.app, entry, Content(entry.name)), entry.run, text=entry.name,
                               help=entry.help)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        for entry in entries(self.app):
            score = matcher.match(entry.name)
            if score <= 0:
                score = matcher.match(entry.help) * 0.5
                name = Content(entry.name)
            else:
                name = matcher.highlight(entry.name)
            if score > 0:
                yield Hit(score, _display(self.app, entry, name), entry.run, text=entry.name, help=entry.help)
