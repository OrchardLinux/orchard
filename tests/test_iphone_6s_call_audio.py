"""Call audio on the iPhone 6s Plus: the baseband voice card, the codec's
Voice Call profile, and the bridge that connects them while callaudiod reports
a call."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'system/defaults'
UCM2 = DEFAULTS / 'usr/share/alsa/ucm2'
CARD = UCM2 / 'conf.d/simple-card/iPhone Headphones.conf'
VOICE_CALL = UCM2 / 'Orchard/iphone-6s/VoiceCall.conf'
BASEBAND_CARD = UCM2 / 'conf.d/simple-card/iPhone Baseband.conf'
BASEBAND_VERB = UCM2 / 'Orchard/iphone-6s/Baseband.conf'
WIREPLUMBER = DEFAULTS / 'usr/share/wireplumber/wireplumber.conf.d/50-iphone-6s-profile.conf'
BRIDGE = DEFAULTS / 'usr/bin/orchard-call-audio'
UNIT = DEFAULTS / 'usr/lib/systemd/user/orchard-call-audio.service'
GENERATOR = DEFAULTS / 'usr/lib/systemd/user-generators/orchard-call-audio-generator'

BASEBAND_CAPTURE = 'alsa_input.platform-sound-baseband.Voice_Call__Baseband_Capture__source'
BASEBAND_PLAYBACK = 'alsa_output.platform-sound-baseband.Voice_Call__Baseband_Playback__sink'
EARPIECE = 'alsa_output.platform-sound-headset.Voice_Call__Earpiece__sink'
HEADPHONES_SPEAKER = 'alsa_output.platform-sound-headset.Voice_Call__Speaker__sink'
MIC = 'alsa_input.platform-sound-headset.Voice_Call__Mic__source'
HIFI_MIC = 'alsa_input.platform-sound-headset.HiFi__Mic__source'
SPEAKER = 'alsa_output.platform-sound-speaker.HiFi__Speaker__sink'
INTERNAL_SPEAKER = 'alsa_output.hw_Speaker_0'


def load_bridge():
    loader = importlib.machinery.SourceFileLoader('orchard_call_audio', str(BRIDGE))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def node(name, card, media_class):
    return {'type': 'PipeWire:Interface:Node',
            'info': {'props': {'node.name': name,
                               'api.alsa.card.name': card,
                               'media.class': media_class}}}


DUMP = [
    node(SPEAKER, 'iPhone Speaker', 'Audio/Sink'),
    node(INTERNAL_SPEAKER, 'iPhone Speaker', 'Audio/Sink/Internal'),
    node('alsa_output.platform-sound-speaker.HiFi__Speaker__sink.split', 'iPhone Speaker',
         'Stream/Output/Audio/Internal'),
    node(BASEBAND_CAPTURE, 'iPhone Baseband', 'Audio/Source'),
    node(BASEBAND_PLAYBACK, 'iPhone Baseband', 'Audio/Sink'),
    node(EARPIECE, 'iPhone Headphones', 'Audio/Sink'),
    node(HEADPHONES_SPEAKER, 'iPhone Headphones', 'Audio/Sink'),
    node(MIC, 'iPhone Headphones', 'Audio/Source'),
    node(HIFI_MIC, 'iPhone Headphones', 'Audio/Source'),
    {'type': 'PipeWire:Interface:Node',
     'info': {'props': {'node.name': 'no-card-node', 'media.class': 'Audio/Sink'}}},
]


class VoiceCallProfile(unittest.TestCase):
    def test_the_card_offers_the_voice_call_profile(self):
        text = CARD.read_text()
        self.assertIn('File "/Orchard/iphone-6s/HiFi.conf"', text)
        self.assertIn('File "/Orchard/iphone-6s/VoiceCall.conf"', text)

    def test_the_earpiece_uses_its_switch_and_real_mixer_control(self):
        text = VOICE_CALL.read_text()
        self.assertIn('name=\'Earpiece Switch\' on', text)
        self.assertIn('PlaybackMixerElem "Receiver"', text)
        # "Receiver Playback Volume" is not a control on the CS42L71.
        self.assertNotIn('PlaybackMixerElem "Receiver Playback Volume"', text)
        self.assertNotIn('PlaybackMixerElem "Receiver Switch"', text)

    def test_the_microphone_uses_the_call_boost_pcm(self):
        device = VOICE_CALL.read_text().split('SectionDevice."Mic"', 1)[1]
        self.assertIn('CapturePCM "iphone6s_callmic:${CardId}"', device)
        self.assertNotIn('CaptureMixerElem', device)

    def test_the_call_boost_is_higher_than_hifi_and_has_its_own_control(self):
        text = (VOICE_CALL.parent / 'HiFi.conf').read_text()
        hifi = text.split('pcm.iphone6s_mic {', 1)[1].split('pcm.iphone6s_callmic {', 1)[0]
        call = text.split('pcm.iphone6s_callmic {', 1)[1].split('\n\t}', 1)[0]
        self.assertIn('name "Mic Boost Capture Volume"', hifi)
        self.assertRegex(hifi, r'max_dB\s+26\.0\b')
        self.assertIn('name "Call Mic Boost Capture Volume"', call)
        self.assertRegex(call, r'max_dB\s+36\.0\b')
        self.assertRegex(call, r'min_dB\s+-0\.25\b')
        self.assertRegex(call, r'resolution\s+37\b')


class BasebandCard(unittest.TestCase):
    def test_the_card_file_is_found_by_the_driver_and_offers_a_call_verb(self):
        text = BASEBAND_CARD.read_text()
        self.assertIn('Syntax 4', text)
        self.assertIn('SectionUseCase."Voice Call"', text)
        self.assertIn('File "/Orchard/iphone-6s/Baseband.conf"', text)

    def test_both_directions_state_the_wideband_vocoder_rate_and_stereo_slots(self):
        text = BASEBAND_VERB.read_text()
        self.assertEqual(text.count('PlaybackPCM "hw:${CardId},0"'), 1)
        self.assertEqual(text.count('CapturePCM "hw:${CardId},0"'), 1)
        for key in ('PlaybackChannels', 'CaptureChannels'):
            self.assertRegex(text, rf'(?m)^\s*{key}\s+2\s*$')
        for key in ('PlaybackRate', 'CaptureRate'):
            match = __import__('re').search(rf'(?m)^\s*{key}\s+(\d+)\s*$', text)
            self.assertIsNotNone(match, key)
            # The modem clocks the voice link at 16 kHz; opening it at 8 kHz
            # ran it at half the modem's rate and shifted the pitch both ways.
            self.assertEqual(int(match.group(1)), 16000, key)


class WirePlumberProfile(unittest.TestCase):
    def test_hifi_stays_the_default_profile_outside_a_call(self):
        text = WIREPLUMBER.read_text()
        self.assertIn('api.alsa.card.name = "iPhone Headphones"', text)
        self.assertRegex(text, r'priorities\s*=\s*\[\s*"HiFi"\s*\]')

    def test_call_routes_start_at_full_volume_and_the_baseband_at_16khz(self):
        text = WIREPLUMBER.read_text()
        self.assertIn('monitor.alsa.rules = [', text)
        self.assertIn('device.routes.default-sink-volume = 1.0', text)
        self.assertIn('audio.rate = 16000', text)
        self.assertIn('api.alsa.card.name = "iPhone Baseband"', text)

    def test_the_baseband_cannot_outrank_the_codec_as_graph_driver(self):
        text = WIREPLUMBER.read_text()
        baseband_rule = text.rsplit('api.alsa.card.name = "iPhone Baseband"', 1)[1]
        self.assertRegex(baseband_rule, r'(?m)^\s*priority\.driver\s*=\s*1\s*$')


def fake_process(command):
    process = mock.Mock()
    process.command = command
    process.poll.return_value = None
    return process


class BridgeNodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_bridge()

    def test_nodes_only_include_card_level_sink_and_source(self):
        nodes = self.mod.audio_nodes(DUMP)
        self.assertEqual(nodes[('iPhone Speaker', 'Audio/Sink')], [SPEAKER])
        self.assertEqual(nodes[('iPhone Headphones', 'Audio/Sink')], [EARPIECE, HEADPHONES_SPEAKER])
        self.assertEqual(nodes[('iPhone Baseband', 'Audio/Source')], [BASEBAND_CAPTURE])
        self.assertNotIn(INTERNAL_SPEAKER, [name for names in nodes.values() for name in names])
        self.assertNotIn('no-card-node', [name for names in nodes.values() for name in names])
        self.assertEqual(self.mod.audio_nodes({'not': 'a list'}), {})
        nodes, ids = self.mod.audio_nodes_and_ids(
            [dict(node(BASEBAND_PLAYBACK, 'iPhone Baseband', 'Audio/Sink'), id=53)])
        self.assertEqual(nodes[('iPhone Baseband', 'Audio/Sink')], [BASEBAND_PLAYBACK])
        self.assertEqual(ids[BASEBAND_PLAYBACK], 53)

    def test_call_routing_follows_earpiece_speaker_and_mic_switches(self):
        nodes = self.mod.audio_nodes(DUMP)
        downlink, uplink = self.mod.call_specs(nodes, False, True)
        self.assertEqual(downlink, (BASEBAND_CAPTURE, EARPIECE))
        self.assertEqual(uplink, (MIC, BASEBAND_PLAYBACK))
        downlink, uplink = self.mod.call_specs(nodes, True, True)
        self.assertEqual(downlink, (BASEBAND_CAPTURE, SPEAKER))
        self.assertEqual(uplink, (MIC, BASEBAND_PLAYBACK))
        self.assertEqual(self.mod.call_specs(nodes, False, False), ((BASEBAND_CAPTURE, EARPIECE), None))

    def test_without_the_baseband_card_nothing_is_routed(self):
        nodes = self.mod.audio_nodes([obj for obj in DUMP
                                      if obj.get('info', {}).get('props', {}).get('api.alsa.card.name')
                                      != 'iPhone Baseband'])
        self.assertEqual(self.mod.call_specs(nodes, False, True), (None, None))


class BridgeStateMachine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_bridge()

    def setUp(self):
        self.bridge = self.mod.Bridge()
        self.bridge.busctl = self.bridge.pw_dump = self.bridge.pw_loopback = 'tool'
        self.bridge.wpctl = 'tool'
        self.nodes = self.mod.audio_nodes(DUMP)
        self.bridge.node_ids = {BASEBAND_PLAYBACK: 53}
        self.running = True
        self.state = (1, 0, 1)
        self.bridge.callaudiod_running = lambda: self.running
        self.bridge.read_state = lambda: self.state
        self.bridge.read_call_active = lambda: None
        self.bridge.discover_nodes = lambda: self.nodes
        self.processes = []
        self.popen = mock.patch.object(self.mod.subprocess, 'Popen',
                                       side_effect=self.start).start()
        self.run = mock.patch.object(
            self.mod.subprocess, 'run',
            return_value=subprocess.CompletedProcess([], 0, '', '')).start()
        self.addCleanup(mock.patch.stopall)

    def start(self, command, **kwargs):
        process = fake_process(command)
        self.processes.append(process)
        return process

    def argument(self, process, option):
        return process.command[process.command.index(option) + 1]

    def test_call_starts_uplink_clock_before_downlink_loops(self):
        self.bridge.tick()
        # The first tick starts only the uplink, so the microphone drives the
        # graph clock before the earpiece playback joins it.
        self.assertEqual(len(self.processes), 1)
        self.assertEqual(set(self.bridge.loops), {'uplink'})
        uplink = self.processes[0]
        self.assertEqual(self.argument(uplink, '-C'), MIC)
        self.assertEqual(self.argument(uplink, '-P'), BASEBAND_PLAYBACK)
        self.assertEqual(self.argument(uplink, '-n'), 'orchard-call-uplink')
        self.bridge.tick()
        self.assertEqual(len(self.processes), 2)
        downlink = self.processes[1]
        self.assertEqual(self.argument(downlink, '-C'), BASEBAND_CAPTURE)
        self.assertEqual(self.argument(downlink, '-P'), EARPIECE)
        self.assertEqual(self.argument(downlink, '-n'), 'orchard-call-downlink')
        # Steady call state does not restart anything.
        self.bridge.tick()
        self.assertEqual(len(self.processes), 2)
        self.assertEqual(self.bridge.loops['downlink']['process'], downlink)

    def test_downlink_is_held_until_the_call_is_active(self):
        self.bridge.read_call_active = lambda: False
        self.bridge.tick()
        self.assertEqual(set(self.bridge.loops), {'uplink'})
        self.assertEqual(len(self.processes), 1)
        self.assertEqual(self.argument(self.processes[0], '-C'), MIC)
        self.assertEqual(self.argument(self.processes[0], '-P'), BASEBAND_PLAYBACK)
        # Still dialing or ringing: no downlink loop.
        self.bridge.tick()
        self.assertEqual(len(self.processes), 1)

        self.bridge.read_call_active = lambda: True
        self.bridge.tick()
        self.assertEqual(set(self.bridge.loops), {'downlink', 'uplink'})
        self.assertEqual(len(self.processes), 2)
        downlink = self.processes[1]
        self.assertEqual(self.argument(downlink, '-C'), BASEBAND_CAPTURE)
        self.assertEqual(self.argument(downlink, '-P'), EARPIECE)

        # A held or waiting call silences the downlink, keeping the uplink.
        self.bridge.read_call_active = lambda: False
        self.bridge.tick()
        self.assertEqual(set(self.bridge.loops), {'uplink'})
        self.assertTrue(downlink.terminate.called)

    def test_a_failed_call_state_query_keeps_a_held_downlink_held(self):
        answers = [False, None, None, True]
        self.bridge.read_call_active = lambda: answers.pop(0) if answers else None
        self.bridge.tick()
        self.bridge.tick()
        self.bridge.tick()
        self.assertEqual(set(self.bridge.loops), {'uplink'})
        self.assertEqual(len(self.processes), 1)
        self.bridge.tick()
        self.assertEqual(set(self.bridge.loops), {'downlink', 'uplink'})

    def test_the_uplink_sink_is_unmuted_at_full_volume_once(self):
        self.bridge.tick()
        self.bridge.tick()
        calls = [call.args[0] for call in self.run.call_args_list]
        self.assertIn(['tool', 'set-mute', '53', '0'], calls)
        self.assertIn(['tool', 'set-volume', '53', '1.0'], calls)
        # Steady call state does not keep rewriting the volume.
        self.bridge.tick()
        self.assertEqual(len(self.run.call_args_list), 2)

    def test_muting_does_not_touch_the_baseband_sink_volume(self):
        self.state = (1, 0, 0)
        self.bridge.tick()
        self.run.assert_not_called()

    def test_the_speaker_switch_redirects_only_the_downlink(self):
        self.bridge.tick()
        self.bridge.tick()
        downlink = self.bridge.loops['downlink']['process']
        uplink = self.bridge.loops['uplink']['process']
        self.state = (1, 1, 1)
        self.bridge.tick()
        self.assertTrue(downlink.terminate.called)
        self.assertEqual(len(self.processes), 3)
        new_downlink = self.processes[2]
        self.assertEqual(self.argument(new_downlink, '-P'), SPEAKER)
        self.assertEqual(self.bridge.loops['uplink']['process'], uplink)

    def test_muting_stops_only_the_uplink_loop(self):
        self.bridge.tick()
        self.bridge.tick()
        downlink = self.bridge.loops['downlink']['process']
        uplink = self.bridge.loops['uplink']['process']
        self.state = (1, 0, 0)
        self.bridge.tick()
        self.assertTrue(uplink.terminate.called)
        self.assertFalse(downlink.terminate.called)
        self.assertEqual(set(self.bridge.loops), {'downlink'})
        self.state = (1, 0, 1)
        self.bridge.tick()
        self.assertEqual(len(self.processes), 3)
        self.assertEqual(set(self.bridge.loops), {'downlink', 'uplink'})

    def test_ending_the_call_or_losing_callaudiod_stops_every_loop(self):
        self.bridge.tick()
        self.bridge.tick()
        self.state = (0, 0, 1)
        self.bridge.tick()
        self.assertEqual(self.bridge.loops, {})
        self.assertTrue(all(process.terminate.called for process in self.processes))

        self.state = (1, 0, 1)
        self.bridge.tick()
        self.assertEqual(set(self.bridge.loops), {'uplink'})
        self.bridge.tick()
        self.assertEqual(set(self.bridge.loops), {'downlink', 'uplink'})
        self.running = False
        self.bridge.tick()
        self.assertEqual(self.bridge.loops, {})
        self.assertTrue(all(process.terminate.called for process in self.processes))

    def test_an_exited_loop_is_replaced(self):
        self.bridge.tick()
        self.bridge.tick()
        downlink = self.bridge.loops['downlink']['process']
        downlink.poll.return_value = 1
        self.bridge.tick()
        self.assertEqual(len(self.processes), 3)
        self.assertTrue(self.bridge.loops['downlink']['process'] is self.processes[2])

    def test_waiting_without_the_baseband_card_keeps_no_loops(self):
        self.nodes = self.mod.audio_nodes([obj for obj in DUMP
                                           if obj.get('info', {}).get('props', {}).get('api.alsa.card.name')
                                           != 'iPhone Baseband'])
        self.bridge.tick()
        self.assertEqual(self.bridge.loops, {})
        self.assertEqual(self.processes, [])


class BridgeTools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_bridge()

    def test_busctl_output_is_parsed(self):
        bridge = self.mod.Bridge()
        with mock.patch.object(self.mod.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, 'u 1\nu 0\nu 1\n', '')
            self.assertEqual(bridge.read_state(), (1, 0, 1))
            run.return_value = subprocess.CompletedProcess([], 0, 'u 1\n', '')
            self.assertIsNone(bridge.read_state())
            run.return_value = subprocess.CompletedProcess([], 1, '', 'no such name')
            self.assertIsNone(bridge.read_state())

    def test_callaudiod_presence_comes_from_the_bus_list(self):
        bridge = self.mod.Bridge()
        bridge.busctl = 'busctl'
        with mock.patch.object(self.mod.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess(
                [], 0, 'org.freedesktop.DBus 1 dbus - - - -\n'
                'org.mobian_project.CallAudio 2425 callaudiod tablet :1.75 user@1000.service - -\n', '')
            self.assertTrue(bridge.callaudiod_running())
            run.return_value = subprocess.CompletedProcess([], 0, 'org.freedesktop.DBus 1 dbus - - - -\n', '')
            self.assertFalse(bridge.callaudiod_running())
            run.return_value = subprocess.CompletedProcess([], 1, '', 'error')
            self.assertFalse(bridge.callaudiod_running())

    def test_modem_call_state_is_read_through_the_voice_interface(self):
        bridge = self.mod.Bridge()
        bridge.busctl = 'busctl'
        call1 = '/org/freedesktop/ModemManager1/Call/1'
        call2 = '/org/freedesktop/ModemManager1/Call/2'

        def objects(calls):
            return json.dumps({'type': 'a{oa{sa{sv}}}', 'data': [{
                '/org/freedesktop/ModemManager1/Modem/0': {
                    'org.freedesktop.ModemManager1.Modem.Voice': {
                        'Calls': {'type': 'ao', 'data': calls}}}}]})

        states = {call1: 2, call2: 4}
        fail_get = set()

        def fake_run(args, **kwargs):
            if 'GetManagedObjects' in args:
                return subprocess.CompletedProcess([], 0, objects(list(states)), '')
            path = args[5]
            if path in fail_get or path not in states:
                return subprocess.CompletedProcess([], 1, '', 'no call')
            payload = json.dumps({'type': 'v', 'data': [
                {'type': 'i', 'data': states[path]}]})
            return subprocess.CompletedProcess([], 0, payload, '')

        with mock.patch.object(self.mod.subprocess, 'run', side_effect=fake_run) as run:
            self.assertTrue(bridge.read_call_active())
            command = run.call_args.args[0]
            self.assertIn('Get', command)
            self.assertEqual(command[-2:],
                             ['org.freedesktop.ModemManager1.Call', 'State'])
            states[call2] = 3
            self.assertFalse(bridge.read_call_active())
            fail_get.add(call1)
            fail_get.add(call2)
            self.assertIsNone(bridge.read_call_active())
            fail_get.clear()
            states.clear()
            self.assertIsNone(bridge.read_call_active())

            run.side_effect = None
            run.return_value = subprocess.CompletedProcess([], 1, '', 'no bus')
            self.assertIsNone(bridge.read_call_active())
            run.return_value = subprocess.CompletedProcess([], 0, 'not json', '')
            self.assertIsNone(bridge.read_call_active())

    def test_monitor_watches_properties_and_callaudiod_owner(self):
        bridge = self.mod.Bridge()
        bridge.busctl = 'busctl'
        command = bridge.monitor_command()
        self.assertEqual(command[:4], ['busctl', '--user', 'monitor', '--json=short'])
        matches = [command[i + 1] for i, arg in enumerate(command) if arg == '--match']
        self.assertEqual(len(matches), 2)
        self.assertIn("path='/org/mobian_project/CallAudio'", matches[0])
        self.assertIn("interface='org.freedesktop.DBus.Properties'", matches[0])
        self.assertIn("member='NameOwnerChanged'", matches[1])
        self.assertIn("arg0='org.mobian_project.CallAudio'", matches[1])

    def test_properties_changed_updates_cached_state_without_a_query(self):
        bridge = self.mod.Bridge()
        bridge.last_state = (1, 0, 1)
        bridge.callaudiod_owner = ':1.75'
        applied = []
        bridge.apply_call_state = applied.append
        with mock.patch.object(self.mod.subprocess, 'run') as run:
            handled = bridge.handle_signal({
                'type': 'signal', 'sender': ':1.75',
                'path': '/org/mobian_project/CallAudio',
                'interface': 'org.freedesktop.DBus.Properties',
                'member': 'PropertiesChanged',
                'payload': {'type': 'sa{sv}s', 'data': [
                    'org.mobian_project.CallAudio',
                    {'AudioMode': {'type': 'u', 'data': 0},
                     'SpeakerState': {'type': 'u', 'data': 1}},
                    []]},
            })
            self.assertTrue(handled)
            self.assertEqual(applied, [(0, 1, 1)])
            run.assert_not_called()

            # A stale sender cannot change the cached call state.
            handled = bridge.handle_signal({
                'type': 'signal', 'sender': ':1.99',
                'path': '/org/mobian_project/CallAudio',
                'interface': 'org.freedesktop.DBus.Properties',
                'member': 'PropertiesChanged',
                'payload': {'type': 'sa{sv}s', 'data': [
                    'org.mobian_project.CallAudio',
                    {'AudioMode': {'type': 'u', 'data': 1}}, []]},
            })
            self.assertFalse(handled)
            self.assertEqual(applied, [(0, 1, 1)])

    def test_invalidated_properties_are_read_back_once(self):
        bridge = self.mod.Bridge()
        bridge.last_state = (1, 0, 1)
        bridge.callaudiod_owner = ':1.75'
        applied = []
        bridge.apply_call_state = applied.append
        with mock.patch.object(self.mod.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, 'u 1\nu 0\nu 0\n', '')
            handled = bridge.handle_signal({
                'type': 'signal', 'sender': ':1.75',
                'path': '/org/mobian_project/CallAudio',
                'interface': 'org.freedesktop.DBus.Properties',
                'member': 'PropertiesChanged',
                'payload': {'type': 'sa{sv}s', 'data': [
                    'org.mobian_project.CallAudio', {}, ['MicState']]},
            })
            self.assertTrue(handled)
            self.assertEqual(applied, [(1, 0, 0)])
            run.assert_called_once()

    def test_name_owner_changed_tracks_callaudiod_start_and_stop(self):
        bridge = self.mod.Bridge()
        applied = []
        bridge.apply_call_state = applied.append
        with mock.patch.object(bridge, 'read_state', return_value=(1, 1, 1)):
            handled = bridge.handle_signal({
                'type': 'signal', 'sender': 'org.freedesktop.DBus',
                'path': '/org/freedesktop/DBus',
                'interface': 'org.freedesktop.DBus',
                'member': 'NameOwnerChanged',
                'payload': {'type': 'sss', 'data': [
                    'org.mobian_project.CallAudio', '', ':1.75']},
            })
        self.assertTrue(handled)
        self.assertEqual(bridge.callaudiod_owner, ':1.75')
        self.assertEqual(applied, [(1, 1, 1)])

        bridge.last_state = (1, 1, 1)
        bridge.handle_signal({
            'type': 'signal', 'sender': 'org.freedesktop.DBus',
            'path': '/org/freedesktop/DBus',
            'interface': 'org.freedesktop.DBus',
            'member': 'NameOwnerChanged',
            'payload': {'type': 'sss', 'data': [
                'org.mobian_project.CallAudio', ':1.75', '']},
        })
        self.assertIsNone(bridge.callaudiod_owner)
        self.assertIsNone(bridge.last_state)

    def test_the_bridge_requires_its_tools(self):
        bridge = self.mod.Bridge()
        bridge.busctl = bridge.pw_dump = bridge.pw_loopback = None
        bridge.wpctl = None
        self.assertFalse(bridge.check_tools())


class CallAudioUnits(unittest.TestCase):
    def test_the_user_unit_runs_the_bridge_and_restarts_it(self):
        text = UNIT.read_text()
        self.assertIn('ExecStart=/usr/bin/orchard-call-audio\n', text)
        self.assertIn('ConditionFileIsExecutable=/usr/bin/orchard-call-audio\n', text)
        self.assertIn('Restart=on-failure\n', text)
        self.assertNotIn('[Install]', text)

    def test_the_generator_enables_it_only_on_the_baseband_voice_card(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'root'
            output = Path(directory) / 'out'
            binary = root / 'usr/bin/orchard-call-audio'
            binary.parent.mkdir(parents=True)
            binary.write_text('#!/bin/sh' + chr(10))
            binary.chmod(0o755)
            node = root / 'proc/device-tree/sound-baseband'
            node.mkdir(parents=True)
            compatible = node / 'compatible'
            name = node / 'simple-audio-card,name'
            env = {**os.environ, 'ORCHARD_CALL_AUDIO_ROOT': str(root)}
            nul = bytes([0])

            def generate():
                subprocess.run(['sh', str(GENERATOR), str(output)], check=True,
                               timeout=10, env=env)
                return output / 'default.target.wants/orchard-call-audio.service'

            # No baseband sound card (and no node at all): nothing to enable.
            self.assertFalse(generate().exists())
            compatible.write_bytes(b'apple,s8000' + nul + b'apple,n66' + nul)
            self.assertFalse(generate().exists())

            # simple-audio-card needs the baseband card name, not just the
            # compatible: another simple card on the board is not the modem.
            compatible.write_bytes(b'apple,s8000' + nul + b'simple-audio-card' + nul + b'apple,n66' + nul)
            self.assertFalse(generate().exists())
            name.write_bytes(b'iPhone Speaker' + nul)
            self.assertFalse(generate().exists())
            name.write_bytes(b'iPhone Baseband' + nul)
            link = generate()
            self.assertEqual(str(link.readlink()), '/usr/lib/systemd/user/orchard-call-audio.service')
            link.unlink()

            # apple,s8000-baseband names the codec node, not sound-baseband.
            name.unlink()
            compatible.write_bytes(b'apple,s8000' + nul + b'apple,s8000-baseband' + nul + b'apple,n66' + nul)
            self.assertFalse(generate().exists())

            binary.unlink()
            self.assertFalse(generate().exists())

    def test_the_bridge_and_generator_are_executable(self):
        self.assertTrue(BRIDGE.stat().st_mode & stat.S_IXUSR)
        self.assertTrue(GENERATOR.stat().st_mode & stat.S_IXUSR)
        self.assertEqual(BRIDGE.read_text().splitlines()[0], '#!/usr/bin/env python3')
        self.assertEqual(GENERATOR.read_text().splitlines()[0], '#!/bin/sh')
        subprocess.run(['sh', '-n', str(GENERATOR)], check=True, timeout=10)
        subprocess.run(['python3', '-m', 'py_compile', str(BRIDGE)], check=True, timeout=10)
        cache = BRIDGE.parent / '__pycache__'
        if cache.exists():
            __import__('shutil').rmtree(cache)


if __name__ == '__main__':
    unittest.main()
