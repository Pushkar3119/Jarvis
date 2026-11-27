import io
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock

from jarvis.__main__ import _session
from jarvis.assistant import Assistant, Turn
from jarvis.automation import Servers
from jarvis.browser_tasks import _save_papers
from jarvis.demo import DemoDesktop, DemoModel, create_demo
from jarvis.desktop_requests import control_request
from jarvis.model import Action
from jarvis.task_requests import BrowserTask, DesktopTask, task_request
from jarvis.tasks import TaskRunner


class TaskRequestTest(unittest.TestCase):
    def test_tab_names_and_short_voice_forms(self):
        forms = {
            "Switch tabs": ("next", None, ""),
            "Switch taps": ("next", None, ""),
            "Could you, uh, switch tabs?": ("next", None, ""),
            "Go to ChatGPT tab": ("tab-name", None, "ChatGPT"),
            "Switch tab to Gemini": ("tab-name", None, "Gemini"),
            "Go to Gemini tap": ("tab-name", None, "Gemini"),
            "Switch to the third tab": ("tab", 3, ""),
            "Switch to the next tab": ("next", None, ""),
            "Show tabs": ("list", None, ""),
        }
        for words, expected in forms.items():
            with self.subTest(words=words):
                action = control_request(words)
                self.assertIs(action.action, Action.BROWSER)
                self.assertEqual((action.target, action.value, action.detail), expected)

    def test_drive_task_keeps_folder_order_and_prompt(self):
        task = task_request(
            "Open Gemini, and from my Google Drive open the University Question Paper. "
            "In that go to 2019 Pattern folder. In that go to Blockchain Technology folder. "
            "Download all the question papers and give them to Gemini. "
            "Write in the prompt that give me the most frequently asked questions."
        )
        self.assertEqual(task, BrowserTask(
            "drive", ("University Question Paper", "2019 Pattern", "Blockchain Technology"),
            text="give me the most frequently asked questions.",
        ))

    def test_whatsapp_draft_preserves_text_and_discussion_stays_inactive(self):
        command = "Open WhatsApp, go to the chat with Alex, and type the message I'll be there at noon."
        self.assertEqual(task_request(command), BrowserTask("whatsapp", chat="Alex", text="I'll be there at noon."))
        self.assertIsNone(task_request("How can I " + command))

    def test_quoted_text_stays_inside_one_step(self):
        task = task_request('Open Notepad, then type "First, then click the attachment."')
        self.assertIsInstance(task, DesktopTask)
        self.assertEqual(task.commands, ("Open Notepad", 'type "First, then click the attachment."'))

    def test_sign_in_opens_the_requested_task_profile(self):
        self.assertEqual(
            task_request("Sign in to the task browser for Google Drive"), BrowserTask("drive", sign_in=True),
        )


class TaskRunTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        settings = create_demo(self.root)
        self.assistant = Assistant(
            DemoModel(), DemoDesktop(), settings, Servers(settings.projects, self.root), voice_enabled=True,
        )
        self.tasks = TaskRunner(self.assistant, self.root / "profile", demo=True)

    def test_stops_after_an_error_and_does_not_run_later_commands(self):
        self.assistant.respond_turn = Mock(side_effect=[Turn("Opened."), Turn("Tab not found.", status="error")])
        result = self.tasks.run(
            "Open Brave, then switch to the Gemini tab, then type hello", Mock(), Mock(),
        )
        self.assertEqual(result.status, "error")
        self.assertIn("Stopped at step 2 of 3", result.message)
        self.assertEqual(self.assistant.respond_turn.call_count, 2)

    def test_task_will_not_type_after_the_foreground_window_changes(self):
        self.assistant.controls.foreground_window = Mock(side_effect=[10, 20])
        self.assistant.respond_turn = Mock(return_value=Turn("Editor found."))
        result = self.tasks.run("Wait for Editor, then type important text", Mock(), Mock())
        self.assertEqual(result.status, "error")
        self.assertIn("Stopped before step 2", result.message)
        self.assistant.respond_turn.assert_called_once()

    def test_voice_collects_multiple_utterances_before_executing(self):
        voice = Mock()
        voice.listen.side_effect = [
            "Hey Jarvis, start a task", "Open Notepad", "Then type hello", "Run the task", "Hey Jarvis, quit",
        ]
        self.assistant.respond_turn = Mock(return_value=Turn("Done."))
        with redirect_stdout(io.StringIO()), self.assertRaises(EOFError):
            _session(self.assistant, voice, "Hey Jarvis", tasks=self.tasks)
        self.assertEqual(
            [call.args[0].rstrip(".") for call in self.assistant.respond_turn.call_args_list],
            ["Open Notepad", "type hello"],
        )

    def test_generated_plan_is_read_back_before_any_action(self):
        self.assistant.model.plan_task = Mock(return_value=("Open Chrome", "Switch tabs"))
        self.assistant.respond_turn = Mock()
        confirm = Mock(return_value=False)
        result = self.tasks.run("Task, put my browser in the right state.", confirm, Mock())
        self.assertEqual(result.status, "declined")
        self.assertIn("Switch tabs", confirm.call_args.args[0])
        self.assistant.respond_turn.assert_not_called()

    def test_download_keeps_only_papers_and_preserves_duplicate_names(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as writer:
            writer.writestr("one/Paper.pdf", b"first test paper")
            writer.writestr("two/Paper.pdf", b"second test paper")
            writer.writestr("../outside.pdf", b"discarded")
            writer.writestr("one/example.exe", b"discarded")
        download = Mock(suggested_filename="folder.zip")
        download.save_as.side_effect = lambda filename: Path(filename).write_bytes(archive.getvalue())
        files = _save_papers(download, self.root / "downloads")
        self.assertEqual([path.name for path in files], ["Paper.pdf", "Paper (2).pdf"])
        self.assertEqual([path.read_bytes() for path in files], [b"first test paper", b"second test paper"])
