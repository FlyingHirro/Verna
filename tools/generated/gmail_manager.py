SCHEMA = {'type': 'function', 'function': {'name': 'gmail_manager', 'description': 'Manage Gmail through Desktop OAuth. List and read messages, send email, and reply in a thread. Requires a Google OAuth client JSON on first use; authorization opens a browser and stores a local token. Every execution requires confirmation. List and download attachments, including nested MIME parts, with attachments/download_attachment.', 'parameters': {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['list', 'read', 'send', 'reply', 'attachments', 'download_attachment'], 'description': 'Gmail operation.'}, 'message_id': {'type': 'string', 'description': 'Gmail message ID, required for read and reply.'}, 'to': {'type': 'string', 'description': 'Recipient addresses, comma-separated; required for send.'}, 'cc': {'type': 'string', 'description': 'Optional CC addresses for send.'}, 'bcc': {'type': 'string', 'description': 'Optional BCC addresses for send.'}, 'subject': {'type': 'string', 'description': 'Subject for send.'}, 'body': {'type': 'string', 'description': 'Plain text message body for send or reply.'}, 'limit': {'type': 'integer', 'description': 'List up to 50 messages; default 10.'}, 'query': {'type': 'string', 'description': 'Optional Gmail search query for list.'}, 'credentials_path': {'type': 'string', 'description': 'Path to Google Desktop OAuth client JSON. Defaults to ~/.verna/gmail_credentials.json.'}, 'token_path': {'type': 'string', 'description': 'OAuth token cache path. Defaults to ~/.verna/gmail_token.json; use a different path per account.'}, 'attachment_id': {'type': 'string', 'description': 'Attachment ID returned by read/attachments; inline attachments use part:PART_ID'}, 'destination': {'type': 'string', 'description': 'Directory for attachment download; defaults to Downloads'}}, 'required': ['action']}}}
IMPORTS = ''
IMPLEMENTATION = 'import base64\n\nimport json\n\nimport os\n\nfrom email.message import EmailMessage\n\nfrom email.policy import SMTP\n\nfrom email.utils import getaddresses\n\nfrom pathlib import Path\n\nfrom google.auth.transport.requests import Request\n\nfrom google.oauth2.credentials import Credentials\n\nfrom google_auth_oauthlib.flow import InstalledAppFlow\n\nfrom googleapiclient.discovery import build\n\nfrom googleapiclient.errors import HttpError\n\nSCOPES = [\'https://www.googleapis.com/auth/gmail.readonly\', \'https://www.googleapis.com/auth/gmail.send\']\n\nDEFAULT_DIR = Path.home() / \'.verna\'\n\ndef _service(args):\n    client_path = Path(args.get(\'credentials_path\') or DEFAULT_DIR / \'credentials.json\').expanduser()\n    if not client_path.is_file() and not args.get(\'credentials_path\'):\n        client_path = DEFAULT_DIR / \'gmail_credentials.json\'\n    token_path = Path(args.get(\'token_path\') or DEFAULT_DIR / \'gmail_token.json\').expanduser()\n    if not client_path.is_file():\n        raise FileNotFoundError(f\'OAuth client file not found: {client_path}. Place a Google Desktop OAuth client JSON there or pass credentials_path.\')\n    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES) if token_path.is_file() else None\n    if not creds or not creds.valid:\n        if creds and creds.expired and creds.refresh_token:\n            creds.refresh(Request())\n        else:\n            flow = InstalledAppFlow.from_client_secrets_file(str(client_path), SCOPES)\n            creds = flow.run_local_server(port=0)\n        token_path.parent.mkdir(parents=True, exist_ok=True)\n        token_path.write_text(creds.to_json(), encoding=\'utf-8\')\n    return build(\'gmail\', \'v1\', credentials=creds, cache_discovery=False)\n\ndef _header(message, name):\n    for header in (message.get(\'payload\') or {}).get(\'headers\') or []:\n        if header.get(\'name\', \'\').lower() == name.lower():\n            return header.get(\'value\', \'\')\n    return \'\'\n\ndef _text(payload):\n    if payload.get(\'filename\'):\n        return \'\'\n    if payload.get(\'mimeType\') == \'text/plain\' and (payload.get(\'body\') or {}).get(\'data\'):\n        encoded = payload[\'body\'][\'data\']\n        return base64.urlsafe_b64decode(encoded + \'=\' * (-len(encoded) % 4)).decode(\'utf-8\', \'replace\')\n    if payload.get(\'mimeType\') == \'text/html\' and (payload.get(\'body\') or {}).get(\'data\'):\n        from bs4 import BeautifulSoup\n        encoded = payload[\'body\'][\'data\']\n        html = base64.urlsafe_b64decode(encoded + \'=\' * (-len(encoded) % 4)).decode(\'utf-8\', \'replace\')\n        return BeautifulSoup(html, \'html.parser\').get_text(\'\\n\', strip=True)\n    parts = payload.get(\'parts\') or []\n    if payload.get(\'mimeType\') == \'multipart/alternative\':\n        parts = sorted(parts, key=lambda p: p.get(\'mimeType\') != \'text/plain\')\n        for part in parts:\n            found = _text(part)\n            if found:\n                return found\n    else:\n        return \'\\n\'.join(filter(None, (_text(part) for part in parts)))\n    return \'\'\n\ndef _recipients(value):\n    if not isinstance(value, str) or not value.strip():\n        return \'\'\n    if \'\\r\' in value or \'\\n\' in value:\n        raise ValueError(\'Recipient addresses cannot contain line breaks.\')\n    parsed = getaddresses([value])\n    if not parsed or any((\'@\' not in address for _, address in parsed)):\n        raise ValueError(\'Provide valid comma-separated email addresses.\')\n    return value.strip()\n\ndef _send(service, message, thread_id=None):\n    body = {\'raw\': base64.urlsafe_b64encode(message.as_bytes(policy=SMTP)).decode(\'ascii\')}\n    if thread_id:\n        body[\'threadId\'] = thread_id\n    result = service.users().messages().send(userId=\'me\', body=body).execute()\n    return json.dumps({\'id\': result.get(\'id\'), \'thread_id\': result.get(\'threadId\')})\n\ndef run(args):\n    args = args or {}\n    action = str(args.get(\'action\') or \'\').lower().strip()\n    if action not in {\'list\', \'read\', \'send\', \'reply\', \'attachments\', \'download_attachment\'}:\n        return \'Error: unsupported Gmail action.\'\n    try:\n        if action in {\'attachments\', \'download_attachment\'}:\n            return _attachment_action(args)\n        if action == \'list\':\n            try:\n                limit = max(1, min(50, int(args.get(\'limit\') or 10)))\n            except (TypeError, ValueError):\n                return \'Error: limit must be an integer from 1 to 50.\'\n            query = str(args.get(\'query\') or \'\').strip()\n            service = _service(args)\n            params = {\'userId\': \'me\', \'maxResults\': limit}\n            if query:\n                params[\'q\'] = query\n            response = service.users().messages().list(**params).execute()\n            messages = []\n            for item in response.get(\'messages\') or []:\n                detail = service.users().messages().get(userId=\'me\', id=item[\'id\'], format=\'metadata\', metadataHeaders=[\'From\', \'Subject\', \'Date\']).execute()\n                messages.append({\'id\': detail.get(\'id\'), \'thread_id\': detail.get(\'threadId\'), \'from\': _header(detail, \'From\'), \'subject\': _header(detail, \'Subject\'), \'date\': _header(detail, \'Date\'), \'snippet\': detail.get(\'snippet\', \'\')})\n            return json.dumps(messages, ensure_ascii=False)\n        if action == \'read\':\n            message_id = str(args.get(\'message_id\') or \'\').strip()\n            if not message_id:\n                return \'Error: message_id is required for read.\'\n            service = _service(args)\n            message = service.users().messages().get(userId=\'me\', id=message_id, format=\'full\').execute()\n            return json.dumps({\'id\': message.get(\'id\'), \'thread_id\': message.get(\'threadId\'), \'from\': _header(message, \'From\'), \'to\': _header(message, \'To\'), \'subject\': _header(message, \'Subject\'), \'date\': _header(message, \'Date\'), \'body\': _text(message.get(\'payload\') or {}) or message.get(\'snippet\', \'\'), \'attachments\': _attachments(message.get(\'payload\') or {})}, ensure_ascii=False)\n        body_text = args.get(\'body\')\n        if not isinstance(body_text, str) or not body_text.strip():\n            return \'Error: body is required for send and reply.\'\n        message = EmailMessage()\n        if action == \'send\':\n            to = _recipients(args.get(\'to\'))\n            if not to:\n                return \'Error: to is required for send.\'\n            message[\'To\'] = to\n            for field in (\'cc\', \'bcc\'):\n                value = _recipients(args.get(field))\n                if value:\n                    message[field.title()] = value\n            message[\'Subject\'] = str(args.get(\'subject\') or \'\')\n            message.set_content(body_text)\n            service = _service(args)\n            return _send(service, message)\n        message_id = str(args.get(\'message_id\') or \'\').strip()\n        if not message_id:\n            return \'Error: message_id is required for reply.\'\n        service = _service(args)\n        original = service.users().messages().get(userId=\'me\', id=message_id, format=\'full\').execute()\n        recipient = _recipients(_header(original, \'Reply-To\') or _header(original, \'From\'))\n        if not recipient:\n            return \'Error: original message has no reply address.\'\n        message[\'To\'] = recipient\n        subject = _header(original, \'Subject\')\n        message[\'Subject\'] = subject if subject.lower().startswith(\'re:\') else \'Re: \' + subject\n        original_id = _header(original, \'Message-ID\')\n        if original_id:\n            message[\'In-Reply-To\'] = original_id\n            message[\'References\'] = (_header(original, \'References\') + \' \' + original_id).strip()\n        message.set_content(body_text)\n        return _send(service, message, original.get(\'threadId\'))\n    except (FileNotFoundError, OSError, ValueError, KeyError) as exc:\n        return f\'Error: {type(exc).__name__}: {exc}\'\n    except HttpError as exc:\n        return f\'Gmail API error {exc.resp.status}: {exc._get_reason()}\'\n    except Exception as exc:\n        return f\'Error: {type(exc).__name__}: {exc}\'\n\ndef _parts(payload):\n    yield payload\n    for part in payload.get("parts", []):\n        yield from _parts(part)\n\ndef _attachments(payload):\n    return [{"id": p.get("body", {}).get("attachmentId") or "part:" + p.get("partId", ""),\n             "filename": p["filename"], "mime_type": p.get("mimeType"), "size": p.get("body", {}).get("size", 0)}\n            for p in _parts(payload) if p.get("filename")]\n\ndef _attachment_action(args):\n    import re\n    message_id = str(args.get("message_id", "")).strip()\n    if not message_id:\n        raise ValueError("message_id is required")\n    service = _service(args)\n    message = service.users().messages().get(userId="me", id=message_id, format="full").execute()\n    payload = message.get("payload", {})\n    if args["action"] == "attachments":\n        return json.dumps(_attachments(payload), ensure_ascii=False)\n    attachment_id = args.get("attachment_id")\n    selected = next((p for p in _parts(payload) if p.get("filename") and\n        (p.get("body", {}).get("attachmentId") or "part:" + p.get("partId", "")) == attachment_id), None)\n    if selected is None:\n        raise ValueError("attachment_id not found in this message")\n    body = selected.get("body", {})\n    if body.get("size", 0) > 50 * 1024 * 1024:\n        raise ValueError("Attachment limited to 50 MB")\n    if body.get("attachmentId"):\n        body = service.users().messages().attachments().get(userId="me", messageId=message_id, id=attachment_id).execute()\n    encoded = body.get("data", "")\n    data = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))\n    if len(data) > 50 * 1024 * 1024:\n        raise ValueError("Attachment limited to 50 MB")\n    # Treat remote filenames as names, never paths (including Windows separators/ADS).\n    name = re.sub(r\'[<>:"/\\\\|?*\\x00-\\x1f]\', \'_\', selected["filename"]).strip(" .") or "attachment"\n    if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1,10)], *[f"LPT{i}" for i in range(1,10)]}:\n        name = "_" + name\n    folder = Path(args.get("destination") or Path.home() / "Downloads").expanduser().resolve()\n    folder.mkdir(parents=True, exist_ok=True)\n    target = folder / name[:200]\n    with target.open("xb") as output:\n        output.write(data)\n    return json.dumps({"path": str(target), "bytes": len(data)}, ensure_ascii=False)'

import base64

import json

import os

from email.message import EmailMessage

from email.policy import SMTP

from email.utils import getaddresses

from pathlib import Path

from google.auth.transport.requests import Request

from google.oauth2.credentials import Credentials

from google_auth_oauthlib.flow import InstalledAppFlow

from googleapiclient.discovery import build

from googleapiclient.errors import HttpError

SCOPES = ['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.send']

DEFAULT_DIR = Path.home() / '.verna'

def _service(args):
    client_path = Path(args.get('credentials_path') or DEFAULT_DIR / 'credentials.json').expanduser()
    if not client_path.is_file() and not args.get('credentials_path'):
        client_path = DEFAULT_DIR / 'gmail_credentials.json'
    token_path = Path(args.get('token_path') or DEFAULT_DIR / 'gmail_token.json').expanduser()
    if not client_path.is_file():
        raise FileNotFoundError(f'OAuth client file not found: {client_path}. Place a Google Desktop OAuth client JSON there or pass credentials_path.')
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES) if token_path.is_file() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(client_path), SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding='utf-8')
    return build('gmail', 'v1', credentials=creds, cache_discovery=False)

def _header(message, name):
    for header in (message.get('payload') or {}).get('headers') or []:
        if header.get('name', '').lower() == name.lower():
            return header.get('value', '')
    return ''

def _text(payload):
    if payload.get('filename'):
        return ''
    if payload.get('mimeType') == 'text/plain' and (payload.get('body') or {}).get('data'):
        encoded = payload['body']['data']
        return base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8', 'replace')
    if payload.get('mimeType') == 'text/html' and (payload.get('body') or {}).get('data'):
        from bs4 import BeautifulSoup
        encoded = payload['body']['data']
        html = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8', 'replace')
        return BeautifulSoup(html, 'html.parser').get_text('\n', strip=True)
    parts = payload.get('parts') or []
    if payload.get('mimeType') == 'multipart/alternative':
        parts = sorted(parts, key=lambda p: p.get('mimeType') != 'text/plain')
        for part in parts:
            found = _text(part)
            if found:
                return found
    else:
        return '\n'.join(filter(None, (_text(part) for part in parts)))
    return ''

def _recipients(value):
    if not isinstance(value, str) or not value.strip():
        return ''
    if '\r' in value or '\n' in value:
        raise ValueError('Recipient addresses cannot contain line breaks.')
    parsed = getaddresses([value])
    if not parsed or any(('@' not in address for _, address in parsed)):
        raise ValueError('Provide valid comma-separated email addresses.')
    return value.strip()

def _send(service, message, thread_id=None):
    body = {'raw': base64.urlsafe_b64encode(message.as_bytes(policy=SMTP)).decode('ascii')}
    if thread_id:
        body['threadId'] = thread_id
    result = service.users().messages().send(userId='me', body=body).execute()
    return json.dumps({'id': result.get('id'), 'thread_id': result.get('threadId')})

def _run(args):
    args = args or {}
    action = str(args.get('action') or '').lower().strip()
    if action not in {'list', 'read', 'send', 'reply', 'attachments', 'download_attachment'}:
        return 'Error: unsupported Gmail action.'
    try:
        if action in {'attachments', 'download_attachment'}:
            return _attachment_action(args)
        if action == 'list':
            try:
                limit = max(1, min(50, int(args.get('limit') or 10)))
            except (TypeError, ValueError):
                return 'Error: limit must be an integer from 1 to 50.'
            query = str(args.get('query') or '').strip()
            service = _service(args)
            params = {'userId': 'me', 'maxResults': limit}
            if query:
                params['q'] = query
            response = service.users().messages().list(**params).execute()
            messages = []
            for item in response.get('messages') or []:
                detail = service.users().messages().get(userId='me', id=item['id'], format='metadata', metadataHeaders=['From', 'Subject', 'Date']).execute()
                messages.append({'id': detail.get('id'), 'thread_id': detail.get('threadId'), 'from': _header(detail, 'From'), 'subject': _header(detail, 'Subject'), 'date': _header(detail, 'Date'), 'snippet': detail.get('snippet', '')})
            return json.dumps(messages, ensure_ascii=False)
        if action == 'read':
            message_id = str(args.get('message_id') or '').strip()
            if not message_id:
                return 'Error: message_id is required for read.'
            service = _service(args)
            message = service.users().messages().get(userId='me', id=message_id, format='full').execute()
            return json.dumps({'id': message.get('id'), 'thread_id': message.get('threadId'), 'from': _header(message, 'From'), 'to': _header(message, 'To'), 'subject': _header(message, 'Subject'), 'date': _header(message, 'Date'), 'body': _text(message.get('payload') or {}) or message.get('snippet', ''), 'attachments': _attachments(message.get('payload') or {})}, ensure_ascii=False)
        body_text = args.get('body')
        if not isinstance(body_text, str) or not body_text.strip():
            return 'Error: body is required for send and reply.'
        message = EmailMessage()
        if action == 'send':
            to = _recipients(args.get('to'))
            if not to:
                return 'Error: to is required for send.'
            message['To'] = to
            for field in ('cc', 'bcc'):
                value = _recipients(args.get(field))
                if value:
                    message[field.title()] = value
            message['Subject'] = str(args.get('subject') or '')
            message.set_content(body_text)
            service = _service(args)
            return _send(service, message)
        message_id = str(args.get('message_id') or '').strip()
        if not message_id:
            return 'Error: message_id is required for reply.'
        service = _service(args)
        original = service.users().messages().get(userId='me', id=message_id, format='full').execute()
        recipient = _recipients(_header(original, 'Reply-To') or _header(original, 'From'))
        if not recipient:
            return 'Error: original message has no reply address.'
        message['To'] = recipient
        subject = _header(original, 'Subject')
        message['Subject'] = subject if subject.lower().startswith('re:') else 'Re: ' + subject
        original_id = _header(original, 'Message-ID')
        if original_id:
            message['In-Reply-To'] = original_id
            message['References'] = (_header(original, 'References') + ' ' + original_id).strip()
        message.set_content(body_text)
        return _send(service, message, original.get('threadId'))
    except (FileNotFoundError, OSError, ValueError, KeyError) as exc:
        return f'Error: {type(exc).__name__}: {exc}'
    except HttpError as exc:
        return f'Gmail API error {exc.resp.status}: {exc._get_reason()}'
    except Exception as exc:
        return f'Error: {type(exc).__name__}: {exc}'

def _parts(payload):
    yield payload
    for part in payload.get("parts", []):
        yield from _parts(part)

def _attachments(payload):
    return [{"id": p.get("body", {}).get("attachmentId") or "part:" + p.get("partId", ""),
             "filename": p["filename"], "mime_type": p.get("mimeType"), "size": p.get("body", {}).get("size", 0)}
            for p in _parts(payload) if p.get("filename")]

def _attachment_action(args):
    import re
    message_id = str(args.get("message_id", "")).strip()
    if not message_id:
        raise ValueError("message_id is required")
    service = _service(args)
    message = service.users().messages().get(userId="me", id=message_id, format="full").execute()
    payload = message.get("payload", {})
    if args["action"] == "attachments":
        return json.dumps(_attachments(payload), ensure_ascii=False)
    attachment_id = args.get("attachment_id")
    selected = next((p for p in _parts(payload) if p.get("filename") and
        (p.get("body", {}).get("attachmentId") or "part:" + p.get("partId", "")) == attachment_id), None)
    if selected is None:
        raise ValueError("attachment_id not found in this message")
    body = selected.get("body", {})
    if body.get("size", 0) > 50 * 1024 * 1024:
        raise ValueError("Attachment limited to 50 MB")
    if body.get("attachmentId"):
        body = service.users().messages().attachments().get(userId="me", messageId=message_id, id=attachment_id).execute()
    encoded = body.get("data", "")
    data = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    if len(data) > 50 * 1024 * 1024:
        raise ValueError("Attachment limited to 50 MB")
    # Treat remote filenames as names, never paths (including Windows separators/ADS).
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', selected["filename"]).strip(" .") or "attachment"
    if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1,10)], *[f"LPT{i}" for i in range(1,10)]}:
        name = "_" + name
    folder = Path(args.get("destination") or Path.home() / "Downloads").expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name[:200]
    with target.open("xb") as output:
        output.write(data)
    return json.dumps({"path": str(target), "bytes": len(data)}, ensure_ascii=False)

def run(args: dict) -> str:
    result = _run(args or {})
    return result if isinstance(result, str) else str(result)
