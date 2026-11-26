import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from jarvis.__main__ import _session
from jarvis.assistant import Assistant
from jarvis.automation import Servers
from jarvis.config import load_settings
from jarvis.demo import DemoDesktop, DemoModel, create_demo
from jarvis.desktop_requests import control_request
from jarvis.model import Action
from jarvis.voice import MicrophoneUnavailable
from jarvis.wake import WakeGate


class WorkspaceRequestTest(unittest.TestCase):
    def test_spoken_requests_preserve_targets_and_literal_text(self):
        requests = {
            "Hey, Jarvis, show numbers.": (Action.SHOW_TARGETS, "numbers", None, ""),
            "Click twenty three": (Action.POINTER, "23", None, "click"),
            "Drag four to eight": (Action.POINTER, "4", 8, "drag"),
            "Scroll down two pages": (Action.SCROLL, "down", 2, "page"),
            "Press Control plus S": (Action.PRESS_KEY, "Control plus S", None, ""),
            "Type Hello {world}!": (Action.TYPE_TEXT, "Hello {world}!", None, ""),
            "Type don\u2019t forget to say please.": (Action.TYPE_TEXT, "don\u2019t forget to say please.", None, ""),
            "Type the word 'welcome'": (Action.TYPE_TEXT, "the word 'welcome'", None, ""),
            "Type my email address": (Action.TYPE_TEXT, "email", None, "contact"),
            "Replace the heading with Project Update": (Action.TYPE_TEXT, "Project Update", None, "heading"),
            "Switch to the second tab": (Action.BROWSER, "tab", 2, ""),
            "Switch to the next tab": (Action.BROWSER, "next", None, ""),
            "Find 'deadline' on this page": (Action.BROWSER, "find", None, "deadline"),
            "Fill in my saved contact details and read them back": (Action.FILL_CONTACT, "readback", None, ""),
            "Find the PDF I downloaded yesterday": (Action.FIND_FILE, "the PDF I downloaded yesterday", None, ""),
            "Rename it to Internship Form": (Action.RENAME_FILE, "Internship Form", None, ""),
            "Put Chrome on the left and VS Code on the right": (Action.ARRANGE_WINDOWS, "Chrome", None, "VS Code"),
            "Switch audio to my headphones": (Action.AUDIO_OUTPUT, "my headphones", None, ""),
        }
        for request, expected in requests.items():
            with self.subTest(request=request):
                decision = control_request(request)
                self.assertEqual((decision.action, decision.target, decision.value, decision.detail), expected)

    def test_find_youtube_video_with_file_words_stays_a_web_search(self):
        self.assertEqual(control_request("Find a PDF editor on YouTube").action, Action.YOUTUBE_SEARCH)

    def test_config_reads_wake_phrase_and_keeps_contact_details_local(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / "settings.toml"
            settings.write_text('[voice]\nwake_word = "Hey Jarvis"\n[contact]\nemail = "example@example.invalid"\n', encoding="utf-8")
            loaded = load_settings(settings)
            self.assertEqual(loaded.wake_word, "Hey Jarvis")
            self.assertEqual(loaded.contact["email"], "example@example.invalid")

    def test_wake_gate_accepts_a_prefix_and_one_follow_up(self):
        gate = WakeGate("Hey Jarvis")
        self.assertEqual(gate.receive("Open Notepad"), "")
        self.assertEqual(gate.receive("Hey, Jarvis. Open Notepad"), "Open Notepad")
        self.assertEqual(gate.receive("Hey Jarvis."), "")
        self.assertEqual(gate.receive("Show numbers"), "Show numbers")
        self.assertEqual(gate.receive("Unrelated speech"), "")
        self.assertEqual(gate.receive("Hey Jarvis"), "")
        self.assertEqual(gate.receive(""), "")
        self.assertEqual(gate.receive("Open another app"), "")


class WorkspaceTurnTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        settings = create_demo(self.root)
        self.inbox = settings.folders["inbox"]
        self.assistant = Assistant(DemoModel(), DemoDesktop(), settings, Servers(settings.projects, self.root), voice_enabled=True)

    def _approve(self, request):
        plan = self.assistant.begin(request)
        self.assertEqual(plan.status, "awaiting_approval")
        return self.assistant.confirm(plan.approval_id, True)

    def test_search_rename_and_undo_preserve_the_suffix(self):
        original = self.inbox / "Internship.pdf"
        original.write_bytes(b"sample")
        result = self.assistant.begin("Find the PDF named Internship")
        self.assertIn("Found Internship.pdf", result.message)
        result = self._approve("Rename it to Internship Form")
        renamed = self.inbox / "Internship Form.pdf"
        self.assertEqual(result.status, "completed")
        self.assertEqual(renamed.read_bytes(), b"sample")
        self._approve("Undo the last file move")
        self.assertTrue(original.is_file())
        self.assertFalse(renamed.exists())

    def test_search_by_modified_date_and_spoken_file_name(self):
        document = self.inbox / "Internship_Form.pdf"
        document.write_bytes(b"sample")
        yesterday = datetime.combine(date.today() - timedelta(days=1), time(12)).timestamp()
        os.utime(document, (yesterday, yesterday))
        found = self.assistant.begin("Find the PDF Internship Form modified yesterday")
        self.assertIn("Found Internship_Form.pdf", found.message)
        missing = self.assistant.begin("Find the PDF Internship Form modified today")
        self.assertIn("couldn't find a matching file", missing.message)

    def test_sort_undo_skips_paths_recreated_by_the_user(self):
        self._approve("Organize the inbox")
        (self.inbox / "notes.txt").write_text("new file", encoding="utf-8")
        result = self._approve("Undo the last file move")
        self.assertEqual(result.message, "Restored 2 files. Skipped 1.")
        self.assertTrue((self.inbox / "Documents" / "notes.txt").exists())
        self.assertEqual((self.inbox / "notes.txt").read_text(), "new file")
        self.assertTrue((self.inbox / "budget.csv").exists())

    def test_move_and_copy_use_configured_folders_without_replacing_files(self):
        destination = self.root / "archive"
        destination.mkdir()
        self.assistant.controls.files.folders["archive"] = destination
        self.assistant.begin("Find the file named notes")
        self.assertEqual(self._approve("Copy it to archive").status, "completed")
        self.assertTrue((self.inbox / "notes.txt").exists())
        collision = self.assistant.begin("Move it to archive")
        self.assertEqual(collision.status, "error")
        (destination / "notes.txt").unlink()
        self.assertEqual(self._approve("Move it to archive").status, "completed")
        self.assertTrue((destination / "notes.txt").exists())
        self.assertFalse((self.inbox / "notes.txt").exists())

    def test_voice_session_types_dictation_and_cancels_approval_without_a_wake_phrase(self):
        voice = Mock()
        voice.listen.side_effect = [
            "Open Chrome", "Hey Jarvis start dictation", "Hello {world}.", "New line.", "Stop dictation.",
            "Hey Jarvis close Notepad", "Cancel.", "Hey Jarvis quit.",
        ]
        with patch.object(self.assistant, "dictate", return_value="Typed") as dictate, redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(EOFError):
                _session(self.assistant, voice, "Hey Jarvis")
        self.assertEqual([call.args[0] for call in dictate.call_args_list], ["Hello {world}.", "\n"])
        self.assertIn("Kept Notepad open.", output.getvalue())
        self.assertNotIn("Open Chrome", output.getvalue())

    def test_background_listener_acknowledges_the_wake_phrase_and_recovers_from_mic_loss(self):
        voice = Mock()
        voice.listen.side_effect = [
            MicrophoneUnavailable("Input was unplugged."), "Hey, Jarvis.", "Open Notepad", "Hey Jarvis quit.",
        ]
        runtime = Mock(background=True, status={})
        runtime.should_stop.return_value = False
        with patch("jarvis.__main__.sleep"), redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(EOFError):
                _session(self.assistant, voice, "Hey Jarvis", runtime)
        runtime.update.assert_any_call(state="microphone unavailable", problem="Input was unplugged.")
        self.assertEqual(voice.speak.call_args_list[0].args, ("I'm listening.",))
        self.assertIn("Open Notepad", output.getvalue())
