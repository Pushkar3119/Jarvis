"""Open web pages and resolve public YouTube destinations."""

import json
import re
import subprocess
import sys
import webbrowser
from urllib.parse import urlencode, urlsplit

from . import JarvisError


YOUTUBE = "https://www.youtube.com"
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
_HANDLE = re.compile(r"@[A-Za-z0-9_.-]{3,30}")
_DOMAIN = re.compile(r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}(?::\d{1,5})?(?:[/?#][^\s]*)?")


def http_url(text: str, *, allow_domain: bool = True) -> str | None:
    url = text.strip()
    if not url or any(character.isspace() or ord(character) < 32 for character in url) or "\\" in url:
        return None
    if allow_domain and _DOMAIN.fullmatch(url):
        url = "https://" + url
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port == 0 or "%" in parts.hostname
        ):
            return None
    except ValueError:
        return None
    return url


def open_web(url: str, label: str) -> str:
    if http_url(url, allow_domain=False) is None or not webbrowser.open(url, new=2):
        raise JarvisError("Windows could not open that page in the default browser.")
    return f"Opened {label} in your browser."


def search_web(query: str) -> str:
    return open_web("https://www.google.com/search?" + urlencode({"q": query}), f"web results for {query}")


def _search_page(query: str) -> str:
    return YOUTUBE + "/results?" + urlencode({"search_query": query})


def _video_results(query: str) -> list[dict]:
    # A separate process bounds network lookup time while leaving playback to the browser.
    try:
        result = subprocess.run(
            [
                sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-cache-dir", "--quiet",
                "--flat-playlist", "--skip-download", "--dump-single-json", "--playlist-end", "6",
                "--socket-timeout", "5", "--retries", "0", "--extractor-retries", "0", "--", f"ytsearch6:{query}",
            ],
            capture_output=True, encoding="utf-8", errors="replace", timeout=14,
        )
        payload = json.loads(result.stdout) if result.returncode == 0 else {}
        return [item for item in payload.get("entries", []) or [] if isinstance(item, dict)]
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
        return []


def _title_words(text: object) -> set[str]:
    return set(re.findall(r"\w+", str(text or "").casefold()))


def youtube_destination(query: str, kind: str) -> tuple[str, str]:
    if kind == "search":
        return _search_page(query), f"YouTube results for {query}"

    direct = http_url(query)
    if direct and urlsplit(direct).hostname in _YOUTUBE_HOSTS:
        return direct, f"the YouTube {kind}"
    if kind == "channel":
        handle = re.sub(r"^at\s+", "@", query, flags=re.IGNORECASE)
        if _HANDLE.fullmatch(handle):
            return f"{YOUTUBE}/{handle}", f"YouTube channel {handle}"
        if _CHANNEL_ID.fullmatch(query):
            return f"{YOUTUBE}/channel/{query}", "the YouTube channel"
    elif _VIDEO_ID.fullmatch(query):
        return f"{YOUTUBE}/watch?v={query}", "the YouTube video"

    wanted = _title_words(query)
    for entry in _video_results(query):
        if kind == "channel":
            name = entry.get("channel") or entry.get("uploader") or ""
            channel_id = entry.get("channel_id") or ""
            uploader_id = entry.get("uploader_id") or ""
            if wanted and wanted == _title_words(name):
                if _CHANNEL_ID.fullmatch(str(channel_id)):
                    return f"{YOUTUBE}/channel/{channel_id}", f"YouTube channel {name}"
                if _HANDLE.fullmatch(str(uploader_id)):
                    return f"{YOUTUBE}/{uploader_id}", f"YouTube channel {name}"
        else:
            title = entry.get("title") or ""
            video_id = entry.get("id") or ""
            if wanted and wanted <= _title_words(title) and _VIDEO_ID.fullmatch(str(video_id)):
                return f"{YOUTUBE}/watch?v={video_id}", f"YouTube video {title}"
    return _search_page(query), f"YouTube results for {query}"


def youtube_result(query: str, rank: int) -> tuple[str, str]:
    matches = []
    for entry in _video_results(query):
        video_id = str(entry.get("id") or "")
        if _VIDEO_ID.fullmatch(video_id):
            matches.append((video_id, entry.get("title") or "the video"))
    if not 1 <= rank <= len(matches):
        raise JarvisError("I couldn't find that ranked YouTube result. Try a video title or link.")
    video_id, title = matches[rank - 1]
    return f"{YOUTUBE}/watch?v={video_id}", str(title)
