"""Explicit Python/shell execution with bounded output and process-tree timeout."""
import os
import sys
import tempfile
from tools import process_session
from tools.run_command import execution_options, shell_argv, EXECUTION_PROPERTIES
from tools.toolkit_support import schema, prop

SCHEMA = schema("execute_code", "Run Python code or a shell command locally. Has filesystem/network access; requires confirmation. Returns paginated stdout/stderr and exit code. Optional yield_time_ms returns a session_id for process_session; poll until running=false before claiming completion.", {
    **EXECUTION_PROPERTIES,
    "language": prop(enum=["python", "shell"]), "code": prop(),
    "cwd": prop(), "timeout": prop("number", minimum=1, maximum=1800),
    "shell": prop(enum=['auto', 'powershell', 'pwsh', 'cmd', 'bash', 'sh']),
    "env": prop('object', additionalProperties={'type':'string'}),
    "yield_time_ms": prop('integer', minimum=0, maximum=10000),
    "max_output_chars": prop('integer', minimum=256, maximum=64000, default=32000),
    "expected_exit_codes": prop('array', items={'type':'integer'}, minItems=1, maxItems=32),
}, ["language", "code"])


def run(args):
    code = args.get("code", "")
    if not isinstance(code, str) or not code.strip() or len(code) > 100000:
        raise ValueError("code required, maximum 100000 characters")
    timeout = process_session.number(args, 'timeout', 30, 1, 1800)
    language = args["language"]
    if language not in {"python", "shell"}:
        raise ValueError("language must be python or shell")
    working_dir, env = execution_options(args)
    temp = tempfile.TemporaryDirectory(prefix="verna-code-")
    try:
        if language == "python":
            script = os.path.join(temp.name, "snippet.py")
            with open(script, "w", encoding="utf-8") as f:
                f.write(code)
            command = [sys.executable, "-u", script]
        else:
            command = shell_argv(code, args.get('shell', 'auto'))
        if language == "python":
            # The temporary script directory would otherwise hide cwd imports.
            env["PYTHONPATH"] = os.pathsep.join(
                [working_dir] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
            )
        return process_session.encode_report(process_session.launch(command, working_dir, env, timeout, args,
                                             cleanup=temp.cleanup, origin_tool='execute_code'))
    except BaseException:
        temp.cleanup()
        raise
