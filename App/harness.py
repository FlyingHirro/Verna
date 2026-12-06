"""Load trusted application instructions independently of personality and cwd."""
from pathlib import Path

HARNESS_PATH = Path(__file__).resolve().parents[1] / 'VERNA.md'
MAX_HARNESS_CHARS = 40000


# VERNA.md is written for the Windows host. On other systems this one rule is replaced, so
# the model is not told to avoid `&&` in a bash shell. tests/test_harness checks that the
# Windows line is still in VERNA.md word for word.
WINDOWS_SHELL_RULE = ('- Commands run in Windows PowerShell 5.1 (`;` not `&&`); prefer `argv` with the given '
                      'python_executable.')
POSIX_SHELL_RULE = '- Commands run in bash (Linux); prefer `argv` with the given python_executable.'


class HarnessLoadError(ValueError):
    """Required operating instructions could not be loaded safely."""


def for_platform(text, windows=None):
    """The operating instructions as they apply to this host."""
    import os
    windows = os.name == 'nt' if windows is None else windows
    return text if windows else text.replace(WINDOWS_SHELL_RULE, POSIX_SHELL_RULE)


def load_harness():
    try:
        with HARNESS_PATH.open(encoding='utf-8-sig') as source:
            text = source.read(MAX_HARNESS_CHARS + 1)
    except (OSError, UnicodeError) as exc:
        raise HarnessLoadError(f'Cannot load Verna harness: {HARNESS_PATH}: {exc}') from exc
    if not text.strip() or len(text) > MAX_HARNESS_CHARS:
        raise HarnessLoadError(f'Verna harness must contain 1..{MAX_HARNESS_CHARS} characters: {HARNESS_PATH}')
    return for_platform(text.strip())


def _outside_application(workspace, application):
    if not workspace:
        return False
    try:
        return not Path(workspace).resolve().is_relative_to(Path(application).resolve())
    except (OSError, ValueError):
        return False


def build_system_prompt(personality, tools_directory, workspace=None):
    """One system message; runtime paths are data supplied by the application.

    With another project active, Verna's own folders are left out: listed before the
    working directory, they drew the model into Verna's source and into paths that mixed
    both locations (seen on cross_module_refactor, 2026-12-01).
    """
    head = (personality.rstrip() + '\n\n'
            + f'[Operating instructions from {HARNESS_PATH}]\n' + load_harness()
            + '\n[End operating instructions]\n')
    if _outside_application(workspace, Path(tools_directory).parent):
        return (head + "\nThe task's files are in the working directory given below. Verna's own source is "
                'not part of this task; the verna-app skill has its location if Hiro asks to change Verna.'
                + _approved_preferences())
    return (head
            + '\nTOOLS DIRECTORY (absolute): ' + tools_directory
            + '\nAPPLICATION DIRECTORY (absolute): ' + str(Path(tools_directory).parent)
            + '\nApplication source, App/ui, tools, skills and VERNA.md may be read and edited '
              'within explicit user requests, subject to tool confirmation. Use absolute paths '
              'when another project is active. Restart after native code changes. '
              'tools/generated remains managed through the create-tool skill.'
            + _approved_preferences())


def _approved_preferences():
    from App.learning import preferences_block
    return preferences_block()


def merge_system_messages(messages):
    """Wire templates receive one system message, without promoting user data.

    Only explicit system-role entries are combined. Keep the original list and
    all non-system messages intact, including tool calls and documentary data.
    """
    systems = [message['content'] for message in messages if message.get('role') == 'system']
    if len(systems) <= 1:
        return messages
    return ([{'role': 'system', 'content': '\n\n'.join(systems)}]
            + [message for message in messages if message.get('role') != 'system'])
