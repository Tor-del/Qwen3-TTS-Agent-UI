import queue
import sys
import threading
from array import array
from collections import Counter
from dataclasses import dataclass
from time import perf_counter

WINDOWS_OUTPUTS = ('Windows WASAPI', 'MME', 'Windows DirectSound')


@dataclass(frozen=True)
class OutputDevice:
    backend: str
    name: str
    occurrence: int = 0

    @property
    def label(self):
        serial = f' #{self.occurrence + 1}' if self.occurrence else ''
        return f'{self.name} · {self.backend}{serial}'


def output_devices():
    import sounddevice as sd

    hosts = sd.query_hostapis()
    names = Counter()
    outputs = {}
    for index, info in enumerate(sd.query_devices()):
        backend = hosts[info['hostapi']]['name']
        if info['max_output_channels'] <= 0 or (sys.platform == 'win32' and backend not in WINDOWS_OUTPUTS):
            continue
        key = backend, info['name']
        outputs[OutputDevice(*key, names[key])] = index
        names[key] += 1
    return outputs


class Playback:
    def __init__(self, output=None):
        import sounddevice as sd

        self.sd = sd
        self.blocks = queue.SimpleQueue()
        self.pending = b''
        self.first_dac = None
        self.gaps = 0
        self.finished = threading.Event()
        self.started = False
        self.failures = []
        self.options = dict(samplerate=24000, channels=1, dtype='int16', blocksize=240, latency='low',
                            callback=self.callback, finished_callback=self.finished.set)
        if output is not None:
            device = output_devices().get(output)
            if device is None:
                raise RuntimeError(f'Audio output unavailable: {output.label}. Select another output or System default.')
            self.outputs = iter([(output.backend, device)])
        elif sys.platform == 'win32':
            hosts = {host['name']: host['default_output_device'] for host in sd.query_hostapis()}
            # An unspecified device can select Windows WDM-KS, which bypasses the shared output.
            self.outputs = iter((backend, hosts[backend]) for backend in WINDOWS_OUTPUTS
                                if hosts.get(backend, -1) >= 0)
        else:
            self.outputs = iter([('Default output', None)])
        self.open_next_output()

    def open_next_output(self):
        for backend, device in self.outputs:
            try:
                settings = self.sd.WasapiSettings(auto_convert=True) if backend == 'Windows WASAPI' else None
                self.stream = self.sd.RawOutputStream(**self.options, device=device, extra_settings=settings)
                self.backend = backend
                return
            except self.sd.PortAudioError as error:
                self.failures.append(f'{backend}: {error}')
        detail = ' | '.join(self.failures) or 'No supported default output device was found.'
        raise RuntimeError(f'Could not start audio playback. {detail}')

    def callback(self, output, frames, times, status):
        size = frames * 2
        eof = False
        while len(self.pending) < size:
            try:
                block = self.blocks.get_nowait()
            except queue.Empty:
                break
            if block is None:
                eof = True
                break
            self.pending += block
        aligned = min(size, len(self.pending) // 2 * 2)
        data, self.pending = self.pending[:aligned], self.pending[aligned:]
        output[:] = data.ljust(size, b'\0')
        if self.first_dac is None:
            for index, sample in enumerate(array('h', data)):
                if abs(sample) >= 330:
                    self.first_dac = (perf_counter() + times.outputBufferDacTime - times.currentTime
                                      + index / 24000)
                    break
        if self.first_dac is not None and not eof and (status.output_underflow or len(data) < size):
            self.gaps += 1
        if eof:
            raise self.sd.CallbackStop

    def push(self, block):
        if self.started:
            if not self.stream.active:
                raise RuntimeError('The audio output stopped during playback.')
            self.blocks.put(block)
            return
        while True:
            # Keep the first block available if a driver fails after opening the stream.
            self.blocks = queue.SimpleQueue()
            self.blocks.put(block)
            self.pending = b''
            self.first_dac = None
            self.gaps = 0
            self.finished.clear()
            try:
                self.stream.start()
            except self.sd.PortAudioError as error:
                self.failures.append(f'{self.backend}: {error}')
                try:
                    self.close()
                except self.sd.PortAudioError as close_error:
                    self.failures.append(f'{self.backend} (close): {close_error}')
                self.open_next_output()
            else:
                self.started = True
                return

    def finish(self):
        self.blocks.put(None)
        if self.started and not self.finished.wait(120):
            raise TimeoutError('The audio device did not finish playback.')

    def close(self):
        if self.stream is not None:
            stream, self.stream = self.stream, None
            stream.close()
