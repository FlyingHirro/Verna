"""Playback acceptance is not evidence of the requested music playing."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from tools import spotify, tool_result, execution_control as execution

TRACK = 'A' * 22
OTHER = 'B' * 22
URI = 'spotify:track:' + TRACK


def state(uri=URI, playing=True, device='desktop', context=None, volume=79):
    return {'is_playing':playing, 'progress_ms':1234,
            'device':{'id':device,'name':'Desktop','is_active':True,'volume_percent':volume},
            'item':{'uri':uri,'name':'Requested song'}, 'context':{'uri':context} if context else None}


class SpotifyPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.devices.return_value = {'devices':[
            {'id':'desktop','name':'Desktop','is_active':True,'is_restricted':False}]}
        self.client.current_playback.return_value = state()
        self.patches = [patch.object(spotify, '_client', return_value=self.client),
                        patch.object(spotify, '_wait')]
        for value in self.patches:
            value.start()
            self.addCleanup(value.stop)

    def play(self, **args):
        return tool_result.normalize(spotify.run({'action':'play','id':TRACK,**args}))

    def test_accepted_but_no_playback_is_incomplete_and_not_retried(self):
        self.client.current_playback.return_value = None
        reply = self.play()
        self.assertEqual(reply['status'], 'incomplete')
        self.assertFalse(reply['data']['playback_verified'])
        self.assertEqual(reply['data']['accepted'], 'play')
        self.assertFalse(reply['error']['retryable'])
        self.client.start_playback.assert_called_once_with(device_id='desktop',uris=[URI])
        self.assertEqual(self.client.current_playback.call_count, len(spotify.VERIFY_DELAYS))

    def test_wrong_track_and_wrong_device_are_not_reported_as_success(self):
        for observed in (state('spotify:track:' + OTHER), state(device='phone'), state(playing=False)):
            with self.subTest(observed=observed):
                self.client.current_playback.return_value = observed
                reply = self.play()
                self.assertEqual(reply['status'], 'incomplete')
                self.assertFalse(reply['data']['playback_verified'])

    def test_state_propagation_delay_is_polled_without_resending_play(self):
        self.client.current_playback.side_effect = [state(playing=False), state()]
        reply = self.play()
        self.assertTrue(reply['ok'])
        self.assertTrue(reply['data']['playback_verified'])
        self.assertEqual(reply['data']['device_id'], 'desktop')
        self.assertEqual(reply['data']['observed']['item']['uri'], URI)
        self.assertEqual(reply['data']['audio_output'], 'not_measured')
        self.client.start_playback.assert_called_once()

    def test_query_is_searched_instead_of_silently_resuming(self):
        self.client.search.return_value = {'tracks':{'items':[{'uri':URI}]}}
        reply = self.play(id=None, query='Requested song')
        self.assertTrue(reply['ok'])
        self.client.search.assert_called_once_with(q='Requested song',type='track',limit=1)
        self.client.start_playback.assert_called_once_with(device_id='desktop',uris=[URI])

    def test_query_without_results_does_not_play_an_unrelated_song(self):
        self.client.search.return_value = {'tracks':{'items':[]}}
        reply = self.play(id=None, query='not found')
        self.assertFalse(reply['ok'])
        self.assertIs(reply['data']['accepted'], False)
        self.client.start_playback.assert_not_called()

    def test_restricted_device_is_blocked_before_command(self):
        self.client.devices.return_value['devices'][0]['is_restricted'] = True
        self.assertEqual(self.play()['status'], 'blocked')
        self.client.start_playback.assert_not_called()

    def test_missing_or_ambiguous_device_is_not_guessed(self):
        for devices in ([], [{'id':'a','is_active':False},{'id':'b','is_active':False}]):
            self.client.devices.return_value = {'devices':devices}
            self.assertEqual(self.play()['status'], 'blocked')
        self.client.start_playback.assert_not_called()

    def test_explicit_missing_device_does_not_fall_back_to_another(self):
        self.assertEqual(self.play(device_id='missing')['status'], 'blocked')
        self.client.start_playback.assert_not_called()

    def test_relinked_track_and_context_uris_are_verified(self):
        linked = state('spotify:track:' + OTHER)
        linked['item']['linked_from'] = {'uri':URI}
        self.client.current_playback.return_value = linked
        self.assertTrue(self.play()['ok'])
        for kind in ('album','playlist'):
            context = 'spotify:' + kind + ':' + TRACK
            self.client.current_playback.return_value = state(context=context)
            self.assertTrue(self.play(id=context)['ok'])
            self.assertEqual(self.client.start_playback.call_args.kwargs['context_uri'], context)

    def test_verification_error_preserves_acceptance_without_leaking_error_body(self):
        self.client.current_playback.side_effect = ValueError('PRIVATE SERVER TOKEN')
        reply = self.play()
        self.assertEqual(reply['status'], 'incomplete')
        self.assertEqual(reply['data']['accepted'], 'play')
        self.assertNotIn('PRIVATE', json.dumps(reply))
        self.client.start_playback.assert_called_once()

    def test_cancel_during_verification_does_not_repeat_command(self):
        event = threading.Event()
        self.client.current_playback.return_value = None
        def cancel(_):
            event.set()
            execution.check()
        spotify._wait.side_effect = cancel
        with execution.scope(execution.ExecutionControl(event)):
            with self.assertRaises(execution.OperationStopped):
                self.play()
        self.client.start_playback.assert_called_once()

    def test_zero_volume_is_not_claimed_as_audible_success(self):
        self.client.current_playback.return_value = state(volume=0)
        reply = self.play()
        self.assertEqual(reply['status'], 'incomplete')
        self.assertTrue(reply['data']['playback_verified'])
        self.assertIn('volume is zero', reply['error']['message'])

    def test_resume_without_id_or_query_still_works(self):
        reply = self.play(id=None)
        self.assertTrue(reply['ok'])
        self.client.search.assert_not_called()
        self.client.start_playback.assert_called_once_with(device_id='desktop')

    def test_desktop_track_uses_album_and_exact_track_offset(self):
        self.client.devices.return_value['devices'][0]['type'] = 'Computer'
        album = 'spotify:album:' + OTHER
        self.client.track.return_value = {'uri':URI,'album':{'uri':album}}
        reply = self.play()
        self.assertTrue(reply['ok'])
        self.assertEqual(reply['data']['playback_mode'], 'album_context')
        self.client.track.assert_called_once_with(URI)
        self.client.start_playback.assert_called_once_with(
            device_id='desktop',context_uri=album,offset={'uri':URI})

    def test_desktop_missing_album_does_not_send_a_different_or_unverifiable_track(self):
        self.client.devices.return_value['devices'][0]['type'] = 'Computer'
        self.client.track.return_value = {'album':{}}
        reply = self.play()
        self.assertEqual(reply['status'], 'error')
        self.assertIs(reply['data']['accepted'], False)
        self.client.start_playback.assert_not_called()

    def test_read_only_search_and_status_remain_compatible(self):
        self.client.search.return_value = {'tracks':{'items':[]}}
        self.assertEqual(json.loads(spotify.run({'action':'search','query':'x'})), {'tracks':{'items':[]}})
        self.assertEqual(json.loads(spotify.run({'action':'status'}))['is_playing'], True)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
