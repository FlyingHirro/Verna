"""Command-line argument parsing for the `verna` terminal command."""
import argparse

from tools import permissions
from dataclasses import dataclass
from typing import Literal, Optional, Union


@dataclass
class Options:
    prompt: Optional[str] = None
    print_mode: bool = False
    output_format: Literal["text", "json", "stream-json"] = "text"
    continue_latest: bool = False
    resume: Union[str, None, Literal[True]] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    permission: Optional[str] = None
    autonomous: bool = False
    install_path: bool = False
    install_desktop: bool = False
    version: bool = False
    replay: bool = False
    limit: Optional[int] = None
    case: Optional[str] = None
    ascii: bool = False
    setup: bool = False                 # Only for --help; parse() hands --setup to App.cli.setup.
    setup_args: Optional[list] = None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="verna", description="Verna terminal assistant")
    p.add_argument("prompt", nargs="?", default=None, help="initial prompt (or task with --auto)")
    p.add_argument("-p", "--print", dest="print_mode", action="store_true",
                   help="run one turn non-interactively and print the answer")
    p.add_argument("--output-format", choices=("text", "json", "stream-json"), default="text")
    p.add_argument("-c", "--continue", dest="continue_latest", action="store_true",
                   help="continue the latest conversation")
    p.add_argument("-r", "--resume", nargs="?", const=True, default=None, metavar="ID",
                   help="resume a conversation (pick one when no id is given; a following word is read as the id, so put the prompt first)")
    p.add_argument("--model", default=None)
    p.add_argument("--effort", default=None)
    p.add_argument("--permission", default=None, type=permissions.normalize,
                   choices=permissions.LEVELS)
    p.add_argument("--auto", dest="autonomous", action="store_true",
                   help="run the given task autonomously")
    p.add_argument("--install-path", dest="install_path", action="store_true",
                   help="add the verna bin folder to the user PATH")
    p.add_argument("--install-desktop", dest="install_desktop", action="store_true",
                   help="Linux: add the desktop window (verna-desktop) to the application menu and PATH")
    p.add_argument("--version", action="store_true")
    p.add_argument("--ascii", action="store_true", help="draw with ASCII only")
    p.add_argument("--replay", action="store_true",
                   help="replay the tasks kept with /keep against the current harness (see verna --replay --help)")
    p.add_argument("--setup", action="store_true",
                   help="show or choose the chat backend: llama.cpp server and models, or a Strata preset "
                        "(see verna --setup --help)")
    return p


REPLAY_DESCRIPTION = """Night shift: replay the tasks you kept with /keep against the current harness.

Each case runs in a temporary git worktree of its project at the commit it started from, then
the project's tests grade the result. The report (pass rate, seconds, model rounds, output
tokens) goes to DATA_DIR/replays/reports and the next home screen shows its summary."""


def replay_epilog() -> str:
    import os

    from App.night_shift import TASK_NAME, cron_line, schtasks_command
    if os.name != "nt":
        return ("Scheduling is up to you. To run it every night at 03:00, add this line with crontab -e:\n"
                f"  {cron_line()}\n"
                "The computer must be on at that time. Remove the line to stop it.")
    return ("Scheduling is up to you. To run it every night at 03:00, run this once in a terminal:\n"
            f"  {schtasks_command()}\n"
            "The PC must be on (and you signed in) at that time. To stop it:\n"
            f'  schtasks /Delete /TN "{TASK_NAME}"')


def build_replay_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="verna --replay", description=REPLAY_DESCRIPTION, epilog=replay_epilog(),
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--replay", action="store_true", help="run the night shift")
    p.add_argument("--limit", type=int, default=None, metavar="N", help="replay only the N most recently kept cases")
    p.add_argument("--case", default=None, metavar="ID", help="replay only this case")
    return p


def parse(argv: list) -> Options:
    argv = list(argv)
    if "--setup" in argv:  # Its own options, parsed by App.cli.setup (--model there is a GGUF path).
        return Options(setup_args=argv)
    if "--replay" in argv:  # Its own options (and help, with the schtasks line).
        ns = build_replay_parser().parse_args(argv)
        return Options(replay=True, limit=ns.limit, case=ns.case)
    ns = build_parser().parse_args(argv)  # exits with code 2 on usage errors
    return Options(**vars(ns))
