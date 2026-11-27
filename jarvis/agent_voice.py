"""Keep cancellation and review voice-controlled while a desktop task runs."""

from queue import Empty, Queue
from threading import Event, Thread

from .assistant import Turn, _ACTION_ERRORS
from .model import Action
from .voice import MicrophoneUnavailable
from .wake import command_text


CANCEL_COMMANDS = frozenset({"cancel", "cancel task", "cancel the task", "stop task", "stop the task", "stop the agent"})


def run_in_voice(agent, goal, voice, strip_wake, emit, confirm, ask, should_stop) -> Turn:
    events = Queue()
    stop = Event()

    def exchange(kind, text):
        answer = Queue(maxsize=1)
        events.put((kind, text, answer))
        while not stop.is_set():
            try:
                return answer.get(timeout=0.2)
            except Empty:
                continue
        return "" if kind == "ask" else False

    def work():
        try:
            result = agent.run(
                goal,
                lambda prompt: exchange("confirm", prompt),
                lambda question: exchange("ask", question),
                lambda line: events.put(("report", line, None)),
                stop.is_set,
            )
        except _ACTION_ERRORS as error:
            result = Turn(str(error), Action.DESKTOP_AGENT, status="error")
        except Exception:
            result = Turn("The desktop task stopped after an unexpected app error.", Action.DESKTOP_AGENT, status="error")
        events.put(("result", result, None))

    worker = Thread(target=work, name="jarvis-desktop-task", daemon=True)
    worker.start()
    try:
        while not should_stop():
            try:
                kind, value, answer = events.get(timeout=0.15)
            except Empty:
                try:
                    heard = voice.listen(timeout=0.9, phrase_limit=5)
                except MicrophoneUnavailable as error:
                    return Turn(
                        f"Paused the desktop task because the microphone is unavailable. {error}",
                        Action.DESKTOP_AGENT, status="declined",
                    )
                if command_text(strip_wake(heard)) in CANCEL_COMMANDS:
                    return Turn("Stopped the desktop task.", Action.DESKTOP_AGENT, status="declined")
                continue
            if kind == "result":
                return value
            if kind == "report":
                emit(value)
            elif kind == "confirm":
                answer.put(confirm(value))
            elif kind == "ask":
                answer.put(ask(value))
        raise EOFError
    finally:
        stop.set()
