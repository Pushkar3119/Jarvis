"""Microphone transcription with faster-whisper and playback with Piper."""

import io
import os
import wave
from collections.abc import Callable
from time import time

from . import JarvisError
from .config import Settings


class MicrophoneUnavailable(JarvisError):
    """Windows cannot currently open or read the microphone."""


class Voice:
    def __init__(self, settings: Settings, report: Callable[..., bool] | None = None):
        if os.name != "nt":
            raise JarvisError("Voice playback requires Windows. Use the text interface here.")
        whisper_dir = settings.whisper_model
        piper_file = settings.piper_model
        if whisper_dir is None or not all(
            (whisper_dir / filename).is_file() for filename in ("model.bin", "config.json", "tokenizer.json")
        ):
            raise JarvisError("Set voice.whisper_model to a complete local faster-whisper model directory.")
        if piper_file is None or not piper_file.is_file() or not piper_file.with_suffix(".onnx.json").is_file():
            raise JarvisError("Set voice.piper_model to a local Piper .onnx file with its matching .onnx.json file.")
        try:
            import speech_recognition
            from faster_whisper import WhisperModel
            from piper import PiperVoice
        except ImportError as error:
            raise JarvisError(f"Install the voice dependencies from requirements.txt. {error}") from error

        self.speech = speech_recognition
        self.report = report
        self.microphone = None
        self.microphone_name = ""
        self.requested_microphone = settings.microphone
        self.wake_word = settings.wake_word
        self.recognizer = speech_recognition.Recognizer()
        self.recognizer.energy_threshold = 90
        self.recognizer.pause_threshold = 0.65
        self.recognizer.phrase_threshold = 0.22
        self.recognizer.non_speaking_duration = 0.35
        self.wait_timeout = speech_recognition.WaitTimeoutError
        try:
            self.whisper = WhisperModel(
                str(whisper_dir), device="cpu", compute_type="int8", cpu_threads=min(4, os.cpu_count() or 1),
                local_files_only=True,
            )
            self.piper = PiperVoice.load(str(piper_file))
        except (OSError, RuntimeError, ValueError) as error:
            raise JarvisError(f"Could not load the local speech models. {error}") from error

    def _select_microphone(self) -> None:
        microphone = self.speech.Microphone
        devices = microphone.get_pyaudio().PyAudio()
        try:
            try:
                default = devices.get_default_input_device_info()
            except OSError:
                default = None
            if self.requested_microphone:
                name = self.requested_microphone.casefold()
                available = [
                    item for index in range(devices.get_device_count())
                    if (item := devices.get_device_info_by_index(index))["maxInputChannels"] > 0
                    and name in item["name"].casefold()
                ]
                if not available:
                    raise MicrophoneUnavailable(f"Waiting for the microphone named {self.requested_microphone}.")
                preferred = next((item for item in available if item == default), available[0])
                index = preferred["index"]
            else:
                if default is None:
                    raise MicrophoneUnavailable("Waiting for a default Windows microphone.")
                preferred, index = default, None
            self.microphone = microphone(device_index=index, sample_rate=int(preferred["defaultSampleRate"]))
            self.microphone_name = preferred["name"]
        finally:
            devices.terminate()

    def listen(self, *, timeout: float = 7, phrase_limit: float = 28) -> str:
        try:
            if self.microphone is None:
                self._select_microphone()
            with self.microphone as source:
                if source.stream is None:
                    raise OSError("Windows returned no microphone stream.")
                if self.report:
                    self.report(state="listening", microphone=self.microphone_name, problem="")
                audio = self.recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_limit)
        except self.wait_timeout:
            return ""
        except (AssertionError, AttributeError, OSError, ValueError) as error:
            self.microphone = None
            raise MicrophoneUnavailable(f"Could not read the Windows microphone. {error}") from error
        if self.report:
            self.report(last_audio=time())
        return self.transcribe(audio)

    def transcribe(self, audio) -> str:
        wav = audio.get_wav_data(convert_rate=16000, convert_width=2)
        segments, _ = self.whisper.transcribe(
            io.BytesIO(wav), beam_size=3, condition_on_previous_text=False, vad_filter=True,
            hotwords=(
                f"{self.wake_word}. Take over, cancel task, switch tabs, Chrome, Brave, Gemini, ChatGPT, "
                "Google Drive, WhatsApp, Notepad, checklist, packing checklist."
            ),
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

    def speak(self, text: str) -> None:
        import winsound

        with io.BytesIO() as audio:
            with wave.open(audio, "wb") as wav:
                self.piper.synthesize_wav(text, wav)
            winsound.PlaySound(audio.getvalue(), winsound.SND_MEMORY)
