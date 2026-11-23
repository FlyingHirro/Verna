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
    inline: bool = False
    install_path: bool = False
    version: bool = False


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
    p.add_argument("--permission", default=None, choices=permissions.LEVELS)
    p.add_argument("--auto", dest="autonomous", action="store_true",
                   help="run the given task autonomously")
    p.add_argument("--inline", action="store_true",
                   help="use the inline prompt instead of the full-screen app")
    p.add_argument("--install-path", dest="install_path", action="store_true",
                   help="add the verna bin folder to the user PATH")
    p.add_argument("--version", action="store_true")
    return p


def parse(argv: list) -> Options:
    ns = build_parser().parse_args(list(argv))  # exits with code 2 on usage errors
    return Options(**vars(ns))
