"""The changes view and the undo screen: ``ChangesModal`` (task -> files -> diff, from
``HostClient.changes()``) and ``UndoModal`` (per-file checkboxes, restore through
``HostClient.undo``).

Both are cards over a dimmed backdrop in the picker styling. The undo call is made by the
caller's ``restore(task_id, paths)`` function and runs on a daemon thread here, never on the UI
loop.
"""
import threading

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import OptionList, SelectionList, Static
from textual.widgets.option_list import Option

from App.cli.client import HostError, HostLost
from App.tui.modals import header_width, hint_text, sheet_header
from App.tui.widgets import palette

NO_PREVIEW = 'No preview (binary, too large or unavailable)'
TASK_HINTS = (('↑↓', ' choose  '), ('enter', ' open  '), ('esc', ' close'))
FILE_HINTS = (('↑↓', ' choose  '), ('enter', ' show diff  '), ('esc', ' back'))
DIFF_HINTS = (('↑↓', ' scroll  '), ('esc', ' back'))
UNDO_HINTS = (('↑↓', ' move  '), ('space', ' tick  '), ('←→', ' task  '), ('r', ' restore  '), ('esc', ' cancel'))
DONE_HINTS = (('esc', ' close'),)


def changed_tasks(data) -> list:
    """The tasks of a ``changes()`` answer that have files."""
    tasks = data.get('tasks') if isinstance(data, dict) else None
    return [t for t in tasks or [] if isinstance(t, dict) and t.get('files')]


def changed_rows(data, *, with_counts: bool = False) -> list:
    """[(state, path, added, removed)] of the changed files (each path once); the counts come
    from each file's diff when ``with_counts`` and the answer carried diffs, else None."""
    rows, seen = [], set()
    for task in changed_tasks(data):
        for entry in task['files']:
            path = str(entry.get('path'))
            if path in seen:
                continue
            seen.add(path)
            added = removed = None
            if with_counts and isinstance(entry.get('diff'), str):
                from App.tui.work import diff_counts
                added, removed = diff_counts(entry['diff'])
            rows.append((str(entry.get('state') or 'modified'), path, added, removed))
    return rows


def count_files(data) -> int:
    return sum(len(t['files']) for t in changed_tasks(data))


def _objective(task: dict) -> str:
    return str(task.get('objective') or '').strip() or f"Task {task.get('task_id', '')}".strip()


def diff_text(diff, colours) -> Text:
    """A unified diff with + lines green, - lines red and @@ lines muted; the placeholder when
    ``diff`` is None."""
    if diff is None:
        return Text(NO_PREVIEW, style=colours['verna-muted'])
    text = Text()
    lines = str(diff).splitlines()
    in_hunk = False
    for n, line in enumerate(lines):
        if line.startswith('@@'):
            in_hunk = True
        if not in_hunk and line.startswith(('+++ ', '--- ')):
            style = f"bold {colours['foreground']}"
        elif line.startswith('+'):
            style = colours['success']
        elif line.startswith('-'):
            style = colours['error']
        elif line.startswith('@@'):
            style = colours['verna-muted']
        else:
            style = colours['foreground']
        text.append(line + ('\n' if n < len(lines) - 1 else ''), style=style)
    return text


class ChangesModal(ModalScreen):
    """Files Verna changed in this conversation: task list, then its files, then a file's diff."""

    BINDINGS = [
        Binding('escape', 'back', 'back', priority=True, show=False),
        Binding('backspace', 'back', 'back', show=False),
    ]

    def __init__(self, data, **kwargs):
        super().__init__(**kwargs)
        self.tasks = changed_tasks(data)
        self.stage = 'tasks'
        self.task_index = 0

    def compose(self) -> ComposeResult:
        colours = palette(self.app)
        with Vertical(id='changes-card', classes='modal-card picker-card'):
            yield Static(Text('Changes', style=f"bold {colours['foreground']}"), id='changes-title',
                         classes='modal-title')
            yield OptionList(id='changes-options', classes='changes-options')
            with VerticalScroll(id='changes-scroll', classes='modal-scroll'):
                yield Static(id='changes-diff', classes='modal-preview')
            yield Static(hint_text(TASK_HINTS, colours), id='changes-hints', classes='modal-hints')

    def on_mount(self) -> None:
        self.show_tasks()

    def _title(self, text: str) -> None:
        self._head = text
        self._header()

    def _hints(self, hints) -> None:
        self._hint_pairs = hints
        self.query_one('#changes-hints', Static).update(hint_text(hints, palette(self.app)))
        self._header()

    def _header(self) -> None:
        title = getattr(self, '_head', 'Changes')
        hints = getattr(self, '_hint_pairs', TASK_HINTS)
        self.query_one('#changes-title', Static).update(
            sheet_header(title, hints, palette(self.app), header_width(self.app)))

    def _fill(self, rows) -> None:
        colours = palette(self.app)
        options = self.query_one('#changes-options', OptionList)
        options.display = True
        self.query_one('#changes-scroll').display = False
        options.clear_options()
        for label, detail in rows:
            text = Text(no_wrap=True, overflow='ellipsis')
            text.append(label, style=colours['foreground'])
            if detail:
                text.append('  ' + detail, style=colours['verna-muted'])
            options.add_option(Option(text))
        if rows:
            options.highlighted = 0
        options.focus()

    def show_tasks(self) -> None:
        self.stage = 'tasks'
        self._title('Changes')
        self._hints(TASK_HINTS)
        rows = [(_objective(t), f"{len(t['files'])} file{'s' if len(t['files']) != 1 else ''}") for t in self.tasks]
        self._fill(rows)
        if not rows:
            self.query_one('#changes-options', OptionList).add_option(
                Option(Text('No files changed in this conversation.', style=palette(self.app)['verna-muted']),
                       disabled=True))

    def show_files(self, index: int) -> None:
        self.stage = 'files'
        self.task_index = index
        task = self.tasks[index]
        self._title(_objective(task))
        self._hints(FILE_HINTS)
        self._fill([(str(f.get('path')), str(f.get('state') or '')) for f in task['files']])

    def show_diff(self, index: int) -> None:
        self.stage = 'diff'
        entry = self.tasks[self.task_index]['files'][index]
        self._title(str(entry.get('path')))
        self._hints(DIFF_HINTS)
        self.query_one('#changes-options', OptionList).display = False
        scroll = self.query_one('#changes-scroll')
        scroll.display = True
        self.query_one('#changes-diff', Static).update(diff_text(entry.get('diff'), palette(self.app)))
        scroll.scroll_home(animate=False)
        scroll.focus()

    @property
    def diff_plain(self) -> str:
        return self.query_one('#changes-diff', Static).render().plain if self.stage == 'diff' else ''

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if self.stage == 'tasks' and event.option_index < len(self.tasks):
            self.show_files(event.option_index)
        elif self.stage == 'files':
            self.show_diff(event.option_index)

    def action_back(self) -> None:
        if self.stage == 'diff':
            self.show_files(self.task_index)
        elif self.stage == 'files':
            self.show_tasks()
        else:
            self.dismiss(None)


class UndoModal(ModalScreen):
    """Restore files of one task (the last one with changes by default; left / right switch task).

    ``restore(task_id, paths)`` is ``HostClient.undo``; it runs on a daemon thread. Dismisses
    with the results list (None when nothing was restored)."""

    BINDINGS = [
        Binding('escape', 'cancel', 'cancel', priority=True, show=False),
        Binding('r', 'confirm', 'restore', show=False),
        Binding('left', 'task(-1)', 'previous task', priority=True, show=False),
        Binding('right', 'task(1)', 'next task', priority=True, show=False),
    ]

    def __init__(self, data, restore, **kwargs):
        super().__init__(**kwargs)
        self.tasks = changed_tasks(data)
        self.restore = restore
        self.task_index = max(0, len(self.tasks) - 1)
        self.busy = False
        self.results = None
        self.error = ''

    def compose(self) -> ComposeResult:
        colours = palette(self.app)
        with Vertical(id='undo-card', classes='modal-card picker-card'):
            yield Static(Text('Undo', style=f"bold {colours['foreground']}"), id='undo-title', classes='modal-title')
            yield SelectionList(id='undo-files')
            with VerticalScroll(id='undo-scroll', classes='modal-scroll'):
                yield Static(id='undo-results', classes='modal-preview')
            yield Static(hint_text(UNDO_HINTS, colours), id='undo-hints', classes='modal-hints')

    def on_mount(self) -> None:
        self.query_one('#undo-scroll').display = False
        self.show_task()

    def current_task(self):
        return self.tasks[self.task_index] if self.tasks else None

    def show_task(self) -> None:
        colours = palette(self.app)
        task = self.current_task()
        files = self.query_one('#undo-files', SelectionList)
        files.clear_options()
        if task is None:
            title = 'Nothing to undo'
        else:
            title = f"Undo: {_objective(task)}"
            if len(self.tasks) > 1:
                title += f'  ({self.task_index + 1}/{len(self.tasks)})'
            for entry in task['files']:
                label = Text(str(entry.get('path')), style=colours['foreground'])
                if entry.get('state'):
                    label.append('  ' + str(entry['state']), style=colours['verna-muted'])
                files.add_option((label, str(entry.get('path')), True))
            files.highlighted = 0
        self._undo_title = title
        self.query_one('#undo-title', Static).update(
            sheet_header(title, UNDO_HINTS, colours, header_width(self.app)))
        files.focus()

    @property
    def selected_paths(self) -> list:
        return [str(p) for p in self.query_one('#undo-files', SelectionList).selected]

    def action_task(self, step: int) -> None:
        if self.busy or self.results is not None or len(self.tasks) < 2:
            return
        self.task_index = (self.task_index + step) % len(self.tasks)
        self.query_one('#undo-scroll').display = False
        self.show_task()

    def action_confirm(self) -> None:
        task = self.current_task()
        paths = self.selected_paths
        if self.busy or self.results is not None or task is None or not paths:
            return
        self.busy = True
        self.error = ''
        colours = palette(self.app)
        self.query_one('#undo-scroll').display = True
        self.query_one('#undo-results', Static).update(Text('Restoring…', style=colours['verna-muted']))
        # A daemon thread, not a Textual worker: quitting must not wait for a slow restore.
        threading.Thread(target=self._restore, args=(str(task.get('task_id')), paths), name='verna-tui-undo',
                         daemon=True).start()

    def _restore(self, task_id: str, paths: list) -> None:
        try:
            results = (self.restore(task_id, paths) or {}).get('results') or []
        except HostError as exc:
            self._back(self._show_error, str(exc))
            return
        except HostLost:
            self._back(self._show_error, 'Lost the connection to the Verna engine.')
            return
        except Exception as exc:
            self._back(self._show_error, f'Could not undo: {exc}')
            return
        self._back(self._show_results, results)

    def _back(self, callback, *args) -> None:
        """From the restore thread to the UI; nothing once the app has stopped."""
        app = self.app
        if not app.is_running:
            return
        try:
            app.call_from_thread(callback, *args)
        except Exception:
            pass

    def _show_error(self, message: str) -> None:
        colours = palette(self.app)
        self.busy = False
        self.error = message
        self.query_one('#undo-scroll').display = True
        self.query_one('#undo-results', Static).update(Text(message, style=colours['error']))

    def _show_results(self, results) -> None:
        colours = palette(self.app)
        self.busy = False
        self.results = list(results)
        text = Text()
        for n, item in enumerate(self.results):
            item = item if isinstance(item, dict) else {}
            ok = bool(item.get('ok'))
            detail = item.get('state') if ok else item.get('error')
            text.append(('restored  ' if ok else 'failed    ') + str(item.get('path')),
                        style=colours['success'] if ok else colours['error'])
            if detail:
                text.append(f'  {detail}', style=colours['verna-muted'])
            if n < len(self.results) - 1:
                text.append('\n')
        self.query_one('#undo-files').display = False
        self.query_one('#undo-scroll').display = True
        self.query_one('#undo-results', Static).update(text)
        self.query_one('#undo-hints', Static).update(hint_text(DONE_HINTS, colours))
        self.query_one('#undo-title', Static).update(
            sheet_header(getattr(self, '_undo_title', 'Undo'), DONE_HINTS, colours, header_width(self.app)))

    @property
    def results_plain(self) -> str:
        return self.query_one('#undo-results', Static).render().plain

    def action_cancel(self) -> None:
        if self.busy:
            return  # The restore is running; its results are shown when it ends.
        self.dismiss(self.results)
