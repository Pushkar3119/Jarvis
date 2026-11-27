"""Local model paths, named folders, and developer project commands."""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import JarvisError


CONTACT_FIELDS = frozenset({
    "name", "first-name", "last-name", "email", "phone", "address", "city", "state", "postal-code", "country",
})


@dataclass(frozen=True)
class Project:
    directory: Path
    command: tuple[str, ...]
    url: str = ""


@dataclass(frozen=True)
class Settings:
    model: str = "llama3"
    whisper_model: Path | None = None
    piper_model: Path | None = None
    folders: dict[str, Path] = field(default_factory=dict)
    projects: dict[str, Project] = field(default_factory=dict)
    shortcuts: dict[str, Path] = field(default_factory=dict)
    wake_word: str = ""
    contact: dict[str, str] = field(default_factory=dict)
    microphone: str = ""
    agent_model: str = ""
    agent_steps: int = 24


def _table(value: object, name: str) -> dict:
    if not isinstance(value, dict):
        raise JarvisError(f"{name} must be a TOML table.")
    return value


def _string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise JarvisError(f"{name} must be a nonempty string.")
    return value


def _path(value: object, name: str, base: Path) -> Path:
    return (base / Path(_string(value, name)).expanduser()).resolve()


def _aliases(value: object, name: str) -> dict:
    aliases = _table(value, name)
    for alias in aliases:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", alias):
            raise JarvisError(f"Invalid alias {alias!r} in [{name}]. Use lowercase letters, numbers, hyphens or underscores.")
    return aliases


def load_settings(file: Path) -> Settings:
    try:
        with file.open("rb") as stream:
            data = tomllib.load(stream)
    except FileNotFoundError as error:
        raise JarvisError(f"Configuration file {file} is missing. Copy config.example.toml to config.toml.") from error
    except tomllib.TOMLDecodeError as error:
        raise JarvisError(f"Invalid TOML in {file}. {error}") from error

    base = file.resolve().parent
    voice = _table(data.get("voice", {}), "voice")
    wake_word = voice.get("wake_word", "")
    if not isinstance(wake_word, str) or len(wake_word) > 60:
        raise JarvisError("voice.wake_word must be a spoken phrase of at most 60 characters.")
    microphone = voice.get("microphone", "")
    if not isinstance(microphone, str):
        raise JarvisError("voice.microphone must be the name of a Windows microphone or an empty string.")
    agent = _table(data.get("agent", {}), "agent")
    agent_model = agent.get("model", "")
    if not isinstance(agent_model, str):
        raise JarvisError("agent.model must be an installed local Ollama model name.")
    agent_steps = agent.get("max_steps", 24)
    if type(agent_steps) is not int or not 1 <= agent_steps <= 60:
        raise JarvisError("agent.max_steps must be between 1 and 60.")
    contact = _table(data.get("contact", {}), "contact")
    if contact.keys() - CONTACT_FIELDS:
        raise JarvisError("Unknown [contact] field. See config.example.toml for supported fields.")
    contact = {key: _string(value, f"contact.{key}") for key, value in contact.items()}
    folders = {
        name: _path(value, f"folders.{name}", base)
        for name, value in _aliases(data.get("folders", {}), "folders").items()
    }
    shortcuts = {
        name: _path(value, f"shortcuts.{name}", base)
        for name, value in _aliases(data.get("shortcuts", {}), "shortcuts").items()
    }
    projects = {}
    for name, value in _aliases(data.get("projects", {}), "projects").items():
        project = _table(value, f"projects.{name}")
        command = project.get("command")
        if not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command):
            raise JarvisError(f"projects.{name}.command must be a list of command arguments.")
        _string(command[0], f"projects.{name}.command executable")
        projects[name] = Project(
            directory=_path(project.get("directory"), f"projects.{name}.directory", base),
            command=tuple(command),
            url=_string(project["url"], f"projects.{name}.url") if "url" in project else "",
        )
    return Settings(
        model=_string(data.get("model", "llama3"), "model"),
        whisper_model=_path(voice["whisper_model"], "voice.whisper_model", base) if "whisper_model" in voice else None,
        piper_model=_path(voice["piper_model"], "voice.piper_model", base) if "piper_model" in voice else None,
        folders=folders,
        projects=projects,
        shortcuts=shortcuts,
        wake_word=wake_word.strip(),
        contact=contact,
        microphone=microphone.strip(),
        agent_model=agent_model.strip(),
        agent_steps=agent_steps,
    )
