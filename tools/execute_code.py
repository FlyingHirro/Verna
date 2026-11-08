"""Explicit Python/shell execution with bounded output and process-tree timeout."""
import os
import subprocess
import sys
import tempfile
from tools.execution_control import wait_process
from tools.toolkit_support import schema, prop, result

SCHEMA = schema("execute_code", "Run Python code or a shell command locally. Has filesystem/network access; requires confirmation. Returns stdout, stderr and exit code.", {
    "language": prop(enum=["python", "shell"]), "code": prop(),
    "cwd": prop(), "timeout": prop("number", minimum=1, maximum=300),
}, ["language", "code"])


def run(args):
    code = args.get("code", "")
    if not code.strip() or len(code) > 100000:
        raise ValueError("code required, maximum 100000 characters")
    timeout = max(1, min(300, float(args.get("timeout", 30))))
    language = args["language"]
    if language not in {"python", "shell"}:
        raise ValueError("language must be python or shell")
    with tempfile.TemporaryDirectory(prefix="verna-code-") as temp:
        if language == "python":
            script = os.path.join(temp, "snippet.py")
            with open(script, "w", encoding="utf-8") as f:
                f.write(code)
            command = [sys.executable, "-u", script]
        elif os.name == "nt":
            command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code]
        else:
            command = ["/bin/sh", "-c", code]
        working_dir = os.path.abspath(args.get("cwd") or os.getcwd())
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            if language == "python":
                # The script lives in a temporary directory, so Python puts
                # that directory (not cwd) on sys.path. Make project imports
                # work as they do with python -c, preserving inherited paths.
                env["PYTHONPATH"] = os.pathsep.join(
                    [working_dir] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
                )
            proc = subprocess.Popen(command, cwd=working_dir, stdout=out, stderr=err, env=env,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            timed_out = wait_process(proc, timeout)
            out.seek(0)
            err.seek(0)
            stdout, stderr = out.read(64001), err.read(64001)
            return result({"exit_code": proc.returncode, "timed_out": timed_out,
                           "stdout": stdout[:64000].decode("utf-8", "replace"), "stderr": stderr[:64000].decode("utf-8", "replace"),
                           "truncated": len(stdout) > 64000 or len(stderr) > 64000})
