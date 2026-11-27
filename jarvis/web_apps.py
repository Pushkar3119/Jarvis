"""Names and URLs shared by desktop navigation and browser tasks."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit


WEB_APPS = {
    "drive": ("https://drive.google.com/drive/my-drive", "Google Drive"),
    "gemini": ("https://gemini.google.com/app", "Gemini"),
    "chatgpt": ("https://chatgpt.com/", "ChatGPT"),
    "whatsapp": ("https://web.whatsapp.com/", "WhatsApp Web"),
}
ALIASES = {
    "drive": "drive", "google drive": "drive",
    "gemini": "gemini", "google gemini": "gemini",
    "chatgpt": "chatgpt", "chat gpt": "chatgpt",
    "whatsapp": "whatsapp", "whats app": "whatsapp", "whatsapp web": "whatsapp",
}
_BROWSER_BINARIES = {
    "google chrome": "Google/Chrome/Application/chrome.exe",
    "microsoft edge": "Microsoft/Edge/Application/msedge.exe",
    "brave": "BraveSoftware/Brave-Browser/Application/brave.exe",
}


def web_app(text: str) -> str | None:
    label = " ".join(re.findall(r"[^\W_]+", text.casefold()))
    return ALIASES.get(label.removeprefix("the ").removesuffix(" tab"))


def app_host(app: str) -> str:
    return urlsplit(WEB_APPS[app][0]).hostname


def installed_browser(name: str) -> Path | None:
    binary = _BROWSER_BINARIES.get(name)
    if binary is not None:
        for folder in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(folder)
            if base and (executable := Path(base) / binary).is_file():
                return executable
    return None
