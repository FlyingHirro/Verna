"""The chat screen: transcript, prompt pinned at the bottom, status bar.

``turn_event`` turns host events (the wire envelope ``{'seq', 'kind', 'data'}``) into
transcript blocks.
"""
import threading
import time

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Static

from App.cli.render import parse_args, tool_ok, tool_summary
from App.tui.bars import HintLine, Ribbon
from App.tui.cost import cached_share
from App.tui.screens import show_sigil
from App.tui.finder import FinderSheet
from App.tui.glance import GlanceSheet, Services

INCOMPLETE_TEXT = {
    'cut_short': 'The answer was cut short.',
    'failed_changes': 'Finished, but some file changes failed.',
    'plan_pending': 'Finished with plan steps still pending.',
    '': 'Finished, but Verna marked the task incomplete.',
}
from App.tui.widgets import (CONTINUE_KEY, NARROW_WIDTH, QUEUED_TEXT, ContinueOffer, PromptInput,
                             Transcript, is_plan_tool, tool_key)

PLACEHOLDER = 'Ask a follow-up…'
SERVICES_TICK_SECONDS = 3  # How often the side panel's "running for" times refresh.
# Past this, stopping a turn needs a second press: one Esc too many ended multi-hour runs.
LONG_TURN_SECONDS = 120
CONFIRM_PRESS_SECONDS = 3.0
# A turn that ended with one of these offers Continue (App.tui.widgets.ContinueOffer).
CONTINUE_STATUSES = frozenset({'cancelled', 'interrupted', 'incomplete', 'error'})


class ChatScreen(Screen):
    BINDINGS = [
        Binding('escape', 'interrupt', 'interrupt', priority=True, show=False),
        Binding('ctrl+t', 'toggle_thinking', 'thinking', priority=True, show=False),
        Binding('ctrl+o', 'expand_tool', 'expand tool', priority=True, show=False),
        # The prompt (a TextArea) would take these; they scroll the conversation instead.
        Binding('pageup', "scroll_transcript('page_up')", 'scroll up', priority=True, show=False),
        Binding('pagedown', "scroll_transcript('page_down')", 'scroll down', priority=True, show=False),
        Binding('ctrl+home', "scroll_transcript('scroll_home')", 'top', priority=True, show=False),
        Binding('ctrl+end', "scroll_transcript('scroll_end')", 'bottom', priority=True, show=False),
        Binding(CONTINUE_KEY, 'continue_turn', 'continue', priority=True, show=False),
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._started = {}       # tool key -> [(monotonic start, summary), ...] oldest first
        self._answered = False   # Answer text arrived during this turn.
        self._queued_shown = False
        self.services = Services()  # Background commands of the running turn (side panel).
        self.busy = False
        self.interrupting = False
        self.task_status = None    # 'queued' (behind another request) / 'waiting' / None.
        self._continue_offer = None  # The newest stopped turn's ContinueOffer, while it stands.

    def compose(self) -> ComposeResult:
        yield Ribbon(id='ribbon')
        with Horizontal(id='chat-body'):
            with Vertical(id='chat-main'):
                yield Transcript(id='transcript')
                yield FinderSheet(id='finder')
                with Vertical(id='dock'):
                    with Horizontal(id='prompt-row'):
                        yield Static(id='sigil')
                        yield PromptInput(id='prompt', placeholder=PLACEHOLDER, compact=True,
                                          highlight_cursor_line=False, soft_wrap=True)
            yield GlanceSheet(id='glance')
        yield HintLine('chat', id='hints')

    @property
    def transcript(self) -> Transcript:
        return self.query_one('#transcript', Transcript)

    @property
    def ribbon(self) -> Ribbon:
        return self.query_one('#ribbon', Ribbon)

    def show_plan(self, steps) -> None:
        """Steps from update_plan / a progress event: the transcript's checklist and Glance's PLAN
        section. A plan opens Glance on a wide terminal unless Hiro closed it."""
        checklist = self.transcript.plan(steps)
        self._turn_steps = list(checklist.steps)
        app = self.app
        app.plan_steps = list(checklist.steps)
        opens = self.busy and not self.glance.display and app.size.width >= NARROW_WIDTH
        if opens and not getattr(app, 'glance_closed', False):
            self.glance.display = True
            self.show_hints()
        refresh = getattr(app, 'refresh_info', None)
        if refresh is not None:
            refresh()

    @property
    def hints(self) -> HintLine:
        return self.query_one('#hints', HintLine)

    @property
    def glance(self) -> GlanceSheet:
        return self.query_one('#glance', GlanceSheet)

    def on_resize(self, event) -> None:
        self.apply_width()

    def apply_width(self) -> None:
        """Narrow layout below NARROW_WIDTH columns (one-glyph gutter)."""
        narrow = self.app.size.width < NARROW_WIDTH
        self.set_class(narrow, '-narrow')
        self.transcript.set_narrow(narrow)
        self.ribbon.set_narrow(narrow)

    def on_mount(self) -> None:
        for name in ('mode', 'model_name', 'backend_name'):
            self.watch(self.app, name, lambda _value: self.show_mode_line(), init=False)
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.show_mode_line())
        self.show_mode_line()
        self.apply_width()
        refresh_side = getattr(self.app, 'refresh_info', None)
        if refresh_side is not None:
            refresh_side()
        maximum = getattr(self.app, 'context_max', None)
        if maximum:
            self.ribbon.set_context(maximum=maximum)
        self.set_interval(SERVICES_TICK_SECONDS, self._tick_services)
        self.query_one('#prompt', PromptInput).focus()

    def _tick_services(self) -> None:
        if self.services.running:
            self._refresh_side()
        if self.busy and self.activity_text():
            self.show_hints()  # Keeps the elapsed time and last-output age current.

    def _refresh_side(self) -> None:
        refresh_side = getattr(self.app, 'refresh_info', None)
        if refresh_side is not None:
            refresh_side()

    def show_mode_line(self) -> None:
        show_sigil(self)
        self.ribbon.set_model(getattr(self.app, 'model_name', ''), getattr(self.app, 'backend_name', ''))
        self.show_hints()

    def hint_state(self) -> str:
        card = self.app.active_card() if hasattr(self.app, 'active_card') else None
        if card is not None:
            return 'waiting'
        if self.interrupting:
            return 'interrupting'
        if not self.busy:
            return 'idle'
        if self.task_status == 'queued':
            return 'behind'
        prompt = next(iter(self.query('#prompt')), None)
        if prompt is not None and prompt.text.strip():
            return 'queued'
        return 'working'

    def show_hints(self) -> None:
        state = self.hint_state()
        keys = ()
        if state == 'idle' and self.continue_offered:
            keys = [(CONTINUE_KEY, 'continue')]
        elif state == 'waiting':
            prompt = next(iter(self.query('#prompt')), None)
            typing = prompt is not None and prompt.text.strip() and not self.app.active_card().has_focus
            keys = [('tab', 'to answer')] if typing else self.app.active_card().hint_keys()
        self.hints.show(getattr(self.app, 'mode', 'chat'), state, keys, self.activity_text())

    def activity_text(self) -> str:
        """'working 7h12m · last output 40s ago': in the morning, tells a long run from a stuck one."""
        running = self.turn_seconds() if hasattr(self, 'app') else None
        if running is None or running < 60:
            return ''
        from App.tui.cost import duration
        text = f'working {duration(running)}'
        last = getattr(self, '_last_event_at', None)
        if last is not None and time.monotonic() - last >= 30:
            text += f' · last output {duration(time.monotonic() - last)} ago'
        return text

    def on_text_area_changed(self, event) -> None:
        if self.busy:
            self.show_hints()

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.interrupting = False
        self.task_status = None
        self.show_hints()

    # --- turn lifecycle ---------------------------------------------------------

    @property
    def continue_offered(self) -> bool:
        offer = self._continue_offer
        return offer is not None and offer.is_attached

    def offer_continue(self) -> None:
        """Put the Continue control under the turn that just ended; an older one goes away."""
        self.retire_continue()
        self._continue_offer = self.transcript.continue_offer()
        self.show_hints()

    def retire_continue(self) -> None:
        """Take the Continue control away (a new turn starts, or it was used)."""
        offer, self._continue_offer = self._continue_offer, None
        if offer is None:
            return
        if offer.is_attached:
            offer.remove()
        if self.is_mounted:
            self.show_hints()

    def begin_turn(self, text: str) -> None:
        self.retire_continue()  # Only the newest stopped turn offers Continue.
        card = getattr(self.app, '_local_card', None)
        if card is not None and not card.done:
            card.answer('keep')  # A new message instead of y: the plan card stands down.
        self._turn_steps = []
        self._turn_started = self._last_event_at = time.monotonic()
        self._started.clear()
        self._answered = False
        self._queued_shown = False
        self.transcript.add_user(text)
        self.ribbon.set_generating(False)
        self.set_busy(True)

    def turn_finished(self, result) -> None:
        transcript = self.transcript
        status = result.status
        stopped_by_user = self.interrupting  # Esc was pressed; set_busy below clears it.
        if not self._answered and result.text and status in ('completed', 'incomplete'):
            transcript.answer_delta(result.text)  # A result with no streamed text (e.g. from a tool).
        transcript.end_turn()
        prompt = next(iter(self.query('#prompt')), None)
        if prompt is not None and self.app._custom_for is None:
            prompt.placeholder = PLACEHOLDER  # A denial's 'say why' ends with the turn.
        self.ribbon.set_generating(False)
        self.set_busy(False)
        if self.services.running:  # A turn's commands stop with it.
            self.services.clear()
            self._refresh_side()
        if status == 'cancelled' or (status == 'interrupted' and stopped_by_user):
            transcript.status('Stopped.', 'warning')
        elif status == 'interrupted':
            # Not the user: the engine went away (crash, restart, or the terminal that runs it quit).
            transcript.status(f'The engine stopped mid-task. Continue ({CONTINUE_KEY}) resumes from the saved '
                              'progress.', 'warning')
        if status in ('cancelled', 'interrupted') and getattr(self.app, 'changes_count', 0):
            transcript.status(f'{self.app.changes_count} files changed so far · /changes to review · /undo')
        elif status == 'incomplete':
            transcript.status(INCOMPLETE_TEXT.get(getattr(result, 'reason', ''), INCOMPLETE_TEXT['']), 'warning')
        elif status == 'error':
            transcript.status('The request failed.' + (f' {result.text}' if result.text else ''), 'error')
        if status in ('completed', 'incomplete'):
            self.add_receipt()
            from App.evidence import ledger_line
            line = ledger_line(getattr(result, 'ledger', None))
            if line:
                transcript.status(line)
        if status == 'completed' and getattr(self.app, 'mode', None) == 'plan':
            self.app.show_plan_card(getattr(self, '_turn_steps', []))
        if status in CONTINUE_STATUSES:
            self.offer_continue()
        else:
            self.retire_continue()

    def turn_seconds(self):
        """How long the running turn has been going, or None when idle."""
        started = getattr(self, '_turn_started', None)
        if started is None or not self.app.runner.busy:
            return None
        return time.monotonic() - started

    def add_receipt(self) -> None:
        """The turn's receipt line: time, model rounds, tokens, cache (App.tui.cost)."""
        from App.tui.cost import receipt_text
        app = self.app
        turn = getattr(app, 'cost_turn', None)
        rounds = [r for r in getattr(app, 'cost_rounds', []) if r.get('turn') == turn]
        started = getattr(self, '_turn_started', None)
        seconds = time.monotonic() - started if started is not None else 0
        self.transcript.receipt(receipt_text(rounds, seconds))

    def turn_event(self, event: dict) -> None:
        self._last_event_at = time.monotonic()
        kind = event.get('kind')
        data = event.get('data') if isinstance(event.get('data'), dict) else {}
        transcript = self.transcript
        try:
            if kind == 'text':
                sub = data.get('kind')
                if sub == 'delta':
                    text = str(data.get('text') or '')
                    self._answered = self._answered or bool(text.strip())
                    if text and not self.ribbon.generating:
                        self.ribbon.set_generating(True)
                    transcript.answer_delta(text)
                elif sub == 'reset':
                    self._answered = False  # A final result with no new deltas still shows.
                    transcript.answer_reset()
                elif sub == 'keep':
                    # Text shown before tool calls stays; it is not the answer, so a final
                    # result with no new deltas still shows.
                    self._answered = False
                    transcript.answer_keep()
                elif sub == 'context':
                    self.ribbon.set_context(data.get('used'), data.get('maximum'), data.get('rate'))
                elif sub == 'round':
                    self.ribbon.set_cached(cached_share(data))
                # Other sub-kinds (from a newer engine) are ignored.
            elif kind == 'thought':
                transcript.thinking(str(data.get('text') or ''))
            elif kind == 'tool':
                self.tool_event(data)
            elif kind == 'task':
                self.task_event(data)
            elif kind == 'progress':
                if isinstance(data.get('steps'), list):
                    self.show_plan(data['steps'])
                elif data.get('text'):
                    transcript.status(str(data['text']))
            elif kind == 'model':
                self.app.refresh_state()
        except Exception as exc:  # Rendering must never kill the turn.
            transcript.status(f'(could not show an event: {type(exc).__name__})')

    def tool_event(self, data: dict) -> None:
        """A tool start/result: name, done, detail (arguments or result) and, on results, status."""
        transcript = self.transcript
        name = str(data.get('name') or 'tool')
        detail = str(data.get('detail') or '')
        key = tool_key(data)
        if data.get('done'):
            running = self._started.get(key) or []
            started, summary = running.pop(0) if running else (None, '')
            if not running:
                self._started.pop(key, None)
            duration = time.monotonic() - started if started else None
            self.services.observe(name, summary, detail)  # The app refreshes the side panel next.
            failed = data.get('ok') is False or bool(data.get('error'))
            status = data.get('status') or ('error' if failed else 'ok')
            if is_plan_tool(name) and tool_ok(status):
                return  # The checklist was shown when the plan was sent.
            transcript.tool_result(name, summary, status, duration, detail, key=key)
            return
        args = parse_args(detail)
        if is_plan_tool(name) and args is not None and isinstance(args.get('plan'), list):
            self._started.setdefault(key, []).append((time.monotonic(), 'plan'))
            self.show_plan(args['plan'])
            return
        from App.tui.work import short_path
        summary = short_path(tool_summary(name, detail), getattr(getattr(self.app, 'session', None), 'folder', ''))
        self._started.setdefault(key, []).append((time.monotonic(), summary))
        transcript.tool_start(name, summary, args, key=key)

    def task_event(self, data: dict) -> None:
        """The turn's task waits behind another request, or for an approval."""
        status = data.get('status')
        if status == 'queued':
            if data.get('queued_behind') and not self._queued_shown:
                self._queued_shown = True
                self.transcript.status(QUEUED_TEXT)
                self.app.notify(QUEUED_TEXT, timeout=4)
            self.task_status = 'queued'
        elif status == 'waiting':
            self.task_status = 'waiting'
        elif status is not None:
            self.task_status = None
        self.show_hints()

    # --- actions -------------------------------------------------------------

    def action_interrupt(self) -> None:
        """Esc while busy: cancel the turn (again: stop waiting for it). Off the UI thread,
        since cancelling talks to the host. Esc also closes the command autofill."""
        finder = self.query_one(FinderSheet)
        if finder.visible:
            finder.dismiss()  # Esc closes the finder only; the turn and any card are left alone.
            return
        if self.glance.display:
            self.glance.display = False  # Esc closes Glance first, and a plan won't reopen it.
            self.app.glance_closed = True
            self.show_hints()
            return
        card = self.app.active_card() if hasattr(self.app, 'active_card') else None
        if card is not None:
            card.answer_default()
            return
        runner = self.app.runner
        if not runner.busy:
            return
        running = self.turn_seconds()
        if running is not None and running >= LONG_TURN_SECONDS and not self.interrupting:
            now = time.monotonic()
            if now - getattr(self, '_stop_armed', 0.0) > CONFIRM_PRESS_SECONDS:
                self._stop_armed = now
                from App.tui.cost import duration
                self.app.notify(f'Press Esc again to stop the task (running {duration(running)}).',
                                timeout=CONFIRM_PRESS_SECONDS)
                return
        self.interrupting = True
        self.show_hints()
        start = getattr(self.app, 'in_thread', None)
        if start is not None:
            start(runner.cancel, 'cancel')  # A daemon thread: quitting never waits for it.
        else:
            threading.Thread(target=runner.cancel, name='verna-tui-cancel', daemon=True).start()

    def action_continue_turn(self) -> None:
        """Ctrl+R: the same as clicking the Continue control."""
        self.app.continue_answer()

    def on_continue_offer_pressed(self, message: ContinueOffer.Pressed) -> None:
        message.stop()
        if message.control is self._continue_offer:  # An older, retired one does nothing.
            self.app.continue_answer()

    def action_scroll_transcript(self, how: str) -> None:
        """PageUp / PageDown / Ctrl+Home / Ctrl+End: scroll the conversation (scrolling up stops
        following new text; the end follows it again)."""
        transcript = self.transcript
        if how == 'scroll_end':
            transcript.anchor()  # Scrolls to the end and follows new text again.
        elif how in ('page_up', 'page_down', 'scroll_home'):
            getattr(transcript, 'action_' + how)()

    def action_toggle_thinking(self) -> None:
        self.transcript.toggle_thinking()

    def action_expand_tool(self) -> None:
        self.transcript.toggle_newest()
