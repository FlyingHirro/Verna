"""Skills are routed per message instead of shipping the whole catalog in the system prompt.

The catalog (28 skills, ~5.7k chars) used to sit in a system-role message that
merge_system_messages folded into the system prompt, so editing any skill file
made llama.cpp re-read the whole conversation. Now a router picks at most two
skills per message (lexical `when:` phrases plus embedding similarity) and the
harness appends one user-role hint right before the request.
"""
import collections
import json
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import skill_router, skills

# The block the old _refresh_skill_catalog put in the system prompt; kept here only
# as the baseline the measurement compares against.
OLD_CATALOG_HEADER = (
    '[Available local skills; descriptions only. Call skills(action="read", name=...) to activate a '
    'relevant workflow. An active workflow stays active across messages until you call '
    'skills(action="release", name=...) or the user turns it off. Skills grant no additional permissions.] ')

# Fake encoder: one axis per topic (small talk has its own) plus a shared
# background, so unrelated texts still have a realistic, flat cosine against
# every skill instead of zero.
AXES = {'bug': 0, 'bugs': 0, 'crash': 0, 'crashes': 0, 'broken': 0, 'failure': 0,
        'test': 1, 'tests': 1, 'tdd': 1, 'mail': 2, 'email': 2, 'inbox': 2,
        'game': 3, 'games': 3, 'plan': 4, 'plans': 4, 'files': 5, 'file': 5,
        'creative': 6, 'design': 6, 'ideas': 6,
        'how': 7, 'you': 7, 'thanks': 7, 'great': 7, 'joke': 7, 'friend': 7, 'today': 7}


def fake_vector(text):
    vector = [0.1] * 8
    for word in re.findall(r'[a-z]+', text.lower()):
        if word in AXES:
            vector[AXES[word]] += 1
    return vector


class CountingEmbed:
    """Deterministic fake embedding function that records every text it encodes."""

    def __init__(self):
        self.calls = collections.Counter()
        self.queries = []

    def __call__(self, text, query=False):
        if query:
            self.queries.append(text)
        else:
            self.calls[text] += 1
        return fake_vector(text)


def entry(name, description, when=()):
    return {'name': name, 'description': description, 'when': list(when)}


CATALOG = [
    entry('systematic-debugging', 'Use when you hit a bug, crash or test failure, before proposing fixes'),
    entry('test-driven-development', 'Use when implementing a feature: write the failing test first (tdd)'),
    entry('check-mail', 'Read and triage the email inbox', when=['gmail', 'caixa de entrada']),
    entry('threejs-game-director', 'Build browser 3D games with Three.js', when=['three.js game']),
    entry('writing-plans', 'Use when you have a spec and need an implementation plan before coding'),
    entry('brainstorming', 'Use before creative work to explore intent and design'),
]


class RouterState(unittest.TestCase):
    """Every test gets an empty vector cache in its own folder and no backoff."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache_path = Path(folder.name) / 'skill-vectors.json'
        patcher = patch.object(skill_router, 'CACHE_PATH', self.cache_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        skill_router.reset()
        self.addCleanup(skill_router.reset)

    def names(self, routed):
        return [name for name, _ in routed]


class LexicalAndSemanticRouting(RouterState):
    def test_when_phrase_routes_without_embeddings(self):
        routed = skill_router.route('confere minha caixa de entrada por favor', CATALOG, embed=lambda t, query=False: None)
        self.assertEqual(self.names(routed), ['check-mail'])
        self.assertGreaterEqual(routed[0][1], skill_router.THRESHOLD)
        self.assertTrue(all(isinstance(score, float) for _, score in routed))

    def test_embedding_routes_a_skill_that_has_no_when_phrases(self):
        embed = CountingEmbed()
        routed = skill_router.route('the app crashes on startup and I cannot find the bug', CATALOG, embed=embed)
        self.assertEqual(self.names(routed)[0], 'systematic-debugging')
        self.assertLessEqual(len(routed), skill_router.MAX_ROUTED)
        # Without embeddings the same message has no lexical evidence at all.
        self.assertEqual(skill_router.route('the app crashes on startup and I cannot find the bug', CATALOG,
                                            embed=lambda t, query=False: None), [])

    def test_lexical_and_semantic_agreement_ranks_first_and_at_most_two_are_returned(self):
        catalog = CATALOG + [entry('mail-filters', 'Organise email inbox filters', when=['gmail']),
                             entry('mail-replies', 'Draft email replies from the inbox', when=['gmail'])]
        routed = skill_router.route('check my gmail caixa de entrada and answer the email about the plan',
                                    catalog, embed=CountingEmbed())
        self.assertEqual(len(routed), skill_router.MAX_ROUTED)
        self.assertEqual(self.names(routed)[0], 'check-mail')  # two when phrases plus similarity
        self.assertEqual(routed, sorted(routed, key=lambda item: -item[1]))

    def test_casual_messages_route_nothing(self):
        catalog = CATALOG + [entry('file-cleanup', 'Use when organising many files in a folder')]
        for text in ('how are you', 'list the files', 'thanks, that was great', 'ok', 'bom dia!',
                     'how are you doing today my friend', 'tell me a joke about cats please'):
            for embed in (None, CountingEmbed()):
                with self.subTest(text=text, embed=bool(embed)):
                    self.assertEqual(skill_router.route(text, catalog, embed=embed or (lambda t, query=False: None)), [])

    def test_commands_code_and_excluded_skills_are_not_routed(self):
        embed = CountingEmbed()
        self.assertEqual(skill_router.route('/skill check-mail gmail', CATALOG, embed=embed), [])
        self.assertEqual(skill_router.route('rename `gmail` in ```\ncaixa de entrada\n```', CATALOG, embed=embed), [])
        self.assertEqual(skill_router.route('look at my gmail', CATALOG, exclude={'check-mail'}, embed=embed), [])
        self.assertEqual(skill_router.route('', CATALOG, embed=embed), [])
        self.assertEqual(skill_router.route('look at my gmail', [], embed=embed), [])

    def test_reads_when_phrases_from_skill_files_for_a_name_only_catalog(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(skills, 'SKILLS_DIR', Path(folder)):
            (Path(folder) / 'check-mail.md').write_text(
                '---\ndescription: Read the inbox\nwhen: gmail, caixa de entrada\n---\nMAIL', encoding='utf-8')
            routed = skill_router.route('abre o gmail', skills.catalog(), embed=lambda t, query=False: None)
        self.assertEqual(self.names(routed), ['check-mail'])


class EmbeddingFallback(RouterState):
    TEXT = 'look at my gmail and fix the crash bug in the app'

    def test_embed_that_raises_falls_back_to_lexical(self):
        def broken(text, query=False):
            raise ConnectionError('encoder offline')
        self.assertEqual(self.names(skill_router.route(self.TEXT, CATALOG, embed=broken)), ['check-mail'])

    def test_invalid_vectors_fall_back_to_lexical(self):
        for bad in ([], [float('nan')] * 6, 'vector', [1.0, 2.0]):  # the last one has the wrong size
            with self.subTest(bad=bad):
                skill_router.reset()
                calls = iter([fake_vector(self.TEXT)] + [bad] * 20)
                routed = skill_router.route(self.TEXT, CATALOG, embed=lambda t, query=False: next(calls))
                self.assertEqual(self.names(routed), ['check-mail'])

    def test_slow_embed_times_out_then_the_background_result_is_reused(self):
        release = threading.Event()
        embed = CountingEmbed()

        def slow(text, query=False):
            release.wait(5)
            return embed(text, query)
        self.addCleanup(release.set)
        started = time.monotonic()
        routed = skill_router.route(self.TEXT, CATALOG, embed=slow, timeout=0.2)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(self.names(routed), ['check-mail'])  # lexical only
        # While that encoder call is still running, a new message neither waits nor starts another.
        started = time.monotonic()
        self.assertEqual(self.names(skill_router.route(self.TEXT, CATALOG, embed=slow, timeout=0.2)), ['check-mail'])
        self.assertLess(time.monotonic() - started, 0.15)
        release.set()
        self.assertTrue(skill_router.wait_idle(5))
        # The worker finished in the background and filled the cache; the warm encoder is used again.
        self.assertEqual(sum(embed.calls.values()), len(CATALOG))
        routed = skill_router.route(self.TEXT, CATALOG, embed=slow, timeout=2)
        self.assertEqual(set(self.names(routed)), {'check-mail', 'systematic-debugging'})
        self.assertEqual(sum(embed.calls.values()), len(CATALOG))

    def test_encoder_that_stays_slow_is_skipped_for_a_while(self):
        def always_slow(text, query=False):
            time.sleep(0.3)
            return fake_vector(text)
        skill_router.route(self.TEXT, CATALOG, embed=always_slow, timeout=0.05)
        self.assertTrue(skill_router.wait_idle(15))
        started = time.monotonic()
        self.assertEqual(self.names(skill_router.route(self.TEXT, CATALOG, embed=always_slow, timeout=0.05)),
                         ['check-mail'])
        self.assertLess(time.monotonic() - started, 0.04)

    def test_default_embed_never_opens_a_client_without_a_configured_encoder(self):
        from tools import memory
        with patch('tools.llamacpp_backend.factory.configuration', return_value={}), \
                patch.object(memory, '_embed', side_effect=AssertionError('client opened')):
            self.assertIsNone(skill_router.local_embed('anything', query=True))
            self.assertEqual(self.names(skill_router.route(self.TEXT, CATALOG)), ['check-mail'])
        with patch('tools.llamacpp_backend.factory.configuration', return_value={'embedding': {'alias': 'enc'}}), \
                patch.object(memory, '_embed', return_value=[0.5, 0.5]) as encode:
            self.assertEqual(skill_router.local_embed('text', query=True), [0.5, 0.5])
        encode.assert_called_once_with('text', query=True)


class VectorCache(RouterState):
    TEXT = 'the app crashes on startup and I cannot find the bug'

    def test_each_skill_is_embedded_once_across_routes_and_restarts(self):
        embed = CountingEmbed()
        first = skill_router.route(self.TEXT, CATALOG, embed=embed, encoder='enc-a')
        second = skill_router.route('please write the failing test first for this feature', CATALOG,
                                    embed=embed, encoder='enc-a')
        self.assertEqual(self.names(first)[0], 'systematic-debugging')
        self.assertEqual(self.names(second)[0], 'test-driven-development')
        self.assertEqual(len(embed.calls), len(CATALOG))
        self.assertEqual(set(embed.calls.values()), {1})
        self.assertEqual(len(embed.queries), 2)  # the message itself is embedded every time
        self.assertTrue(self.cache_path.is_file())
        # A restart reads the vectors back from DATA_DIR instead of re-embedding.
        skill_router.reset()
        skill_router.route(self.TEXT, CATALOG, embed=embed, encoder='enc-a')
        self.assertEqual(set(embed.calls.values()), {1})
        # Editing one skill re-embeds only that skill; switching encoders re-embeds everything.
        edited = [dict(item) for item in CATALOG]
        edited[0]['description'] += ' and flaky behaviour'
        skill_router.route(self.TEXT, edited, embed=embed, encoder='enc-a')
        self.assertEqual(sum(embed.calls.values()), len(CATALOG) + 1)
        skill_router.route(self.TEXT, edited, embed=embed, encoder='enc-b')
        self.assertEqual(sum(embed.calls.values()), 2 * len(CATALOG) + 1)

    def test_unreadable_cache_file_is_ignored(self):
        self.cache_path.write_text('{not json', encoding='utf-8')
        embed = CountingEmbed()
        self.assertEqual(self.names(skill_router.route(self.TEXT, CATALOG, embed=embed))[0], 'systematic-debugging')
        self.assertEqual(len(json.loads(self.cache_path.read_text(encoding='utf-8'))['entries']), len(CATALOG))


class CoreRouting(RouterState):
    """The harness side: one user-role line right before the request, never the system prompt."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for patcher in (patch.object(skills, 'SKILLS_DIR', self.root),
                        patch.object(skill_router, 'local_embed', CountingEmbed())):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write('systematic-debugging', 'Use when you hit a bug, crash or test failure, before proposing fixes')
        self.write('check-mail', 'Read and triage the email inbox', when='gmail, caixa de entrada')
        self.write('auto-mail', 'Auto mail workflow', when='auto inbox now', auto=True, body='AUTO_MARKER')
        self.write('writing-plans', 'Use when you have a spec and need an implementation plan before coding')
        self.write('brainstorming', 'Use before creative work to explore intent and design')

    def write(self, name, description, when='', auto=False, body='BODY'):
        front = f'description: {description}\n' + (f'when: {when}\n' if when else '') + ('auto: true\n' if auto else '')
        (self.root / f'{name}.md').write_text(f'---\n{front}---\n{body}', encoding='utf-8')

    def turn(self, core, text):
        """Run one chat turn and return the wire messages of its first request."""
        from App.harness import merge_system_messages
        from App.prompt_context import messages_for_request
        sent = []

        def respond(payload, timeout):
            sent.append(merge_system_messages(messages_for_request(payload['messages'], core._mensagem_tarefa)))
            return {'message': {'role': 'assistant', 'content': 'Done'}}
        with patch.object(core, '_consultar_com_recuperacao', side_effect=respond):
            core.enviar_mensagem(text)
        return sent[0]

    def test_routed_line_is_user_role_right_before_the_request(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False)
        wire = self.turn(core, 'the app crashes on startup and I cannot find the bug')
        request = next(i for i, m in enumerate(wire) if m.get('content') == 'the app crashes on startup and I cannot find the bug')
        note = wire[request - 1]
        self.assertEqual(note['role'], 'user')
        self.assertTrue(note['content'].startswith('[Runtime: a skill may fit this request: systematic-debugging'))
        self.assertIn('"Use when you hit a bug', note['content'])
        self.assertIn('skills(action="read", name="systematic-debugging")', note['content'])
        self.assertNotIn('systematic-debugging', wire[0]['content'])
        self.assertEqual(sum(bool(m.get('_skill_route')) for m in core.historico), 1)
        self.assertEqual(core._active_skills, {})  # a hint, not an activation

    def test_two_routed_skills_share_one_line(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False)
        wire = self.turn(core, 'check my gmail and fix the crash bug in the mail app')
        notes = [m for m in wire if m.get('content', '').startswith('[Runtime:')]
        self.assertEqual(len(notes), 1)
        self.assertIn('check-mail', notes[0]['content'])
        self.assertIn('systematic-debugging', notes[0]['content'])

    def test_nothing_is_added_when_nothing_routes_or_a_skill_is_activated(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False)
        for text in ('how are you', 'list the files', '@brainstorming the app crashes and I cannot find the bug',
                     '/skill writing-plans the app crashes and I cannot find the bug'):
            with self.subTest(text=text):
                before = len(core.historico)
                self.turn(core, text)
                self.assertFalse(any(m.get('_skill_route') or m.get('content', '').startswith('[Runtime:')
                                     for m in core.historico[before:]))
        # An auto skill still activates on its when-match, and then nothing is routed.
        fresh = VernaCore(None, persistir=False)
        self.turn(fresh, 'please auto inbox now')
        self.assertEqual(list(fresh._active_skills), ['auto-mail'])
        self.assertIn('AUTO_MARKER', json.dumps(fresh.historico))
        self.assertFalse(any(m.get('_skill_route') for m in fresh.historico))

    def test_active_skill_is_not_routed_again(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False)
        self.turn(core, '/skill systematic-debugging start')
        self.turn(core, 'the app crashes on startup and I cannot find the bug')
        self.assertFalse(any(m.get('_skill_route') for m in core.historico))

    def test_router_failure_never_blocks_the_message(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False)
        with patch.object(skill_router, 'route', side_effect=RuntimeError('boom')):
            self.turn(core, 'the app crashes on startup and I cannot find the bug')
        self.assertFalse(any(m.get('_skill_route') for m in core.historico))

    def test_earlier_lines_stay_put_and_the_latest_survives_pruning(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('the app crashes on startup and I cannot find the bug')
        first = next(m for m in core.historico if m.get('_skill_route'))
        core._preparar_toolkit('check my gmail caixa de entrada')
        self.assertIs(next(m for m in core.historico if m.get('_skill_route')), first)  # append-only
        latest = core._route_note
        self.assertIsNot(latest, first)
        core.historico.append({'role': 'user', 'content': 'old ' * 15000})
        core.historico.append({'role': 'user', 'content': 'current request'})
        core._mensagem_tarefa = core.historico[-1]
        core._podar_historico()
        self.assertTrue(any(m is latest for m in core.historico))
        core._preparar_toolkit('how are you')
        self.assertIsNone(core._route_note)


class SystemPromptMeasurements(RouterState):
    def first_request(self, text='how are you'):
        from App.verna_core import VernaCore
        from App.harness import merge_system_messages
        from App.prompt_context import messages_for_request
        core = VernaCore(None, persistir=False)
        sent = []

        def respond(payload, timeout):
            sent.append(merge_system_messages(messages_for_request(payload['messages'], core._mensagem_tarefa)))
            return {'message': {'role': 'assistant', 'content': 'Done'}}
        with patch.object(core, '_consultar_com_recuperacao', side_effect=respond):
            core.enviar_mensagem(text)
        return core, sent[0]

    def test_catalog_left_the_system_prompt_and_it_shrank_by_over_4000_chars(self):
        catalog = skills.catalog()  # the real application skills
        self.assertGreaterEqual(len(catalog['skills']), 20)
        with patch.object(skill_router, 'local_embed', CountingEmbed()):
            _, wire = self.first_request()
        system = wire[0]['content']
        self.assertEqual(wire[0]['role'], 'system')
        self.assertEqual(sum(m['role'] == 'system' for m in wire), 1)
        for item in catalog['skills']:
            with self.subTest(skill=item['name']):
                self.assertNotIn(item['description'], system)
        self.assertNotIn('Available local skills', json.dumps(wire))
        # What the same prompt carried before: the catalog block merged in after the system text.
        old_system = system + '\n\n' + OLD_CATALOG_HEADER + json.dumps(catalog, ensure_ascii=False)
        self.assertGreaterEqual(len(old_system) - len(system), 4000)

    def test_editing_skill_files_leaves_the_first_request_system_message_byte_identical(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(skills, 'SKILLS_DIR', Path(folder)), \
                patch.object(skill_router, 'local_embed', CountingEmbed()):
            path = Path(folder) / 'check-mail.md'
            path.write_text('---\ndescription: Read the inbox\nwhen: gmail\n---\nMAIL', encoding='utf-8')
            core, before = self.first_request('look at my gmail')
            path.write_text('---\ndescription: Read and answer the whole inbox\nwhen: gmail, email\n---\nMAIL v2',
                            encoding='utf-8')
            (Path(folder) / 'added.md').write_text('---\ndescription: Added later\n---\nNEW', encoding='utf-8')
            _, after = self.first_request('look at my gmail')
            self.assertEqual(after[0]['content'].encode('utf-8'), before[0]['content'].encode('utf-8'))
            # The ongoing conversation keeps its system message too.
            from App.harness import merge_system_messages
            core._preparar_toolkit('look at my gmail again')
            self.assertEqual(merge_system_messages(core.historico)[0]['content'], before[0]['content'])


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
