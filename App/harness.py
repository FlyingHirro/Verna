"""Load trusted application instructions independently of personality and cwd."""
from pathlib import Path

HARNESS_PATH = Path(__file__).resolve().parents[1] / 'VERNA.md'
MAX_HARNESS_CHARS = 40000


class HarnessLoadError(ValueError):
    """Required operating instructions could not be loaded safely."""


def load_harness():
    try:
        with HARNESS_PATH.open(encoding='utf-8-sig') as source:
            text = source.read(MAX_HARNESS_CHARS + 1)
    except (OSError, UnicodeError) as exc:
        raise HarnessLoadError(f'Cannot load Verna harness: {HARNESS_PATH}: {exc}') from exc
    if not text.strip() or len(text) > MAX_HARNESS_CHARS:
        raise HarnessLoadError(f'Verna harness must contain 1..{MAX_HARNESS_CHARS} characters: {HARNESS_PATH}')
    return text.strip()


def build_system_prompt(personality, tools_directory):
    """One system message; runtime paths are data supplied by the application."""
    return (personality.rstrip() + '\n\n'
            + f'[Operating instructions from {HARNESS_PATH}]\n' + load_harness()
            + '\n[End operating instructions]\n'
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
