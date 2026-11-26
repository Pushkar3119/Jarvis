"""Read system metrics, the text clipboard and on-screen text locally."""

import io
import shutil
import subprocess

from . import JarvisError
from .config import Settings
from .controls import WindowsControls


class Desktop:
    def make_controls(self, settings: Settings) -> WindowsControls:
        return WindowsControls(settings)

    def system_status(self) -> str:
        try:
            import psutil
        except ImportError as error:
            raise JarvisError("Install psutil from requirements.txt to read system usage.") from error
        cpu = psutil.cpu_percent(interval=0.3)
        ram = psutil.virtual_memory()
        gibibyte = 1024 ** 3
        return (
            f"CPU is at {cpu:.0f}%. RAM is at {ram.percent:.0f}%, "
            f"with {ram.used / gibibyte:.1f} of {ram.total / gibibyte:.1f} GiB in use."
        )

    def clipboard_text(self) -> str:
        result = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                "[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); Get-Clipboard -Raw -Format Text",
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if result.returncode:
            raise JarvisError("Could not read the Windows clipboard.")
        return result.stdout.strip()

    def screen_text(self) -> str:
        tesseract = shutil.which("tesseract")
        if tesseract is None:
            raise JarvisError("Install Tesseract OCR with English language data and add it to PATH to read the screen.")
        try:
            from PIL import ImageGrab
        except ImportError as error:
            raise JarvisError("Install Pillow from requirements.txt to capture the screen.") from error

        with ImageGrab.grab() as screenshot, io.BytesIO() as image:
            screenshot.save(image, format="PNG")
            result = subprocess.run(
                [tesseract, "stdin", "stdout", "-l", "eng", "--psm", "11"],
                input=image.getvalue(),
                capture_output=True,
                timeout=20,
            )
        if result.returncode:
            raise JarvisError("Tesseract could not read the screen. Check that its English language data is installed.")
        return result.stdout.decode("utf-8", errors="replace").strip()
