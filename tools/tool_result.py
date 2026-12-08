"""Versioned result contract at the execution boundary; legacy tools are adapted here."""
import json
import re

STATUSES = {'ok', 'error', 'blocked', 'declined', 'cancelled', 'timeout', 'conflict', 'incomplete'}


def normalize(value, status=None):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, dict) and value.get('result_version') == 1:
        if ({'result_version', 'ok', 'status', 'data', 'error'} <= set(value)
                and set(value) <= {'result_version', 'ok', 'status', 'data', 'error', 'effects'}
                and ('effects' not in value or isinstance(value['effects'], list)
                     and all(isinstance(effect, dict) for effect in value['effects']))
                and value.get('status') in STATUSES and isinstance(value.get('ok'), bool)
                and value['ok'] == (value['status'] == 'ok')
                and ((value['ok'] and value['error'] is None)
                     or (not value['ok'] and isinstance(value['error'], dict)
                         and value['error'].get('code') == value['status']
                         and isinstance(value['error'].get('message'), str)))):
            return value
        return {'result_version': 1, 'ok': False, 'status': 'error', 'data': value,
                'error': {'code': 'error', 'message': 'Invalid tool result envelope.'}}
    if status is None:
        status = 'ok'
        if isinstance(value, dict):
            if value.get('status') in STATUSES - {'ok'}:
                status = value['status']
            elif value.get('timed_out'):
                status = 'timeout'
            elif value.get('cancelled'):
                status = 'cancelled'
            elif value.get('error') or value.get('ok') is False or value.get('success') is False or value.get('passed') is False or value.get('exit_code') not in (None, 0):
                status = 'error'
        elif isinstance(value, str):
            text = value.strip().lower()
            if text.startswith(('blocked:', 'url bloqueada:', 'pasta inválida: fora do escopo',
                                'caminho inválido:', 'caminho de referência inválido:')) or 'is not available to you' in text:
                status = 'blocked'
            elif 'já existe. passe overwrite=true' in text:
                # write_file refused to replace an existing file: nothing was written.
                status = 'conflict'
            elif ' retornou pouco ou nenhum texto extraível' in text:
                status = 'incomplete'
            elif text.startswith('the user did not confirm this action'):
                status = 'declined'
            elif text.startswith(('cancelled', 'task cancelled')):
                status = 'cancelled'
            elif text.startswith('[incomplete'):
                status = 'incomplete'
            elif text.startswith(('error', 'erro', 'não foi possível', 'url inválida:', 'pasta não encontrada:',
                                  'nenhuma url foi fornecida', 'nenhum seletor foi fornecido',
                                  'nenhum nome de arquivo foi fornecido', 'nenhum texto foi fornecido',
                                  'nenhum campo foi fornecido', 'nenhuma pasta foi fornecida',
                                  'tipo de gráfico inválido:', 'ação inválida.', 'arquivo recusado:',
                                  'download interrompido:', 'nenhum caminho de arquivo foi fornecido',
                                  'nenhum conteúdo foi fornecido', "forneça 'dados' ou 'conteudo'",
                                  "'reference_path' só pode", 'arquivo de referência não encontrado',
                                  'conteúdo grande demais')) or 'não está instalado. rode:' in text                     or ' não retornou nenhum conteúdo' in text:
                status = 'error'
    if status not in STATUSES:
        raise ValueError('Unknown tool result status')
    error = None if status == 'ok' else {
        'code': status, 'message': failure_message(value, status),
        # Unknown external effects must be checked before retrying a timed-out operation.
        'retryable': False if status in {'blocked', 'declined', 'cancelled'} else None,
    }
    return {'result_version': 1, 'ok': status == 'ok', 'status': status, 'data': value, 'error': error}


def _last_line(text):
    lines = [line.strip() for line in str(text or '').splitlines() if line.strip()]
    return lines[-1][:300] if lines else ''


_ERROR_LINE = re.compile(r'^\s*(?:error\b|FAILED\b|FAIL:|Traceback\b|test result: FAILED|'
                         r".*\bpanicked at\b|(?:\w+\.)*\w+(?:Error|Exception): )")


def _error_line(*streams):
    """The last line that names the failure. Cargo ends stderr with "Finished `dev` profile"
    while the error is above or on stdout, so the plain last line misled the model."""
    for stream in streams:
        lines = [line.strip() for line in str(stream or '').splitlines() if _ERROR_LINE.match(line)]
        if lines:
            return lines[-1][:300]
    return ''


def failure_message(value, status):
    """A short reason for a failed result; the full payload already travels in ``data``.

    Stringifying the whole payload here sent every failing command's output twice
    (once as JSON, once as a Python repr), doubling the context cost of test runs.
    """
    if not isinstance(value, dict):
        return str(value)
    if value.get('error') not in (None, ''):
        return str(value['error'])[:2000]
    parts = []
    if value.get('timed_out'):
        parts.append('timed out')
    if value.get('cancelled'):
        parts.append('cancelled')
    if value.get('exit_code') not in (None, 0):
        parts.append(f"exit code {value['exit_code']}")
    detail = (_error_line(value.get('stdout'), value.get('stderr'))
              or _last_line(value.get('stderr')) or _last_line(value.get('stdout')))
    if detail:
        parts.append(detail)
    return ': '.join(parts) if parts else f'{status}; see data'


def dumps(value, status=None):
    return json.dumps(normalize(value, status), ensure_ascii=False, default=str, allow_nan=False)


def payload(value):
    return normalize(value)['data']


def text(value):
    data = payload(value)
    return data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)


# Fields the model never acts on. Edit results carried three 64-hex hashes (23% of all edit
# result text); finished command reports ~380 characters of default flags each. The action
# log keeps the full result; only the conversation copy is slimmed.
_DEFAULT_FIELDS = {'dry_run': False, 'diff_truncated': False, 'tty': False, 'output_format': 'text',
                   'expected_exit_codes': [0], 'exit_code_expected': True, 'timed_out': False,
                   'cancelled': False, 'terminated': False, 'output_lost': False, 'stopped_by_request': False}
_HASH_FIELDS = ('before_sha256', 'sha256')


def for_model(value):
    """The conversation copy of a tool result, without hashes and default-valued flags."""
    envelope = normalize(value)
    data = envelope.get('data')
    if not isinstance(data, dict) or not isinstance(value, str):
        return value
    slim = {key: item for key, item in data.items()
            if key not in _HASH_FIELDS and not (key in _DEFAULT_FIELDS and item == _DEFAULT_FIELDS[key])}
    if not data.get('running') and 'terminal_size' in slim and not data.get('tty'):
        slim.pop('terminal_size')
    if slim == data and not envelope.get('effects'):
        return value
    out = dict(envelope, data=slim)
    if envelope.get('effects'):
        out['effects'] = [{k: v for k, v in effect.items() if k != 'sha256'} for effect in envelope['effects']]
    return json.dumps(out, ensure_ascii=False, default=str, allow_nan=False)


def compact(value, max_chars):
    """Trim a context copy without cutting JSON or changing the outcome."""
    envelope = dict(normalize(value))
    original = envelope['data']
    if (isinstance(original, dict) and isinstance(original.get('session_id'), str)
            and all(isinstance(original.get(key), str) and isinstance(original.get(key + '_page'), dict)
                    for key in ('stdout', 'stderr'))):
        return _compact_command(envelope, max_chars)
    source_page = (isinstance(original, dict) and isinstance(original.get('text'), str)
                   and type(original.get('offset')) is int and 'next_offset' in original)
    preview = (original['text'] if source_page else original['preview'] if isinstance(original, dict)
               and original.get('context_truncated') is True and 'preview' in original
               else text(value))
    recovery = {
        'context_truncated': True,
        'recovery': 'Use action_history to read the audited result, or file_ops(action=read) with offset or start_line for a focused source page.',
    }
    envelope['data'] = ({key: original[key] for key in
                         ('path', 'offset', 'next_offset', 'truncated', 'size_bytes') if key in original}
                        if source_page else {})
    envelope['data'].update(recovery)
    if envelope['error'] is not None:
        envelope['error'] = dict(envelope['error'])
        envelope['error']['message'] = envelope['error']['message'][:160]
    # Effects may contain unbounded command output, too. Recovery is read-only.
    if 'effects' in envelope:
        envelope['effects'] = [{'context_truncated': True}]
    def encode(count):
        envelope['data']['text' if source_page else 'preview'] = preview[:count]
        if source_page:
            envelope['data']['next_offset'] = (original['offset'] + count if count < len(preview)
                                              else original['next_offset'])
            envelope['data']['truncated'] = count < len(preview) or original.get('truncated', False)
        return json.dumps(envelope, ensure_ascii=False, default=str)
    low, high = 0, len(preview)
    while low < high:
        middle = (low + high + 1) // 2
        if len(encode(middle)) <= max_chars:
            low = middle
        else:
            high = middle - 1
    return encode(low)


def _compact_command(envelope, max_chars):
    """Keep terminal streams and rewind recovery cursors to the visible text."""
    original = envelope['data']
    data = {key: original[key] for key in ('session_id', 'running', 'exit_code', 'timed_out',
            'cancelled', 'terminated', 'cwd', 'tty', 'output_lost') if key in original}
    result = {**envelope, 'data': data}
    if result['error']:
        result['error'] = {**result['error'], 'message': result['error']['message'][:160]}
    if 'effects' in result:
        result['effects'] = [{'context_truncated': True}]
    def encode(count):
        out_count = min(len(original['stdout']), count // 2)
        err_count = min(len(original['stderr']), count - out_count)
        out_count = min(len(original['stdout']), count - err_count)
        recovery = {'session_id': original['session_id'], 'action': 'poll'}
        for key, length in (('stdout', out_count), ('stderr', err_count)):
            data[key] = original[key][:length]
            page = dict(original[key + '_page'])
            # Source cursors describe unescaped characters, not JSON bytes.
            offset = page.get('offset', 0)
            page['next_offset'] = offset + length
            page['truncated'] = length < len(original[key]) or page.get('truncated', False)
            data[key + '_page'] = page
            recovery[key + '_offset'] = offset + length
        data.update(context_truncated=True, truncated=True,
                    recovery='Read the remaining output with process_session and next_call. '
                             'Changing the command or language does not bypass output limits. '
                             'Use action_history if the session is no longer available.',
                    next_call={'name': 'process_session', 'arguments': recovery})
        return json.dumps(result, ensure_ascii=False, default=str)
    if len(encode(0)) > max_chars:
        # A tiny context slot still needs a usable cursor, not a preview of an
        # escaped JSON object. Remove redundant metadata before shortening text.
        for key in list(data):
            if key not in {'session_id', 'running', 'exit_code', 'stdout', 'stderr',
                           'stdout_page', 'stderr_page', 'output_lost', 'context_truncated', 'truncated', 'next_call'}:
                data.pop(key, None)
        original = {**original, **{key + '_page': {field: original[key + '_page'][field]
                    for field in ('offset', 'next_offset', 'truncated') if field in original[key + '_page']}
                    for key in ('stdout', 'stderr')}}
        if result['error']:
            result['error'] = {'code': result['status'], 'message': 'See audit'}
        # encode() sets recovery again; keep its compact form below.
        compact_recovery = True
    else:
        compact_recovery = False
    low, high = 0, len(original['stdout']) + len(original['stderr'])
    while low < high:
        middle = (low + high + 1) // 2
        encoded = encode(middle)
        if compact_recovery:
            data.pop('recovery', None)
            encoded = json.dumps(result, ensure_ascii=False, default=str)
        if len(encoded) <= max_chars:
            low = middle
        else:
            high = middle - 1
    encode(low)
    if compact_recovery:
        data.pop('recovery', None)
    return json.dumps(result, ensure_ascii=False, default=str)
