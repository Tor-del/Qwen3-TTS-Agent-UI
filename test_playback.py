import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from desktop_preferences import load_output, save_output
from playback import OutputDevice, Playback


class PlaybackTests(unittest.TestCase):
    def test_explicit_output_persists_without_using_a_portaudio_index(self):
        selected = OutputDevice('Windows WASAPI', 'Headphones')
        opened = []

        def raw_output(**kwargs):
            opened.append(kwargs['device'])
            return SimpleNamespace(close=lambda: None)

        output = lambda name, host: dict(name=name, hostapi=host, max_output_channels=2)
        sounddevice = SimpleNamespace(PortAudioError=RuntimeError, RawOutputStream=raw_output,
                                      WasapiSettings=lambda **settings: settings,
                                      query_hostapis=lambda: [dict(name='Windows WASAPI'), dict(name='MME')],
                                      query_devices=lambda: [output('Speakers', 0), output('Headphones', 1),
                                                             output('Headphones', 0)])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'desktop.json'
            self.assertIsNone(load_output(path))
            save_output(path, selected)
            self.assertEqual(load_output(path), selected)
            with patch.dict('sys.modules', {'sounddevice': sounddevice}), patch('playback.sys.platform', 'win32'):
                Playback(load_output(path)).close()
                sounddevice.query_devices = lambda: [output('Headphones', 0), output('Speakers', 0)]
                Playback(load_output(path)).close()
                sounddevice.query_devices = lambda: [output('Speakers', 0)]
                with self.assertRaisesRegex(RuntimeError, 'Audio output unavailable'):
                    Playback(load_output(path))
            save_output(path, None)
            self.assertIsNone(load_output(path))
        self.assertEqual(opened, [2, 0])

    def test_windows_falls_back_after_open_and_start_failures(self):
        class OutputError(Exception):
            pass

        names = ('Windows WASAPI', 'MME', 'Windows DirectSound', 'Windows WDM-KS')
        attempts, closed = [], []
        pcm = b'\x11\x55' * 240

        def open_output(**options):
            device = options['device']
            attempts.append(device)
            if device == 0:
                raise OutputError('Could not open WASAPI')

            def start():
                if device == 1:
                    # The callback can consume PCM before a failed start returns.
                    self.assertEqual(options['callback'].__self__.blocks.get_nowait(), pcm)
                    raise OutputError('Could not start MME')

            return SimpleNamespace(start=start, close=lambda: closed.append(device), active=True)

        sounddevice = SimpleNamespace(PortAudioError=OutputError, RawOutputStream=open_output,
                                      WasapiSettings=lambda **settings: settings,
                                      query_hostapis=lambda: [dict(name=name, default_output_device=device)
                                                               for device, name in enumerate(names)])
        with patch.dict('sys.modules', {'sounddevice': sounddevice}), patch('playback.sys.platform', 'win32'):
            playback = Playback()
            try:
                playback.push(pcm)
                self.assertEqual(playback.backend, 'Windows DirectSound')
                self.assertEqual(playback.blocks.get_nowait(), pcm)
                self.assertTrue(playback.blocks.empty())
            finally:
                playback.close()
        self.assertEqual(attempts, [0, 1, 2])
        self.assertEqual(closed, [1, 2])
