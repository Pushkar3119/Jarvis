"""Run Jarvis in a terminal with text or hands-free voice input."""

import argparse
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep, time

from . import JarvisError
from .assistant import Assistant
from .automation import Servers
from .config import load_settings
from .demo import DemoDesktop, DemoModel, create_demo
from .desktop import Desktop
from .model import Action, OllamaModel
from .voice import MicrophoneUnavailable, Voice
from .voice_startup import VoiceRuntime, startup_shortcut, stop_voice, voice_status, workspace_ollama
from .wake import WakeGate, command_text, dictation_text
from .workbench import run_workbench


def _session(
    assistant: Assistant, voice: Voice | None, wake_word: str = "", runtime: VoiceRuntime | None = None,
) -> None:
    gate = WakeGate(wake_word if voice else "")
    dictating = False

    def receive(*, follow_up: bool = False) -> str:
        if voice is None:
            request = input("You: ").strip()
        else:
            if runtime is not None and runtime.should_stop():
                raise EOFError
            try:
                heard = voice.listen()
            except MicrophoneUnavailable as error:
                if runtime is None:
                    raise
                changed = runtime.update(state="microphone unavailable", problem=str(error))
                if changed and not runtime.background:
                    print(f"Jarvis: {error} Retrying.")
                gate.receive("")
                sleep(2)
                return ""
            if runtime is not None and runtime.should_stop():
                raise EOFError
            if follow_up or dictating:
                request = gate.strip_wake(heard)
            else:
                request = gate.receive(heard)
                if gate.pattern and gate.pattern.match(heard):
                    if runtime is not None:
                        runtime.update(last_wake=time())
                    if not request:
                        emit("I'm listening.")
            if request:
                print(f"You: {request}")
        if not dictating and command_text(request) in {
            "exit", "quit", "goodbye", "stop listening", "close jarvis", "exit jarvis", "quit jarvis",
        }:
            raise EOFError
        return request

    def emit(message: str) -> None:
        print(f"Jarvis: {message}")
        if voice is not None:
            try:
                voice.speak(message)
            except (OSError, RuntimeError) as error:
                if runtime is None:
                    raise
                if runtime.update(playback_problem=str(error)) and not runtime.background:
                    print(f"Jarvis: Windows audio playback failed. {error}")
            else:
                if runtime is not None and runtime.status.get("playback_problem"):
                    runtime.update(playback_problem="")

    def confirm(prompt: str) -> bool:
        emit(prompt + " Please answer yes or no.")
        answer = command_text(receive(follow_up=True))
        if answer in {"cancel", "cancel action"}:
            assistant.shutdown()
        return answer in {"yes", "y"}

    if runtime is None or not runtime.background:
        if gate.pattern:
            emit(f"Ready. Say '{wake_word}' followed by a command.")
        else:
            emit("Ready. Say or type 'quit' to exit.")
    while True:
        request = receive()
        if not request:
            continue
        phrase = command_text(request)
        if dictating and phrase not in {"stop dictation", "cancel", "cancel action"}:
            try:
                assistant.dictate(dictation_text(request))
            except (JarvisError, OSError) as error:
                emit(str(error))
            continue
        result = assistant.respond_turn(request, confirm)
        if result.status == "completed" and result.action is Action.DICTATION:
            dictating = phrase == "start dictation"
        if result.action is Action.CANCEL:
            dictating = False
        if result.status == "completed" and result.action in (Action.SHOW_TARGETS, Action.FIND_FILE, Action.PICK_FILE):
            gate.arm()
        emit(result.message)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m jarvis", description="Jarvis Local AI desktop assistant")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="run the model-free demo")
    mode.add_argument("--voice", action="store_true", help="use Whisper input and Piper playback")
    mode.add_argument("--install-startup", action="store_true", help="start voice mode automatically at Windows sign-in")
    mode.add_argument("--remove-startup", action="store_true", help="remove the Windows sign-in shortcut")
    mode.add_argument("--voice-status", action="store_true", help="show the listener and microphone status")
    mode.add_argument("--stop-voice", action="store_true", help="stop the current voice session")
    parser.add_argument("--app", action="store_true", help="open the local browser workbench")
    parser.add_argument("--background", action="store_true", help="start voice mode without a spoken launch message")
    parser.add_argument("--config", type=Path, default=Path("config.toml"), help="path to the local TOML configuration")
    args = parser.parse_args()
    if args.app and args.voice:
        parser.error("Use --app for browser text input or --voice for hands-free terminal input.")
    if args.background and not args.voice:
        parser.error("--background requires --voice.")
    if args.app and (args.install_startup or args.remove_startup or args.voice_status or args.stop_voice):
        parser.error("Voice session management uses the terminal.")

    try:
        if args.install_startup:
            load_settings(args.config)
            print(startup_shortcut(args.config))
            return 0
        if args.remove_startup:
            print(startup_shortcut(args.config, remove=True))
            return 0
        if args.voice_status:
            print(voice_status(args.config))
            return 0
        if args.stop_voice:
            print(stop_voice(args.config))
            return 0

        with ExitStack() as stack:
            runtime = stack.enter_context(VoiceRuntime(args.config, args.background)) if args.voice else None
            root = Path(stack.enter_context(TemporaryDirectory(prefix="jarvis-"))).resolve()
            if args.demo:
                settings = create_demo(root)
                model, desktop = DemoModel(), DemoDesktop()
                print("Demo mode uses sample desktop data and a temporary inbox.")
            else:
                settings = load_settings(args.config)
                model, desktop = OllamaModel(settings), Desktop()

            voice = None
            if runtime is not None:
                runtime.update(state="loading speech models", model=settings.whisper_model.name if settings.whisper_model else "")
                if args.background:
                    stack.enter_context(workspace_ollama(args.config.resolve().parent))
                voice = Voice(settings, runtime.update)
            servers = Servers(settings.projects, root)
            assistant = Assistant(model, desktop, settings, servers, voice_enabled=voice is not None)
            try:
                if args.app:
                    run_workbench(assistant, demo=args.demo, model_name="Demo router" if args.demo else settings.model)
                else:
                    _session(assistant, voice, settings.wake_word, runtime)
            finally:
                try:
                    assistant.shutdown()
                finally:
                    servers.close()
    except (EOFError, KeyboardInterrupt):
        print()
    except (JarvisError, OSError, RuntimeError) as error:
        print(f"Jarvis: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
