"""Run the create-tool skill's validator/installer from Verna's Python runtime."""
import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path, help='UTF-8 JSON create/update specification')
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from tools.generated_tool_support import manage
    try:
        spec = json.loads(args.spec.read_text(encoding='utf-8-sig'))
        if not isinstance(spec, dict):
            raise ValueError('The specification must be a JSON object.')
        message = manage(spec)
    except (OSError, ValueError, TypeError) as exc:
        message = f'Error: {exc}'
    ok = not message.startswith('Error:')
    print(json.dumps({'ok': ok, 'message': message}, ensure_ascii=True))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
