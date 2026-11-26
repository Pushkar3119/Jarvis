"""Run Jarvis in a terminal with text or hands-free voice input."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from . import JarvisError
from .assistant import Assistant
from .automation import Servers
from .config import load_settings
from .demo import DemoDesktop, DemoModel, create_demo
from .desktop import Desktop
from .model import Action, OllamaModel
from .voice import Voice
from .wake import WakeGate, command_text, dictation_text
from .workbench import run_workbench


def _session(assistant: Assistant, voice: Voice | None, wake_word: str = "") -> None:
    gate = WakeGate(wake_word if voice else "")
    dictating = False

    def receive(*, follow_up: bool = False) -> str:
        if voice is None:
            request = input("You: ").strip()
        else:
            heard = voice.listen()
            request = gate.strip_wake(heard) if follow_up or dictating else gate.receive(heard)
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
            voice.speak(message)

    def confirm(prompt: str) -> bool:
        emit(prompt + " Please answer yes or no.")
        answer = command_text(receive(follow_up=True))
        if answer in {"cancel", "cancel action"}:
            assistant.shutdown()
        return answer in {"yes", "y"}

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
    parser.add_argument("--app", action="store_true", help="open the local browser workbench")
    parser.add_argument("--config", type=Path, default=Path("config.toml"), help="path to the local TOML configuration")
    args = parser.parse_args()
    if args.app and args.voice:
        parser.error("Use --app for browser text input or --voice for hands-free terminal input.")

    try:
        with TemporaryDirectory(prefix="jarvis-") as session_dir:
            root = Path(session_dir).resolve()
            if args.demo:
                settings = create_demo(root)
                model, desktop = DemoModel(), DemoDesktop()
                print("Demo mode uses sample desktop data and a temporary inbox.")
            else:
                settings = load_settings(args.config)
                model, desktop = OllamaModel(settings), Desktop()

            voice = Voice(settings) if args.voice else None
            servers = Servers(settings.projects, root)
            assistant = Assistant(model, desktop, settings, servers, voice_enabled=voice is not None)
            try:
                if args.app:
                    run_workbench(assistant, demo=args.demo, model_name="Demo router" if args.demo else settings.model)
                else:
                    _session(assistant, voice, settings.wake_word)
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
