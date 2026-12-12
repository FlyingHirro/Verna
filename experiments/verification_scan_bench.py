"""Time full snapshots in a scripted write, verify and complete turn.

Run directly from a clean Verna checkout after installing the project's
dependencies. No model weights or GPU are required.
"""
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def measure(count):
    from tests import test_universal_receipts as fixtures
    from tools import verification

    fixture = fixtures.InTheLoop()
    try:
        fixture.setUp()
        for i in range(count):
            (fixture.project / f"data{i}.py").write_text("VALUE=1\n")
        original = verification.python_snapshot
        scans = []

        def record(folder):
            start = time.perf_counter()
            result = original(folder)
            scans.append((len(result), (time.perf_counter() - start) * 1000))
            return result

        with patch.object(verification, "python_snapshot", side_effect=record):
            for i in range(3):
                scans.clear()
                text = f"hello {i}"
                script = [
                    fixtures.call("file_ops", {"action": "write", "path": "notes.txt",
                                               "text": text, "overwrite": True}),
                    fixtures.call("verify_artifact", {"path": "notes.txt", "text_equals": text}),
                    fixtures.call("concluir_tarefa_autonoma", {"resumo": "Done", "status": "completed"}),
                ]
                start = time.perf_counter()
                with patch.object(fixture.core, "_consultar_com_recuperacao", side_effect=script):
                    fixture.core.enviar_mensagem_autonoma("Create notes.txt")
                elapsed = (time.perf_counter() - start) * 1000
                outcome = fixture.core._turn_outcome
                print(count, i + 1, outcome["verification"], len(scans),
                      round(sum(t for _, t in scans), 1), round(elapsed, 1))
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        os.environ.update(VERNA_DATA_DIR=scratch, PYTHONDONTWRITEBYTECODE="1")
        print("extra_files turn verification scans scanning_ms total_ms")
        measure(0)
        measure(5000)
