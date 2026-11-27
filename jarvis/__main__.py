"""Run Jarvis in a terminal with text or hands-free voice input."""

import argparse
import os
import re
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep, time

from . import JarvisError
from .agent import DesktopAgent
from .agent_model import AgentBrain
from .agent_voice import CANCEL_COMMANDS, run_in_voice
from .agent_windows import WindowsAgentDesktop
from .assistant import Assistant, Turn
from .automation import Servers
from .config import load_settings
from .demo import DemoDesktop, DemoModel, create_demo
from .desktop import Desktop
from .model import Action, OllamaModel
from .task_requests import BrowserTask, task_request
from .tasks import TaskRunner
from .voice import MicrophoneUnavailable, Voice
from .voice_startup import VoiceRuntime, startup_shortcut, stop_voice, voice_status, workspace_ollama
from .wake import WakeGate, command_text, dictation_text
from .workbench import run_workbench


_AGENT_START = {"start an agent task", "start agent mode", "agent mode", "agent task", "take over", "start a desktop task"}
_AGENT_GOAL = re.compile(
    r"^(?:agent task|desktop task|take over|do this for me|use the computer to)[\s,.!?:]+"
    r"(?:and[\s,.!?:]+)?(.+)$",
    re.I | re.S,
)


def _session(
    assistant: Assistant, voice: Voice | None, wake_word: str = "", runtime: VoiceRuntime | None = None,
    tasks: TaskRunner | None = None, agent: DesktopAgent | None = None,
) -> None:
    gate = WakeGate(wake_word if voice else "")
    dictating = False
    last_command = ""
    last_result = ""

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
        return answer in {"yes", "y", "yeah", "yep", "go ahead", "approve"} or bool(re.fullmatch(r"yes[, ]+please", answer))

    def ask(question: str) -> str:
        emit(question)
        answer = receive(follow_up=True)
        return "" if command_text(answer) in CANCEL_COMMANDS else answer

    def run_agent(goal: str) -> Turn:
        if agent is None:
            return Turn("Desktop agent mode is available in Windows voice or terminal mode.", Action.DESKTOP_AGENT, status="error")
        if voice is None:
            return agent.run(goal, confirm, ask, emit, lambda: False)
        if runtime is not None:
            runtime.update(agent_active=True)
        try:
            return run_in_voice(
                agent, goal, voice, gate.strip_wake, emit, confirm, ask,
                runtime.should_stop if runtime is not None else lambda: False,
            )
        finally:
            if runtime is not None:
                runtime.update(agent_active=False)

    def collect_task():
        emit("Tell me the task in as many parts as you need. Say run the task when you're ready.")
        parts, silent = [], 0
        while silent < 2:
            heard = receive(follow_up=True)
            phrase = command_text(heard)
            if phrase in CANCEL_COMMANDS | {"cancel action"}:
                emit("Task canceled.")
                return None
            if phrase in {"run task", "run the task", "do the task", "execute the task"}:
                if parts:
                    return " ".join(parts)
                emit("Tell me what to do in the task first.")
            elif heard:
                silent = 0
                parts.append(heard if heard[-1] in ".!?;" else heard + ".")
                if sum(map(len, parts)) > 2400:
                    emit("I stopped collecting. Split this request into shorter tasks.")
                    return None
            else:
                silent += 1
        emit("Task capture ended. Say start a task to try again.")
        return None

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
        if phrase in {"what did you hear", "repeat my last command"}:
            emit(f"I heard {last_command}" if last_command else "I haven't received a command yet.")
            gate.arm()
            continue
        if phrase in {"what did you do", "repeat the result", "what happened"}:
            emit(last_result or "I haven't run a command yet.")
            gate.arm()
            continue
        collected = tasks is not None and phrase in {
            "start a task", "start task", "start a new task", "plan a task", "new task",
        }
        capture_agent = phrase in _AGENT_START
        requested = _AGENT_GOAL.fullmatch(request)
        goal = requested[1].strip() if requested is not None else ""
        if collected or capture_agent:
            request = collect_task()
            if not request:
                continue
            if capture_agent:
                goal = request
            elif agent is not None:
                try:
                    browser_workflow = isinstance(task_request(request), BrowserTask)
                except JarvisError:
                    browser_workflow = False
                if not browser_workflow:
                    goal = request
        result = None
        if goal:
            result = run_agent(goal)
        elif tasks is not None:
            result = tasks.run(request, confirm, emit, explicit=collected)
        if result is None:
            result = assistant.respond_turn(request, confirm)
        if result.status == "completed" and result.action is Action.DICTATION:
            dictating = phrase == "start dictation"
        if result.action is Action.CANCEL:
            dictating = False
        if result.status in {"completed", "error"} and result.action not in {None, Action.REPLY, Action.CANCEL, Action.DICTATION}:
            gate.arm()
        if runtime is not None:
            runtime.update(last_action=result.action.value if result.action else "", last_result=result.status, last_command=time())
        last_command, last_result = request, result.message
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
            tasks = TaskRunner(assistant, args.config.resolve().parent / "models" / "task-browser", demo=args.demo)
            agent = (
                DesktopAgent(AgentBrain(model, settings.agent_model), WindowsAgentDesktop(assistant.controls), settings.agent_steps)
                if not args.demo and os.name == "nt" else None
            )
            stack.callback(tasks.close)
            try:
                if args.app:
                    run_workbench(assistant, demo=args.demo, model_name="Demo router" if args.demo else settings.model)
                else:
                    _session(assistant, voice, settings.wake_word, runtime, tasks, agent)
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
