"""General file operations, explicit edits and bounded recursive search."""
import csv
import os
import shutil
import math
from tools.toolkit_support import schema, prop, result, path_arg
from tools.directory_listing import list_directory
from tools.text_reader import READ_PROPERTIES, read_text_page
from tools.file_editing import MAX_EDIT_BYTES, EditConflict, edit_text, write_text, revision
from tools.repository_search import search
from tools import tool_result, write_file

MAX_READ_FILES_SCHEMA = 20

SCHEMA = schema("file_ops", "Read/write/append/edit/move/rename/delete files; mkdir, list, paginated recursive glob/grep and CSV. Edit by find text, by lines (after a numbered read) or by Python symbol; atomic batches, stale-read guards and dry-run diffs. Search skips dependency/cache folders by default. Verna source, skills and native tools may be edited within the user's request; restart after native changes. Deletion always requires confirmation; other mutations require it outside the active project folder and for Verna's own source. Manage generated tools with the create-tool skill. No overwrite unless overwrite=true.", {
    "action": prop(enum=["read", "write", "append", "edit", "move", "rename", "delete", "mkdir", "list", "glob", "grep", "csv"]),
    "path": prop(), "destination": prop(),
    "lf_lines": prop("array", items=prop(), description="Rarely needed: write/append one LF after each item, for an exact LF line contract. Use text for ordinary files (quoting every line costs tokens)."),
    "text": prop(description=r"Write/append the decoded JSON string as text (up to 10 MB). In JSON arguments, \n adds a real LF byte (0A); \\n writes the two characters backslash and n. Include a final line break when requested."),
    "find": prop(description="Edit only: source text to replace, copied exactly from a read. A unique near-copy (curly quotes, trailing spaces, shifted indentation, pasted line numbers) still matches and is reported. For searching use action=grep with regex instead."), "replacement": prop(),
    "expected_count": prop("integer", minimum=1, description="For edit: required literal match count; default 1. For a batch this is the default per entry; an entry's expected_count overrides it."),
    "lines": prop("array", items={"type": "integer", "minimum": 0}, minItems=2, maxItems=2,
                  description="Edit: [first, last] 1-based lines to replace; needs expected_revision. [n, n-1] inserts before n."),
    "symbol": prop(description="Edit .py: def/class name, e.g. Cls.method; replacement is the whole new definition."),
    "edits": prop("array", description="Edit: 1..100 entries, all or nothing. find entries apply in order; lines/symbol entries use line numbers as read. Do not mix the kinds.", minItems=1, maxItems=100,
                  items={"type": "object", "properties": {"find": prop(minLength=1), "replacement": prop(),
                         "expected_count": prop("integer", minimum=1),
                         "lines": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 2, "maxItems": 2},
                         "symbol": prop(minLength=1)}, "required": ["replacement"], "additionalProperties": False}),
    "expected_sha256": prop(description="Rarely needed: the full SHA-256 of the file's bytes. Reads do not show it; use expected_revision, or omit both (edits are already checked against your last read).", pattern="^[0-9a-fA-F]{64}$"),
    "expected_revision": prop(description="Edit/write/append: the short revision from your latest read or edit of this file; rejects stale content. Required with lines.", pattern="^r[0-9a-f]{10}$"),
    "dry_run": prop("boolean", description="For edit: validate every edit and return a diff without changing the file."),
    "overwrite": prop("boolean"), "recursive": prop("boolean"),
    "pattern": prop(description="File-name glob filter, e.g. **/*.py; default *. The content query for grep goes in regex."),
    "regex": prop(description="Required for grep: search expression as a STRING, e.g. regex='Launch codename:'. Never a boolean. Use literal=true to search exact text."),
    "literal": prop("boolean", description="Grep: treat regex as literal text."),
    "ignore_case": prop("boolean", description="Grep: case-insensitive matching."),
    "files_only": prop("boolean", description="Grep: return matching file paths once each."),
    "context_lines": prop("integer", minimum=0, maximum=3, description="Grep: surrounding lines per match, default 0."),
    "include_ignored": prop("boolean", description="Search: include .git, node_modules, virtual environments and cache folders; default false."),
    "limit": prop("integer", description="List default 50/max 200; glob/grep default 100/max 1000; CSV max 10000."),
    **READ_PROPERTIES,
    "paths": prop("array", items=prop(), minItems=1, maxItems=MAX_READ_FILES_SCHEMA,
                  description="Read only: several files in ONE call (one model round instead of one per file), relative to path "
                              "(use path='.' for the project). Globs work, e.g. ['shop/*.py', 'tests/test_shop.py']. "
                              "Up to 20 files share one character budget; each returns its own text and revision."),
    "files": prop("array", minItems=1, maxItems=20,
                  description="Write/edit several files in ONE call (one model round instead of one per file), relative to "
                              "path (use path='.'). Each entry: {path, text} to write, or {path, find, replacement} / "
                              "{path, edits} to edit. Applied in order; each file is checked and reported on its own.",
                  items={"type": "object", "properties": {
                      "path": prop(minLength=1), "text": prop(), "find": prop(minLength=1), "replacement": prop(),
                      "edits": {"type": "array", "minItems": 1, "maxItems": 100, "items": {"type": "object"}},
                      "overwrite": prop("boolean"), "expected_revision": prop(pattern="^r[0-9a-f]{10}$"),
                      "encoding": prop()}, "required": ["path"], "additionalProperties": False}),
    "offset": prop("integer", minimum=0, description="List/search entry offset, or read character offset; use returned next_offset."),
    "column": prop(description="CSV filter column"), "equals": prop(), "delimiter": prop(description="CSV delimiter; default comma"),
}, ["action", "path"])

# Keep root properties for native renderers; the alternatives also let JSON
# constrained decoding enforce the arguments required by each operation.
SCHEMA['function']['parameters']['anyOf'] = [
    {'properties': {'action': {'enum': ['write', 'append']}},
     # overwrite=true alone confirms a refused write with its kept content (see VernaCore).
     'anyOf': [{'required': ['text']}, {'required': ['lf_lines']}, {'required': ['files']},
               {'properties': {'overwrite': {'const': True}}, 'required': ['overwrite']}]},
    {'properties': {'action': {'enum': ['edit']}}, 'anyOf': [
        {'required': ['find', 'replacement']}, {'required': ['lines', 'replacement', 'expected_revision']},
        {'required': ['symbol', 'replacement']}, {'required': ['edits']}, {'required': ['files']}]},
    {'properties': {'action': {'enum': ['move', 'rename']}}, 'required': ['destination']},
    {'properties': {'action': {'enum': ['grep']}}, 'required': ['regex']},
    {'properties': {'action': {'enum': ['read', 'delete', 'mkdir', 'list', 'glob', 'csv']}}},
]


MAX_READ_FILES = 20
_GLOB_CHARS = set('*?[')


def _read_one(path, args):
    """One file's page plus its revision guard and line-ending report.

    Only what the model needs: the text, where to continue, and the short revision an
    edit can cite. Hashes, byte counts and default-valued fields are left out: on a slow
    local model every token of a tool result is re-read on the following rounds.
    """
    before = path.stat()
    page = read_text_page(path, args)
    if before.st_size <= MAX_EDIT_BYTES:
        raw = path.read_bytes()
        after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) == (after.st_size, after.st_mtime_ns, after.st_ino):
            page['revision'] = revision(path, raw)
            crlf = raw.count(b'\r\n')
            if crlf:
                lf = raw.count(b'\n') - crlf
                page['line_endings'] = ('CRLF' if not lf else f'mixed ({crlf} CRLF, {lf} LF)') + ' (shown and edited as \\n)'
        else:
            page['changed_during_read'] = True
            page['continuation'] = 'File changed during this read; reread before editing.'
    return _lean(page)


def _lean(page):
    """Drop fields whose value is the default (offset 0, not truncated, no continuation)."""
    page = {key: value for key, value in page.items()
            if not (key == 'offset' and value == 0) and value is not None and value is not False
            and key != 'size_bytes'}
    if page.get('truncated'):
        page['continuation'] = page.get('continuation') or f"more: read again with offset={page.get('next_offset')}"
    return page


def expand_read_paths(base, entries):
    """(files, omitted) for a multi-read: entries relative to base, globs expanded.

    Globs match files only, sorted, skipping dependency/cache folders like search
    does. Duplicates collapse; at most MAX_READ_FILES are returned in order.
    """
    from pathlib import Path
    from tools.repository_search import IGNORED_DIRECTORIES
    base = Path(base)
    found = []
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            continue
        candidate = Path(entry).expanduser()
        if _GLOB_CHARS & set(entry):
            anchor = Path(candidate.anchor) if candidate.is_absolute() else base
            pattern = str(candidate.relative_to(candidate.anchor)) if candidate.is_absolute() else entry
            matches = sorted(p for p in anchor.glob(pattern) if p.is_file()
                             and not any(part in IGNORED_DIRECTORIES for part in p.relative_to(anchor).parts[:-1]))
            found.extend(matches)
        else:
            found.append(candidate if candidate.is_absolute() else base / candidate)
    unique, seen = [], set()
    for item in found:
        key = os.path.normcase(os.path.abspath(item))
        if key not in seen:
            seen.add(key)
            unique.append(Path(os.path.abspath(item)))
    return unique[:MAX_READ_FILES], unique[MAX_READ_FILES:]


def read_many(base, args):
    """Several files in one call under one character budget, shared fairly.

    Every file first gets an equal share; what small files leave unused goes to
    the truncated ones in order. Each file keeps its own revision, truncation and
    next_offset, and a missing or unreadable file reports its own error.
    """
    from tools.text_reader import MAX_CHARS
    files, omitted = expand_read_paths(base, args['paths'])
    if not files:
        raise ValueError('paths matched no files')
    budget = min(MAX_CHARS, int(args.get('max_chars', MAX_CHARS)))
    options = {k: v for k, v in args.items() if k in ('encoding', 'numbered')}
    pages, sizes = [], []
    share = max(1, budget // len(files))
    for file in files:
        try:
            page = _read_one(file, {**options, 'max_chars': share})
        except (OSError, ValueError, UnicodeError) as exc:
            page = {'path': str(file), 'error': f'{type(exc).__name__}: {exc}'}
        pages.append(page)
        sizes.append(len(page.get('text', '')))
    # Unused budget is split evenly among the truncated files; a file that ends
    # before using its extra hands the rest to the ones after it.
    spare = budget - sum(sizes)
    truncated = [i for i, page in enumerate(pages) if page.get('truncated')]
    for position, index in enumerate(truncated):
        if spare <= 0:
            break
        extra = spare // (len(truncated) - position)
        grown = _read_one(files[index], {**options, 'max_chars': sizes[index] + extra})
        spare -= len(grown['text']) - sizes[index]
        pages[index] = grown
    report = {'files': pages}
    if omitted:
        report['omitted'] = [str(p) for p in omitted]
    if any(p.get('truncated') for p in pages):
        report['continuation'] = 'For a truncated file, read it again with path=<that file> and offset=its next_offset.'
    return report


def run(args):
    action, path = args["action"], path_arg(args)
    if action in {"write", "append", "edit", "move", "rename", "delete", "mkdir"}:
        managed = write_file._dentro_de_tools_geradas(path)
        if action in {"move", "rename", "delete"}:
            # Moving/deleting a parent would mutate generated tools indirectly.
            target = os.path.normcase(os.path.realpath(path))
            generated = os.path.normcase(os.path.realpath(write_file.PASTA_TOOLS_GERADAS))
            try:
                managed = managed or os.path.commonpath([target, generated]) == target
            except ValueError:
                pass  # Different drives cannot contain one another.
        if action in {"move", "rename"}:
            managed = managed or write_file._dentro_de_tools_geradas(path_arg(args, "destination"))
        if managed:
            return ("Blocked: tools/generated is managed by the create-tool skill. Direct mutations "
                    "bypass validation and leave the live registry stale. Load the create-tool skill and use its script "
                    "with acao='criar' or acao='atualizar' for generated tools.")
    encoding = args.get("encoding", "utf-8-sig")
    limit = max(1, min(10000, int(args.get("limit", 100))))
    if "paths" in args and action != "read":
        raise ValueError("paths is only for action=read; use path for other actions")
    if action == "read" and "paths" in args:
        return result(read_many(path, args))
    if action == "read":
        if path.is_dir():
            # Opening a folder raises "Permission denied" on Windows; list it instead of a wasted round.
            listing = tool_result.normalize(list_directory(path, args))
            data = listing['data'] if isinstance(listing['data'], dict) else {'listing': listing['data']}
            return result({**data, 'note': f'{path} is a folder, so it was listed; read a file inside it.'})
        return result(_read_one(path, args))
    if action in {"write", "append"}:
        return result(write_text(path, args, append=action == "append"))
    if action == "edit":
        try:
            return result(edit_text(path, args))
        except EditConflict as conflict:
            return result({'status': 'conflict', **conflict.details})
    if action in {"move", "rename"}:
        destination = path_arg(args, "destination")
        if destination.exists():
            raise ValueError("destination exists; choose a new path")
        if path.is_dir() and (destination == path or path in destination.parents):
            raise ValueError("cannot move directory inside itself")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(destination))
        return result({"path": str(destination)})
    if action == "delete":
        resolved = path.resolve()
        if resolved == resolved.parent or resolved == resolved.home() or resolved == resolved.cwd():
            raise ValueError("refusing deletion of root, home or current working directory")
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            if args.get("recursive"):
                shutil.rmtree(path)
            else:
                path.rmdir()
        else:
            path.unlink()
        return result({"deleted": str(path)})
    if action == "mkdir":
        path.mkdir(parents=True, exist_ok=True)
        return result({"path": str(path)})
    if action == "list":
        return list_directory(path, args)
    if action in {"glob", "grep"}:
        return result(search(path, args))
    if action == "csv":
        rows, numeric, total, matched = [], {}, 0, 0
        with path.open(encoding=encoding, newline="") as f:
            reader = csv.DictReader(f, delimiter=args.get("delimiter", ","))
            columns = reader.fieldnames or []
            if args.get("column") and args["column"] not in columns:
                raise ValueError("unknown filter column")
            for row in reader:
                total += 1
                if total > 1_000_000:
                    raise ValueError("CSV limited to 1 million rows")
                if args.get("column") and row.get(args["column"]) != str(args.get("equals", "")):
                    continue
                matched += 1
                if len(rows) < limit:
                    rows.append(row)
                for key, value in row.items():
                    try:
                        number = float(value)
                        if not math.isfinite(number):
                            continue
                    except (TypeError, ValueError):
                        continue
                    s = numeric.setdefault(key, {"count": 0, "sum": 0, "min": number, "max": number})
                    s.update(count=s["count"] + 1, sum=s["sum"] + number, min=min(s["min"], number), max=max(s["max"], number))
        for s in numeric.values():
            s["mean"] = s["sum"] / s["count"]
        return result({"columns": columns, "total_rows": total, "matched_rows": matched, "rows": rows, "numeric": numeric, "truncated": matched > len(rows)})
    raise ValueError("unknown action")
