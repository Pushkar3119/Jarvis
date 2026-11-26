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
from .model import OllamaModel
from .voice import Voice
from .workbench import run_workbench


def _session(assistant: Assistant, voice: Voice | None) -> None:
    def receive() -> str:
        if voice is None:
            request = input("You: ").strip()
        else:
            request = voice.listen()
            if request:
                print(f"You: {request}")
        if request.casefold().strip(" .!?") in {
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
        return receive().lower().strip(" .!?") in {"yes", "y"}

    emit("Ready. Say or type 'quit' to exit.")
    while True:
        request = receive()
        if request:
            emit(assistant.respond(request, confirm))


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
            try:
                assistant = Assistant(model, desktop, settings, servers)
                if args.app:
                    run_workbench(assistant, demo=args.demo, model_name="Demo router" if args.demo else settings.model)
                else:
                    _session(assistant, voice)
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
