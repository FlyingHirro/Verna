"""Spotify OAuth and playback through Spotipy (credentials stay outside chat)."""
import os
import re
import threading
from tools.toolkit_support import schema, prop, result, DATA_DIR
from tools import execution_control as execution, tool_result

SCHEMA = schema("spotify", "Spotify status/devices/search/play/pause/next/previous/volume. play verifies the requested track/context and target device through playback state; accepted alone is not proof of playback. Never claim music started when playback_verified is false. Desktop single-track requests start at that track in its album to avoid a Spotify desktop URI-list bug; subsequent album tracks may follow. Set SPOTIPY_CLIENT_ID and SPOTIPY_REDIRECT_URI first; desktop authorization uses PKCE. Playback requires an available Spotify device. Development-mode apps require the app owner to have Premium.", {
    "action": prop(enum=["status", "devices", "search", "play", "pause", "next", "previous", "volume"]),
    "query": prop(description="Track search text; play searches this when id is omitted. Omit both id and query only to resume."), "id": prop(description="Spotify track ID, spotify:track:ID or album/playlist URI"),
    "device_id": prop(), "volume": prop("integer", minimum=0, maximum=100), "limit": prop("integer"),
}, ["action"])

VERIFY_DELAYS = (0, .3, .7, 1)


def _wait(seconds):
    execution.wait(threading.Event(), seconds)


def _playback_summary(state):
    state = state or {}
    device, item = state.get('device') or {}, state.get('item') or {}
    return {'is_playing':state.get('is_playing') is True, 'progress_ms':state.get('progress_ms'),
            'device':{key:device.get(key) for key in ('id','name','is_active','is_restricted','volume_percent')},
            'item':{key:item.get(key) for key in ('uri','name')},
            'linked_from_uri':(item.get('linked_from') or {}).get('uri'),
            'album_uri':(item.get('album') or {}).get('uri'),
            'context_uri':(state.get('context') or {}).get('uri')}


def _matches_playback(state, device_id, requested):
    if not state['is_playing'] or state['device']['id'] != device_id or not state['item']['uri']:
        return False
    if requested is None:
        return True
    if requested.startswith('spotify:track:'):
        return requested in (state['item']['uri'], state['linked_from_uri'])
    if requested.startswith('spotify:album:'):
        return requested in (state['context_uri'], state['album_uri'])
    return requested == state['context_uri']


def _unconfirmed(data, message, status='incomplete'):
    data.setdefault('playback_verified', False)
    data['error'] = message
    envelope = tool_result.normalize(data, status)
    envelope['error']['retryable'] = False
    return tool_result.dumps(envelope)


def _play(client, args):
    identifier = args.get('id')
    track_request = False
    if not identifier and args.get('query'):
        tracks = client.search(q=args['query'], type='track', limit=1).get('tracks', {}).get('items', [])
        if not tracks:
            return _unconfirmed({'accepted':False}, 'No track found for the requested query.', 'error')
        identifier = tracks[0].get('uri')
        if not identifier:
            return _unconfirmed({'accepted':False}, 'Search returned no playable track URI.', 'error')
    kwargs = {}
    if identifier:
        if not isinstance(identifier, str):
            raise ValueError('Expected a Spotify track ID or track/album/playlist URI')
        if re.fullmatch(r'[A-Za-z0-9]{22}', identifier):
            identifier = 'spotify:track:' + identifier
        match = re.fullmatch(r'spotify:(track|album|playlist):[A-Za-z0-9]{22}', identifier)
        if not match:
            raise ValueError('Expected a Spotify track ID or track/album/playlist URI')
        track_request = match[1] == 'track'
        kwargs['uris' if match[1] == 'track' else 'context_uri'] = [identifier] if match[1] == 'track' else identifier

    devices = client.devices().get('devices', [])
    requested_device = args.get('device_id')
    if requested_device:
        target = next((device for device in devices if device.get('id') == requested_device), None)
    else:
        active = [device for device in devices if device.get('is_active')]
        target = active[0] if len(active) == 1 else devices[0] if len(devices) == 1 else None
    if not target or not target.get('id'):
        return _unconfirmed({'accepted':False, 'devices':devices},
            'No unambiguous available playback device. Open Spotify, call devices and select device_id.', 'blocked')
    if target.get('is_restricted'):
        return _unconfirmed({'accepted':False, 'device_id':target['id']},
            'This Spotify device restricts Web API playback commands.', 'blocked')

    kwargs['device_id'] = target['id']
    mode = 'direct'
    if track_request and str(target.get('type', '')).casefold() == 'computer':
        # Desktop clients can accept a bare URI-list command yet clear playback.
        # Use the documented album context + track offset, with real track metadata.
        metadata = client.track(identifier)
        album_uri = (metadata.get('album') or {}).get('uri')
        if not isinstance(album_uri, str) or not re.fullmatch(r'spotify:album:[A-Za-z0-9]{22}', album_uri):
            return _unconfirmed({'accepted':False,'requested_uri':identifier},
                'No valid album context was found for this track; no playback command was sent.', 'error')
        kwargs.pop('uris', None)
        kwargs.update(context_uri=album_uri, offset={'uri':identifier})
        mode = 'album_context'
    execution.check()
    client.start_playback(**kwargs)
    data = {'accepted':'play', 'device_id':target['id'], 'device_name':target.get('name'),
            'requested_uri':identifier, 'audio_output':'not_measured', 'playback_mode':mode}
    if mode == 'album_context':
        data['note'] = 'Track requested through its album. Spotify may continue with following album tracks.'
    for delay in VERIFY_DELAYS:
        execution.check()
        if delay:
            _wait(delay)
        try:
            state = _playback_summary(client.current_playback())
        except execution.OperationStopped:
            raise
        except Exception as exc:
            data['verification_error'] = type(exc).__name__
            data['verification_http_status'] = getattr(exc, 'http_status', None)
            return _unconfirmed(data, 'Spotify accepted the command but playback state could not be checked. Do not claim playback started.')
        data['observed'] = state
        if _matches_playback(state, target['id'], identifier):
            data.update(playback_verified=True, verification='spotify_playback_state')
            if state['device']['volume_percent'] == 0:
                return _unconfirmed(data, 'Requested playback is active, but the Spotify device volume is zero. Audio is not confirmed.')
            return result(data)
    return _unconfirmed(data, 'Spotify accepted the command, but the requested track/context and device were not confirmed playing. Inspect observed state; do not claim playback started or blindly resend the command.')


def _client():
    import spotipy
    from spotipy.oauth2 import SpotifyPKCE
    from spotipy.cache_handler import CacheFileHandler
    if not os.environ.get("SPOTIPY_CLIENT_ID") or not os.environ.get("SPOTIPY_REDIRECT_URI"):
        raise ValueError("Configure SPOTIPY_CLIENT_ID and SPOTIPY_REDIRECT_URI. For Spotify desktop apps use the exact callback http://127.0.0.1:8888/callback. See TOOLKIT.md.")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    auth = SpotifyPKCE(client_id=os.environ["SPOTIPY_CLIENT_ID"],
                       redirect_uri=os.environ["SPOTIPY_REDIRECT_URI"],
                       scope="user-read-playback-state user-modify-playback-state",
                       cache_handler=CacheFileHandler(cache_path=str(DATA_DIR / "spotify_pkce_token.json")),
                       open_browser=True)
    return spotipy.Spotify(auth_manager=auth, requests_timeout=15, retries=1)


def run(args):
    action = args["action"]
    if action not in {"status", "devices", "search", "play", "pause", "next", "previous", "volume"}:
        raise ValueError("unknown action")
    client = _client()
    device = args.get("device_id") or None
    if action == "status":
        return result(client.current_playback() or {"playing": False, "note": "No active playback"})
    if action == "devices":
        return result(client.devices())
    if action == "search":
        return result(client.search(q=args["query"], type="track", limit=max(1, min(10, int(args.get("limit", 5))))))
    if action == "play":
        return _play(client, args)
    elif action == "volume":
        volume = int(args["volume"])
        if not 0 <= volume <= 100:
            raise ValueError("volume must be 0..100")
        client.volume(volume, device_id=device)
    else:
        {"pause": client.pause_playback, "next": client.next_track, "previous": client.previous_track}[action](device_id=device)
    return result({"accepted": action, "device_id": device})
