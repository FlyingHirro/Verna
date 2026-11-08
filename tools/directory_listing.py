"""Shared compact, filtered and paginated directory listing (not a tool)."""
import fnmatch
import json
import os


def list_directory(path, args):
    limit = max(1, min(200, int(args.get("limit", 50))))
    offset = max(0, int(args.get("offset", 0)))
    pattern = args.get("pattern") or "*"
    with os.scandir(path) as scan:
        entries = sorted(
            ((p.name, p.is_dir()) for p in scan if fnmatch.fnmatch(p.name, pattern)),
            key=lambda p: (not p[1], p[0].casefold(), p[0]),
        )
    page = entries[offset:offset + limit]
    end = offset + len(page)
    return json.dumps({
        "entries": [name + "/" if directory else name for name, directory in page],
        "total": len(entries), "offset": offset,
        "next_offset": end if end < len(entries) else None,
        "truncated": end < len(entries),
    }, ensure_ascii=False, separators=(",", ":"))
