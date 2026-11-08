"""General file operations, explicit edits and bounded recursive search."""
import csv
import fnmatch
import os
import shutil
import math
from tools.toolkit_support import schema, prop, result, path_arg
from tools.directory_listing import list_directory
from tools import write_file

SCHEMA = schema("file_ops", "Read/write/append/edit/move/rename/delete files; mkdir, list, recursive glob, regex grep and CSV read/filter/summarize. Native tools and helpers in Verna's tools directory can be read/edited here; restart Verna to load native changes. Edits require confirmation. Generated tools must be created/updated with create_tool. No overwrite unless overwrite=true.", {
    "action": prop(enum=["read", "write", "append", "edit", "move", "rename", "delete", "mkdir", "list", "glob", "grep", "csv"]),
    "path": prop(), "destination": prop(), "text": prop(), "find": prop(), "replacement": prop(),
    "expected_count": prop("integer", description="For edit: required number of literal matches; default 1"),
    "overwrite": prop("boolean"), "recursive": prop("boolean"),
    "pattern": prop(description="Glob, default *; grep regex uses regex field"), "regex": prop(),
    "encoding": prop(description="Default utf-8-sig"), "limit": prop("integer", description="List default 50, max 200"),
    "offset": prop("integer", description="List pagination; use next_offset. Directories end in /"),
    "column": prop(description="CSV filter column"), "equals": prop(), "delimiter": prop(description="CSV delimiter; default comma"),
}, ["action", "path"])

# Keep root properties for native renderers; the alternatives also let JSON
# constrained decoding enforce the arguments required by each operation.
SCHEMA['function']['parameters']['anyOf'] = [
    {'properties': {'action': {'enum': ['write', 'append']}}, 'required': ['text']},
    {'properties': {'action': {'enum': ['edit']}}, 'required': ['find', 'replacement']},
    {'properties': {'action': {'enum': ['move', 'rename']}}, 'required': ['destination']},
    {'properties': {'action': {'enum': ['grep']}}, 'required': ['regex']},
    {'properties': {'action': {'enum': ['read', 'delete', 'mkdir', 'list', 'glob', 'csv']}}},
]


def _walk(root, pattern, recursive):
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(base, d))
                         and not getattr(os.path, "isjunction", lambda p: False)(os.path.join(base, d)))
        for name in sorted(files):
            path = os.path.join(base, name)
            relative = os.path.relpath(path, root).replace("\\", "/")
            if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(relative, pattern):
                yield path
        if not recursive:
            break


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
            return ("Blocked: tools/generated is managed by create_tool. Direct mutations "
                    "bypass validation and leave the live registry stale. Use create_tool "
                    "with acao='criar' or acao='atualizar' for generated tools.")
    encoding = args.get("encoding", "utf-8-sig")
    limit = max(1, min(10000, int(args.get("limit", 100))))
    if action == "read":
        with path.open(encoding=encoding) as f:
            text = f.read(100001)
        return result({"path": str(path), "text": text[:100000], "truncated": len(text) > 100000})
    if action in {"write", "append"}:
        text = args["text"]
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if action == "append" else "w" if args.get("overwrite") else "x"
        with path.open(mode, encoding=args.get("encoding", "utf-8"), newline="") as f:
            f.write(text)
        return result({"path": str(path), "chars_written": len(text)})
    if action == "edit":
        if not args.get("find"):
            raise ValueError("find must be nonempty")
        if path.stat().st_size > 10_000_000:
            raise ValueError("edit limited to 10 MB")
        raw = path.read_bytes()
        # utf-8-sig reads BOMs, but must not add one to BOM-less files.
        output_encoding = "utf-8" if encoding == "utf-8-sig" and not raw.startswith(b"\xef\xbb\xbf") else encoding
        text = raw.decode(encoding)
        count = text.count(args["find"])
        if count != int(args.get("expected_count", 1)) or count == 0:
            raise ValueError(f"found {count} matches; expected {args.get('expected_count', 1)}; file unchanged")
        path.write_bytes(text.replace(args["find"], args.get("replacement", "")).encode(output_encoding))
        return result({"path": str(path), "replacements": count})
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
        if not path.exists():
            raise FileNotFoundError(path)
        import regex
        matcher = regex.compile(args["regex"]) if action == "grep" else None
        entries, skipped, scanned = [], 0, 0
        paths = [str(path)] if path.is_file() else _walk(path, args.get("pattern", "*"), args.get("recursive", True))
        for filename in paths:
            scanned += 1
            if scanned > 20000:
                return result({"entries": entries, "truncated": True, "skipped": skipped})
            if matcher is None:
                entries.append(filename)
            else:
                try:
                    if os.path.getsize(filename) > 5_000_000:
                        skipped += 1
                        continue
                    with open(filename, encoding=encoding) as f:
                        for n, line in enumerate(f, 1):
                            if matcher.search(line, timeout=.1):
                                entries.append({"path": filename, "line": n, "text": line.rstrip()[:2000]})
                                if len(entries) >= limit:
                                    break
                except (UnicodeError, OSError, TimeoutError):
                    skipped += 1
            if len(entries) >= limit:
                return result({"entries": entries, "truncated": True, "skipped": skipped})
        return result({"entries": entries, "truncated": False, "skipped": skipped})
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
