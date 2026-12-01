"""Cost cockpit: per-round token/cache/time stats, why the prompt prefix was re-read, and where
the TUI shows them (status bar, side panel, /cost)."""
from contextlib import contextmanager
import time
import unittest
from unittest.mock import patch

from App import cache_ledger
from App.cli import args as cli_args
from tests.test_tui_chat import ScriptSession, delta, ev
from tests.test_tui_home import temp_settings, text_of

SYSTEM = {'role': 'system', 'content': 'You are Verna.'}
TOOLS = [{'type': 'function', 'function': {'name': 'file_ops', 'parameters': {'type': 'object'}}}]


def conversation(*extra):
    return [SYSTEM, {'role': 'user', 'content': 'Read a.py'},
            {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c1', 'function': {
                'name': 'file_ops', 'arguments': {'action': 'read', 'path': 'a.py'}}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'content': 'print(1)'}, *extra]


def fp(messages, tools=TOOLS, think=True):
    return cache_ledger.fingerprint(messages, tools, think)


class FormattingTests(unittest.TestCase):
    def test_receipt_text(self):
        from App.tui import cost
        rounds = [{'prompt_tokens': 9000, 'generated_tokens': 200, 'cached_tokens': 7920}] * 2
        self.assertEqual(cost.receipt_text(rounds, 24.2), '24s · 2 rounds · 18.4k tokens · 88% cached')
        self.assertEqual(cost.receipt_text([], 3), '3s · 0 rounds')
        self.assertEqual(cost.receipt_text([{'prompt_tokens': None, 'generated_tokens': None}], 65), '1m 05s · 1 round')

    def test_duration(self):
        from App.tui import cost
        self.assertEqual(cost.duration(24.4), '24s')
        self.assertEqual(cost.duration(125), '2m 05s')

    def test_short_token_counts(self):
        from App.tui import cost
        self.assertEqual([cost.short(n) for n in (950, 2000, 8722, 12400, 48000, None)],
                         ['950', '2k', '8.7k', '12.4k', '48k', '—'])


class AttributionTests(unittest.TestCase):
    def test_first_request_is_a_new_conversation(self):
        self.assertEqual(cache_ledger.attribute(None, fp(conversation())), 'new conversation')

    def test_pure_append_is_not_a_miss(self):
        before = fp(conversation())
        after = fp(conversation({'role': 'assistant', 'content': 'Done.'}, {'role': 'user', 'content': 'Next'}))
        self.assertIsNone(cache_ledger.attribute(before, after))
        self.assertIsNone(cache_ledger.attribute(before, fp(conversation())))  # The same request again.

    def test_system_prompt_change(self):
        changed = [{'role': 'system', 'content': 'You are Verna. Today is Tuesday.'}] + conversation()[1:]
        self.assertEqual(cache_ledger.attribute(fp(conversation()), fp(changed)), 'system prompt changed')

    def test_system_change_wins_over_a_later_tool_change(self):
        changed = [{'role': 'system', 'content': 'Other.'}] + conversation()[1:]
        self.assertEqual(cache_ledger.attribute(fp(conversation()), fp(changed, tools=[])), 'system prompt changed')

    def test_tool_list_change(self):
        more = TOOLS + [{'type': 'function', 'function': {'name': 'run_command', 'parameters': {}}}]
        self.assertEqual(cache_ledger.attribute(fp(conversation()), fp(conversation(), tools=more)),
                         'tool list changed')

    def test_thinking_setting_change(self):
        self.assertEqual(cache_ledger.attribute(fp(conversation()), fp(conversation(), think=False)),
                         'thinking setting changed')

    def test_trimmed_history_is_compaction(self):
        long = conversation({'role': 'assistant', 'content': 'a'}, {'role': 'user', 'content': 'b'},
                            {'role': 'assistant', 'content': 'c'}, {'role': 'user', 'content': 'd'})
        summary = {'role': 'user', 'content': 'Summary of earlier work: read a.py.'}
        compacted = [SYSTEM, summary, {'role': 'assistant', 'content': 'c'}, {'role': 'user', 'content': 'd'}]
        self.assertEqual(cache_ledger.attribute(fp(long), fp(compacted)), 'history trimmed (compaction)')
        dropped = [SYSTEM] + long[3:]  # Oldest turns dropped, nothing inserted.
        self.assertEqual(cache_ledger.attribute(fp(long), fp(dropped)), 'history trimmed (compaction)')

    def test_rewritten_earlier_message_names_its_position_and_role(self):
        rewritten = conversation()
        rewritten[3] = {'role': 'tool', 'tool_call_id': 'c1', 'content': '[older tool output pruned]'}
        rewritten.append({'role': 'user', 'content': 'go on'})
        self.assertEqual(cache_ledger.attribute(fp(conversation()), fp(rewritten)),
                         'earlier message rewritten (#4, tool)')

    def test_private_bookkeeping_keys_are_not_part_of_the_prompt(self):
        tagged = conversation()
        tagged[1] = {**tagged[1], '_retrieved_ids': [1, 2]}
        self.assertIsNone(cache_ledger.attribute(fp(conversation()), fp(tagged)))

    def test_server_dropping_its_cache_on_a_pure_append(self):
        self.assertEqual(cache_ledger.dropped(1200, 40000), 'server dropped its cache')
        self.assertIsNone(cache_ledger.dropped(39800, 40000))
        self.assertIsNone(cache_ledger.dropped(None, 40000))  # The backend does not say.
        self.assertIsNone(cache_ledger.dropped(100, None))

    def test_round_stats_from_the_final_chunk(self):
        body = {'prompt_eval_count': 50000, 'eval_count': 210, 'prompt_cached_tokens': 2000,
                'prompt_eval_duration': 160_000_000_000, 'eval_duration': 10_000_000_000}
        stats = cache_ledger.round_stats(body, 171.5, None, fp(conversation()))
        self.assertEqual(stats, {'prompt_tokens': 50000, 'cached_tokens': 2000, 'generated_tokens': 210,
                                 'prefill_seconds': 160.0, 'decode_seconds': 10.0, 'total_seconds': 171.5,
                                 'cache_miss': 'new conversation'})
        bare = cache_ledger.round_stats({'prompt_eval_count': 10, 'eval_count': 1}, 0.5, fp(conversation()),
                                        fp(conversation()), previous_prompt=10)
        self.assertEqual((bare['cached_tokens'], bare['prefill_seconds'], bare['decode_seconds'], bare['cache_miss']),
                         (None, None, None, None))

    def test_round_stats_flags_a_dropped_cache_only_without_a_prefix_change(self):
        body = {'prompt_eval_count': 41000, 'eval_count': 5, 'prompt_cached_tokens': 300}
        same = fp(conversation())
        self.assertEqual(cache_ledger.round_stats(body, 1, same, same, previous_prompt=40000)['cache_miss'],
                         'server dropped its cache')
        self.assertEqual(cache_ledger.round_stats(body, 1, same, fp(conversation(), think=False),
                                                  previous_prompt=40000)['cache_miss'], 'thinking setting changed')


class CoreRoundEventTests(unittest.TestCase):
    def core(self):
        from App.verna_core import VernaCore
        events = []
        core = VernaCore(None, persistir=False, on_texto=events.append)
        core.historico = [{'role': 'system', 'content': 'Stable system prompt.'},
                          {'role': 'user', 'content': 'hi'}]
        return core, events

    def run_round(self, core, final, tools=None, think=False):
        from tools.llamacpp_backend.provider_client import ResponseView

        @contextmanager
        def stream(_factory, _payload, *_args):
            yield iter([ResponseView({'done': False, 'message': {'content': 'ok'}}),
                        ResponseView({'done': True, 'done_reason': 'stop', 'message': {'content': ''}, **final})])

        payload = {'model': 'fixture', 'messages': core.historico, 'think': think}
        if tools:
            payload['tools'] = tools
        with patch.object(core._runtime_harness, 'stream', side_effect=stream):
            return core._consultar_modelo_streaming(payload, 5)

    def test_each_model_round_emits_one_round_event_with_attribution(self):
        core, events = self.core()
        self.run_round(core, {'prompt_eval_count': 8000, 'eval_count': 40, 'prompt_cached_tokens': 7900,
                              'prompt_eval_duration': 500_000_000, 'eval_duration': 2_000_000_000})
        rounds = [e for e in events if e['kind'] == 'round']
        self.assertEqual(len(rounds), 1)
        first = rounds[0]
        self.assertEqual((first['prompt_tokens'], first['cached_tokens'], first['generated_tokens']), (8000, 7900, 40))
        self.assertEqual((first['prefill_seconds'], first['decode_seconds']), (0.5, 2.0))
        self.assertIsInstance(first['total_seconds'], float)
        self.assertEqual(first['cache_miss'], 'new conversation')
        self.assertIn('conversation_id', first)  # Routed like every other text event.

        core.historico += [{'role': 'assistant', 'content': 'ok'}, {'role': 'user', 'content': 'more'}]
        self.run_round(core, {'prompt_eval_count': 8100, 'eval_count': 3, 'prompt_cached_tokens': 8040})
        self.run_round(core, {'prompt_eval_count': 8300, 'eval_count': 3}, tools=TOOLS)
        rounds = [e for e in events if e['kind'] == 'round']
        self.assertEqual([r['cache_miss'] for r in rounds], ['new conversation', None, 'tool list changed'])
        self.assertIsNone(rounds[2]['cached_tokens'])  # The backend did not report it.

    def test_round_event_comes_after_the_final_context_event(self):
        core, events = self.core()
        self.run_round(core, {'prompt_eval_count': 100, 'eval_count': 2})
        kinds = [e['kind'] for e in events if e['kind'] in ('context', 'round')]
        self.assertEqual(kinds, ['context', 'round'])


class HostRoutingTests(unittest.TestCase):
    def test_host_forwards_round_events_to_the_conversations_terminal_only(self):
        """The host's engine-event filter is the only kind filter on the way to a terminal
        (Session.run_turn and the TUI bridge forward every 'text' event as is)."""
        import collections
        import threading
        from types import SimpleNamespace
        from unittest.mock import Mock
        from App.local_host import LocalHost
        host = object.__new__(LocalHost)
        host.condition = threading.Condition()
        mine = SimpleNamespace(conversation_id=7, seq=0, events=collections.deque(), wakeup=Mock())
        other = SimpleNamespace(conversation_id=8, seq=0, events=collections.deque(), wakeup=Mock())
        host.clients = {'a': mine, 'b': other}
        data = {'kind': 'round', 'conversation_id': 7, 'prompt_tokens': 10, 'cache_miss': None}
        host._on_engine_event('text', data)
        self.assertEqual([e['data'] for e in mine.events], [data])
        self.assertFalse(other.events)


def round_event(prompt, cached, generated, prefill, decode, total, miss=None):
    return ev('text', kind='round', prompt_tokens=prompt, cached_tokens=cached, generated_tokens=generated,
              prefill_seconds=prefill, decode_seconds=decode, total_seconds=total, cache_miss=miss)


class CockpitTuiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp_settings(self)

    def app(self, session):
        from App.tui.app import VernaApp
        return VernaApp(session, cli_args.Options())

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.02)
        await pilot.pause()

    async def send(self, app, pilot, text):
        done = app.turns_finished
        await pilot.press(*text)
        await pilot.press('enter')
        await self.wait_for(pilot, lambda: app.turns_finished > done)

    def script(self):
        return [ev('text', kind='context', used=9000, maximum=76800, rate=31),
                round_event(50000, 2000, 120, 160.0, 4.0, 165.0, 'tool list changed'),
                ev('text', kind='context', used=9000, maximum=76800, rate=31),
                round_event(8900, 8722, 100, 0.4, 3.2, 3.8),
                delta('ok')]

    async def test_status_bar_shows_the_last_rounds_cache_share(self):
        app = self.app(ScriptSession(self.script()))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            bar = app.screen.query_one('#statusbar').plain
            self.assertIn('ctx 9000/76800 (12%)', bar)
            self.assertIn('98% cached', bar)  # 8722 of 8900, the last round.
            self.assertIn('31 tok/s', bar)

    async def test_status_bar_without_cache_counts_shows_no_share(self):
        app = self.app(ScriptSession([round_event(900, None, 10, None, None, 1.0), delta('ok')]))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            self.assertNotIn('cached', app.screen.query_one('#statusbar').plain)

    async def test_side_panel_cost_section_shows_this_turn(self):
        session = ScriptSession(self.script())
        app = self.app(session)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            cost = app.chat.query_one('#side-cost')
            await self.wait_for(pilot, lambda: 'rounds' in text_of(cost))
            text = text_of(cost)
            self.assertIn('Cost', text)
            self.assertIn('2 rounds', text)
            self.assertIn('prefill 160.4s', text)
            self.assertIn('decode 7.2s', text)
            self.assertIn('re-read 48k: tool list changed', text)
            session.script = [round_event(9000, 8990, 20, 0.1, 1.0, 1.1), delta('ok')]
            await self.send(app, pilot, 'again')  # A new turn: only its own rounds.
            await self.wait_for(pilot, lambda: '1 round' in text_of(cost))
            self.assertNotIn('re-read', text_of(cost))

    async def test_receipt_line_closes_the_turn(self):
        from App.tui.widgets import Receipt
        app = self.app(ScriptSession(self.script()))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            await pilot.pause()
            receipts = list(app.chat.transcript.query(Receipt))
            self.assertEqual(len(receipts), 1)
            text = receipts[0].plain
            self.assertRegex(text, r'^\d+s · 2 rounds · ')
            self.assertTrue(text.endswith('98% cached'), text)

    async def test_cost_command_prints_the_conversation_round_table(self):
        from App.tui.widgets import CommandOutput
        session = ScriptSession(self.script())
        app = self.app(session)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            session.script = [round_event(9000, 8990, 20, 0.1, 1.0, 1.1), delta('ok')]
            await self.send(app, pilot, 'again')
            await pilot.press(*'/cost')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: any('Round' in w.text for w in app.chat.transcript.query(CommandOutput)))
            table = next(w.text for w in app.chat.transcript.query(CommandOutput) if 'Round' in w.text)
            lines = table.splitlines()
            header = lines[0]
            for column in ('Turn', 'Round', 'Prompt', 'Cached', 'Generated', 'Prefill', 'Decode', 'Seconds', 'Cache miss'):
                self.assertIn(column, header)
            self.assertEqual(lines[1].split()[:8], ['1', '1', '50k', '2k', '120', '160.0', '4.0', '165.0'])
            self.assertTrue(lines[1].rstrip().endswith('tool list changed'), lines[1])
            self.assertEqual(lines[2].split()[:8], ['1', '2', '8.9k', '8.7k', '100', '0.4', '3.2', '3.8'])
            self.assertEqual(lines[3].split()[:4], ['2', '1', '9k', '9k'])
            self.assertIn('3 rounds', lines[-1])
            self.assertIn('prefill 160.5s', lines[-1])
            self.assertEqual(len(session.calls), 2)  # /cost never reaches the model.

    async def test_cost_command_before_any_round(self):
        from App.tui.widgets import CommandOutput
        app = self.app(ScriptSession())
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'/cost')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.chat is not None and app.chat.is_mounted
                                and list(app.chat.transcript.query(CommandOutput)))
            text = app.chat.transcript.query(CommandOutput).last().text
            self.assertIn('No model rounds', text)

    async def test_new_conversation_clears_the_rounds(self):
        from tests.test_tui_palette import rich_session
        app = self.app(rich_session(r'C:\proj', self.script()))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            self.assertEqual(len(app.cost_rounds), 2)
            await pilot.press(*'/new')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: not app.cost_rounds)

    async def test_unknown_text_kinds_are_ignored(self):
        from App.tui.widgets import StatusNote
        app = self.app(ScriptSession([ev('text', kind='something-new', x=1), delta('ok')]))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            notes = [n.plain for n in app.chat.transcript.query(StatusNote)]
            self.assertFalse([n for n in notes if 'could not show' in n], notes)


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
