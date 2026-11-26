"""Microphone transcription with faster-whisper and playback with Piper."""

import io
import os
import wave

from . import JarvisError
from .config import Settings


class Voice:
    def __init__(self, settings: Settings):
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

        self.recognizer = speech_recognition.Recognizer()
        self.wait_timeout = speech_recognition.WaitTimeoutError
        try:
            self.whisper = WhisperModel(str(whisper_dir), device="cpu", compute_type="int8", local_files_only=True)
            self.piper = PiperVoice.load(str(piper_file))
            self.microphone = speech_recognition.Microphone()
            with self.microphone as source:
                self.recognizer.adjust_for_ambient_noise(source, duration=0.6)
        except (AssertionError, OSError, RuntimeError, ValueError) as error:
            raise JarvisError(f"Could not set up local voice input and output. {error}") from error

    def listen(self) -> str:
        try:
            with self.microphone as source:
                audio = self.recognizer.listen(source, timeout=7, phrase_time_limit=16)
        except self.wait_timeout:
            return ""
        wav = audio.get_wav_data(convert_rate=16000, convert_width=2)
        segments, _ = self.whisper.transcribe(io.BytesIO(wav), beam_size=1, vad_filter=True)
        return " ".join(segment.text.strip() for segment in segments).strip()

    def speak(self, text: str) -> None:
        import winsound

        with io.BytesIO() as audio:
            with wave.open(audio, "wb") as wav:
                self.piper.synthesize_wav(text, wav)
            winsound.PlaySound(audio.getvalue(), winsound.SND_MEMORY)
