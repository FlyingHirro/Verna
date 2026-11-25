"""One-time adoption of databases that used to live in the source tree.

conversations.db and reminders.db sat next to the code (inside the synced
repository folder) while the workspace, actions and undo data that reference
their IDs live in DATA_DIR. Two checkouts therefore had different
conversations over the same workspace records (deleting chat 5 in one wiped
the other's undo originals), and the sync client churned on every journal file.
"""
import os
import sqlite3
import threading
from pathlib import Path

_LOCK = threading.Lock()


def adopt_legacy_database(legacy, target):
    """Copy `legacy` to `target` once, consistently, when `target` does not exist yet.

    Uses SQLite's backup API (safe while another process has the old file open)
    into a temporary file that is renamed into place. The old file is left
    untouched as a fallback copy. Failures leave `target` absent, so the store
    simply starts there (as on a fresh install) rather than blocking startup.
    """
    target, legacy = Path(target), Path(legacy)
    with _LOCK:
        if target.exists() or not legacy.is_file():
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + '.adopting')
        source = destination = None
        try:
            source = sqlite3.connect(f'file:{legacy.as_posix()}?mode=ro', uri=True, timeout=15)
            destination = sqlite3.connect(temporary)
            source.backup(destination)
            destination.close()
            destination = None
            os.replace(temporary, target)
            print(f'[data] Moved {legacy.name} to {target.parent} (the old copy stays as a backup).')
            return True
        except (OSError, sqlite3.Error) as exc:
            print(f'[data] Could not copy {legacy} to {target}: {type(exc).__name__}: {exc}')
            return False
        finally:
            for connection in (source, destination):
                if connection is not None:
                    connection.close()
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
