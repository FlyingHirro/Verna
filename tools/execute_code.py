"""Explicit Python/shell execution with bounded output and process-tree timeout."""
import os
import sys
import tempfile
from tools import process_session
from tools import run_command as _run_command
from tools.run_command import execution_options, shell_argv, EXECUTION_PROPERTIES
from tools.toolkit_support import schema, prop

SCHEMA = schema("execute_code", "Run Python code or a shell command locally. Has filesystem/network access; requires confirmation. Returns paginated stdout/stderr and exit code. Code still running after 2 minutes keeps running in the background and returns a session_id (files stay editable); poll it with process_session until running=false before claiming completion. Optional yield_time_ms returns sooner.", {
    **EXECUTION_PROPERTIES,
    "language": prop(enum=["python", "shell"]), "code": prop(),
    "cwd": prop(), "timeout": prop("number", minimum=1, maximum=1800),
    "shell": prop(enum=['auto', 'powershell', 'pwsh', 'cmd', 'bash', 'sh']),
    "env": prop('object', additionalProperties={'type':'string'}),
    "yield_time_ms": prop('integer', minimum=0, maximum=10000),
    "max_output_chars": prop('integer', minimum=256, maximum=64000, default=32000),
    "expected_exit_codes": prop('array', items={'type':'integer'}, minItems=1, maxItems=32),
}, ["language", "code"])


def run(args, foreground=True):
    """foreground=None waits for the whole run (run_tests needs its receipt), never backgrounding."""
    code = args.get("code", "")
    if not isinstance(code, str) or not code.strip() or len(code) > 100000:
        raise ValueError("code required, maximum 100000 characters")
    timeout = process_session.number(args, 'timeout', _run_command.DEFAULT_HARD_LIMIT, 1, 1800)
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
        wait = min(timeout, _run_command.FOREGROUND_SECONDS) if foreground else None
        report = process_session.launch(command, working_dir, env, timeout, args,
                                        cleanup=temp.cleanup, origin_tool='execute_code', foreground=wait)
        if language == 'shell':
            report = _run_command.retry_in_bash(
                code, args.get('shell', 'auto'), report,
                lambda argv: process_session.launch(argv, working_dir, env, timeout, args,
                                                    origin_tool='execute_code', foreground=wait))
        return process_session.encode_report(report)
    except BaseException:
        temp.cleanup()
        raise
