"""
================================================================
SPEECH / AUDIO - the microphone and the speaker, nothing else
================================================================
Every voice engine ends in the same place -- some samples that need to come
out of the speaker, interruptibly -- and every speech engine starts in the same
place -- the microphone while a key is held. Both live here once, so an engine
is only ever the part that is actually different.

Interrupting is the part that has to be right. Barge-in (you start talking, it
stops) only feels instant if playback checks a stop flag every few
milliseconds, and PortAudio is not thread-safe, so the flag is checked by the
thread that owns the stream rather than the stream being stopped from outside.

WHY SOUNDDEVICE AND NOT PYAUDIO

Both are PortAudio underneath. PyAudio ships compiled wheels only for the
Python versions it was built for, and on any newer one pip tries to compile it
and fails asking for Microsoft C++ Build Tools -- which is what installing on
Python 3.14 did. sounddevice carries PortAudio as a ready-made DLL in a
pure-Python wheel, so it installs on every Python version with no compiler.
"""
import io
import time
import wave
import threading

import numpy as np

RATE_STT = 16000

# Streams open right now, across threads. PortAudio's list of devices is read
# once when it starts; refreshing it (to see a headset plugged in later) means
# restarting PortAudio, which would cut off any stream still playing or
# recording. So it is only refreshed when nothing is open.
_open_streams = 0
_streams_lock = threading.Lock()

# THE SPEAKER IS KEPT OPEN BETWEEN SENTENCES.  Opening an output device costs
# most of a second on some PCs (690 ms measured on an RTX 3060 laptop, with
# PyAudio and sounddevice alike), and a voice plays a reply one sentence at a
# time. A fresh stream per sentence put that much silence between every two of
# them. So the stream stays open while sentences keep coming, and is closed
# after a few seconds with nothing to say. One reply plays at a time.
SPEAKER_IDLE_SECONDS = 4.0
_speaker = None                     # (stream, sample rate) while open
_speaker_timer = None
_speaker_lock = threading.RLock()


def _sd():
    """The audio library, imported on first use so starting the app stays fast."""
    try:
        import sounddevice
    except ImportError as e:
        raise RuntimeError("Audio needs the sounddevice package: pip install sounddevice") from e
    except OSError as e:          # the bundled PortAudio library would not load
        raise RuntimeError(f"The audio library could not start: {e}") from e
    return sounddevice


def _opened():
    global _open_streams
    with _streams_lock:
        _open_streams += 1


def _closed():
    global _open_streams
    with _streams_lock:
        _open_streams = max(0, _open_streams - 1)


def _close(stream, drain):
    """Ends a stream on every path. Leaking one per interrupted sentence used to
    exhaust the audio device pool after a dozen replies, and the process then
    died in native code with no traceback."""
    try:
        if drain:
            stream.stop()         # lets what is already queued play out
        else:
            stream.abort()        # an interruption is instant: drop what is queued
    except Exception:
        pass
    try:
        stream.close(ignore_errors=True)
    except Exception:
        pass
    _closed()


def _speaker_for(sd, rate):
    """The open output stream for this sample rate, opened if need be. Lock held."""
    global _speaker
    if _speaker is not None:
        stream, current = _speaker
        if current == rate and not stream.closed:
            return stream
        _discard_speaker(drain=True)
    # Low latency, as PyAudio used: the end of a reply finishes in ~0.1 s
    # rather than ~0.2 s. An interruption is instant either way (abort).
    stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32", latency="low")
    _opened()
    _speaker = (stream, rate)
    return stream


def _discard_speaker(drain):
    """Closes the kept-open speaker, if there is one. Lock held."""
    global _speaker
    if _speaker is not None:
        stream, _rate = _speaker
        _speaker = None
        _close(stream, drain)


def _close_speaker_later():
    """Closes the speaker once it has been idle for a while. Lock held."""
    global _speaker_timer
    if _speaker_timer is not None:
        _speaker_timer.cancel()
    timer = threading.Timer(SPEAKER_IDLE_SECONDS, lambda: _close_idle_speaker(timer))
    timer.daemon = True
    _speaker_timer = timer
    timer.start()


def _close_idle_speaker(timer):
    global _speaker_timer
    with _speaker_lock:
        if _speaker_timer is timer:          # nothing has played since it was set
            _speaker_timer = None
            _discard_speaker(drain=True)


def close_speaker():
    """Closes the speaker now instead of after the idle wait."""
    global _speaker_timer
    with _speaker_lock:
        if _speaker_timer is not None:
            _speaker_timer.cancel()
            _speaker_timer = None
        _discard_speaker(drain=True)


def play_samples(samples, rate, stop_event=None, chunk_ms=20):
    """
    Plays mono audio, returning early the moment stop_event is set.

    samples may be float32 in -1..1 or int16; anything else is converted.
    Returns True when it played to the end, False when it was stopped.
    """
    global _speaker_timer
    sd = _sd()
    data = np.asarray(samples)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if data.dtype != np.float32:
        if np.issubdtype(data.dtype, np.integer):
            data = data.astype(np.float32) / float(np.iinfo(data.dtype).max)
        else:
            data = data.astype(np.float32)
    data = np.ascontiguousarray(data)
    rate = int(rate)
    step = max(256, int(rate * chunk_ms / 1000))

    with _speaker_lock:
        if _speaker_timer is not None:
            _speaker_timer.cancel()
            _speaker_timer = None
        try:
            stream = _speaker_for(sd, rate)
            if not stream.active:
                stream.start()
            for index in range(0, len(data), step):
                if stop_event is not None and stop_event.is_set():
                    stream.abort()           # an interruption is instant: drop what is queued
                    return False
                stream.write(data[index:index + step])
            return True
        except Exception:
            _discard_speaker(drain=False)    # a broken stream is not kept for the next sentence
            raise
        finally:
            if _speaker is not None:
                _close_speaker_later()


def play_pcm16(raw_bytes, rate, stop_event=None):
    """Plays raw little-endian 16-bit mono PCM, as some cloud voices return it."""
    samples = np.frombuffer(raw_bytes, dtype="<i2")
    return play_samples(samples, rate, stop_event)


def decode(data: bytes):
    """(samples, rate) from WAV, FLAC, OGG or MP3 bytes, via libsndfile."""
    import soundfile
    samples, rate = soundfile.read(io.BytesIO(data), dtype="float32")
    return samples, rate


def play_encoded(data: bytes, stop_event=None):
    samples, rate = decode(data)
    return play_samples(samples, rate, stop_event)


def to_wav(samples, rate=RATE_STT) -> bytes:
    """Mono float32 or int16 samples as a WAV file, for uploading to a cloud engine."""
    data = np.asarray(samples)
    if data.dtype != np.int16:
        data = (np.clip(data.astype(np.float32), -1.0, 1.0) * 32767).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(rate))
        handle.writeframes(data.tobytes())
    return buffer.getvalue()


class Microphone:
    """
    Records while something says to keep going.

    record(keep_going) blocks, reading the default input device until
    keep_going() returns False, and returns float32 samples at 16 kHz.
    """

    def __init__(self):
        self._lock = threading.Lock()

    def record(self, keep_going, max_seconds=60, level=None):
        sd = _sd()
        chunk = 1024
        frames = []
        started = time.time()
        stream = sd.InputStream(samplerate=RATE_STT, channels=1, dtype="int16",
                                blocksize=chunk)
        _opened()
        try:
            stream.start()
            while keep_going() and time.time() - started < max_seconds:
                data, _overflowed = stream.read(chunk)       # an overflow just loses a block
                block = np.array(data[:, 0] if data.ndim > 1 else data, dtype=np.int16)
                frames.append(block)
                if level is not None and len(block):
                    try:
                        # int32 first: abs(-32768) does not fit in an int16.
                        level(float(np.abs(block.astype(np.int32)).max()) / 32768.0)
                    except Exception:
                        pass
        finally:
            _close(stream, drain=False)
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(frames).astype(np.float32) / 32768.0

    def record_seconds(self, seconds, level=None):
        # The clock starts at the first read, once the microphone is open:
        # opening it takes a tenth of a second or more, which would otherwise
        # come out of the recording.
        deadline = []

        def keep_going():
            if not deadline:
                deadline.append(time.time() + float(seconds))
            return time.time() < deadline[0]
        return self.record(keep_going, max_seconds=seconds + 1, level=level)


def _refresh_devices(sd):
    """Re-reads the device list, so a microphone plugged in since start appears."""
    with _streams_lock:
        if _open_streams:
            return
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass


def input_devices():
    """Names of the microphones Windows offers, each once."""
    try:
        sd = _sd()
        _refresh_devices(sd)
        hostapi = sd.default.hostapi
        names = []
        for device in sd.query_devices():
            if device.get("max_input_channels", 0) > 0 and device.get("hostapi") == hostapi \
                    and device["name"] not in names:
                names.append(device["name"])
        return names
    except Exception:
        return []
