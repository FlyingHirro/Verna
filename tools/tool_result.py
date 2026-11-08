"""Versioned result contract at the execution boundary; legacy tools are adapted here."""
import json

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
            if text.startswith(('blocked:', 'url bloqueada:', 'pasta inválida: fora do escopo')) or 'is not available to you' in text:
                status = 'blocked'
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
                                  'download interrompido:')) or 'não está instalado. rode:' in text:
                status = 'error'
    if status not in STATUSES:
        raise ValueError('Unknown tool result status')
    error = None if status == 'ok' else {
        'code': status, 'message': str(value.get('error', value) if isinstance(value, dict) else value),
        # Unknown external effects must be checked before retrying a timed-out operation.
        'retryable': False if status in {'blocked', 'declined', 'cancelled'} else None,
    }
    return {'result_version': 1, 'ok': status == 'ok', 'status': status, 'data': value, 'error': error}


def dumps(value, status=None):
    return json.dumps(normalize(value, status), ensure_ascii=False, default=str, allow_nan=False)


def payload(value):
    return normalize(value)['data']


def text(value):
    data = payload(value)
    return data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)
