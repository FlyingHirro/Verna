"""Deterministic, cancellable repository searches with resumable result pages."""
from collections import deque
import fnmatch
from functools import lru_cache
import json
import os
from pathlib import Path
import time

import regex

from tools import execution_control

IGNORED_DIRECTORIES = frozenset({'.git', '.hg', '.svn', '.venv', 'venv', 'node_modules',
                                '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache',
                                # Build output and tool caches: large, generated, and they
                                # used up the 20,000-file / 15 s budget before the source.
                                '.tox', '.nox', '.next', '.nuxt', '.svelte-kit', '.parcel-cache',
                                '.gradle', '.vs', '.idea', '.cache', 'site-packages', 'dist', 'build',
                                'target', 'obj', 'coverage', 'htmlcov'})
# A folder that marks itself as an environment or cache is skipped whatever its name.
_IGNORE_MARKERS = ('pyvenv.cfg', 'CACHEDIR.TAG')


def _ignored(base, name, args):
    if args.get('include_ignored'):
        return False
    if name in IGNORED_DIRECTORIES:
        return True
    return any(os.path.isfile(os.path.join(base, name, marker)) for marker in _IGNORE_MARKERS)
MAX_FILE_BYTES = 5_000_000
MAX_SCAN_FILES = 20_000
MAX_OUTPUT_CHARS = 32_000


def _integer(args, name, default, minimum, maximum):
    value = args.get(name, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{name} must be an integer from {minimum} to {maximum}')
    return value


def _matches(name, relative, pattern):
    pattern = pattern.replace('\\', '/')
    if '/' not in pattern:
        # A basename glob such as *.py searches every visited directory.
        return fnmatch.fnmatch(name, pattern)
    parts, patterns = relative.split('/'), pattern.split('/')

    @lru_cache(maxsize=None)
    def match(part, segment):
        if segment == len(patterns):
            return part == len(parts)
        if patterns[segment] == '**':
            return match(part, segment + 1) or (part < len(parts) and match(part + 1, segment))
        return (part < len(parts) and fnmatch.fnmatch(parts[part], patterns[segment])
                and match(part + 1, segment + 1))

    # Unlike fnmatch over a whole path, ordinary * and ? cannot cross /.
    # A complete ** segment consumes zero or more directory segments.
    return match(0, 0)


def _time_limit(state):
    if time.monotonic() >= state['deadline']:
        state['reason'] = 'Search time limit reached; narrow path or pattern.'
        return True
    return False


def _paths(root, args, errors, state):
    if root.is_file():
        yield root
        return
    pattern = args.get('pattern', '*')
    if not isinstance(pattern, str) or not pattern:
        raise ValueError('pattern must be a nonempty glob string')
    def onerror(error):
        if len(errors) < 10:
            errors.append(str(error))
    for base, dirs, files in os.walk(root, followlinks=False, onerror=onerror):
        execution_control.check()
        if _time_limit(state):
            return
        dirs[:] = sorted((d for d in dirs if not _ignored(base, d, args)
                           and not os.path.islink(os.path.join(base, d))
                           and not getattr(os.path, 'isjunction', lambda _: False)(os.path.join(base, d))),
                          key=lambda name: (name.casefold(), name))
        for name in sorted(files, key=lambda name: (name.casefold(), name)):
            execution_control.check()
            if _time_limit(state):
                return
            path = Path(base, name)
            if _matches(name, path.relative_to(root).as_posix(), pattern):
                yield path
        if not args.get('recursive', True):
            break


def _grep(path, matcher, args, state):
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError('file exceeds 5 MB search limit')
    context = _integer(args, 'context_lines', 0, 0, 3)
    previous, pending = deque(maxlen=context), []
    with path.open('rb') as probe:
        if b'\x00' in probe.read(8192):
            raise ValueError('binary file')
    # Stream lines; even a single enormous line is bounded by the file-size cap.
    # Undecodable bytes (a cp1252 source file) no longer drop the whole file
    # from the search: they read as U+FFFD and the rest still matches.
    with path.open(encoding=args.get('encoding', 'utf-8-sig'), errors='replace') as source:
        for number, line in enumerate(source, 1):
            execution_control.check()
            if _time_limit(state):
                return
            if '\x00' in line:
                raise ValueError('binary file')
            text = line.rstrip('\r\n')
            for item in pending:
                if number <= item['line'] + context:
                    item['after'].append({'line': number, 'text': text[:500]})
            while pending and number >= pending[0]['line'] + context:
                yield pending.pop(0)
            if matcher.search(line, timeout=.05):
                if args.get('files_only'):
                    yield str(path)
                    return
                item = {'path': str(path), 'line': number, 'text': text[:2000]}
                if context:
                    item.update(before=list(previous), after=[])
                    pending.append(item)
                else:
                    yield item
            previous.append({'line': number, 'text': text[:500]})
        yield from pending


def search(path, args):
    root = Path(path)
    if not root.exists():
        raise FileNotFoundError(root)
    limit = _integer(args, 'limit', 100, 1, 1000)
    offset = _integer(args, 'offset', 0, 0, 1_000_000)
    _integer(args, 'context_lines', 0, 0, 3)
    matcher = None
    if args['action'] == 'grep':
        expression = args.get('regex')
        if not isinstance(expression, str) or not expression:
            raise ValueError('regex must be a nonempty search string')
        if args.get('literal'):
            expression = regex.escape(expression)
        matcher = regex.compile(expression, regex.IGNORECASE if args.get('ignore_case') else 0)
    entries, errors = [], []
    scanned = skipped = matched = output_chars = 0
    more = incomplete = False
    reason = None
    started = time.monotonic()
    state = {'deadline': started + 15, 'reason': None}
    for filename in _paths(root, args, errors, state):
        execution_control.check()
        if scanned >= MAX_SCAN_FILES or time.monotonic() - started > 15:
            incomplete, reason = True, 'Search scan limit reached; narrow path or pattern.'
            break
        scanned += 1
        candidates = [str(filename)] if matcher is None else _grep(filename, matcher, args, state)
        try:
            for entry in candidates:
                execution_control.check()
                if time.monotonic() - started > 15:
                    incomplete, reason = True, 'Search time limit reached; narrow path or pattern.'
                    break
                matched += 1
                if matched <= offset:
                    continue
                size = len(json.dumps(entry, ensure_ascii=False))
                if len(entries) >= limit or (entries and output_chars + size > MAX_OUTPUT_CHARS):
                    more = True
                    break
                entries.append(entry)
                output_chars += size
        except (OSError, UnicodeError, ValueError, TimeoutError) as error:
            skipped += 1
            if len(errors) < 10:
                errors.append({'path': str(filename), 'reason': str(error)})
        if more or incomplete or state['reason']:
            break
    if state['reason']:
        incomplete, reason = True, state['reason']
    execution_control.check()
    return {'entries': entries, 'offset': offset,
            'next_offset': offset + len(entries) if more else None,
            'truncated': more or incomplete, 'scan_incomplete': incomplete,
            'scanned_files': scanned, 'skipped': skipped, 'errors': errors,
            'ignored_directories': [] if args.get('include_ignored') else sorted(IGNORED_DIRECTORIES),
            'continuation': ('Repeat the same search with offset=next_offset. Results assume files have not changed.'
                             if more else reason)}
