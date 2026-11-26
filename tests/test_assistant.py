import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from jarvis import JarvisError
from jarvis.assistant import Assistant
from jarvis.automation import Servers
from jarvis.demo import DemoDesktop, DemoModel, create_demo
from jarvis.model import Action, Decision


class AssistantTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="jarvis-test-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.settings = create_demo(root)
        self.inbox = self.settings.folders["inbox"]
        self.servers = Servers(self.settings.projects, root)
        self.addCleanup(self.servers.close)
        self.assistant = Assistant(DemoModel(), DemoDesktop(), self.settings, self.servers)

    def test_sort_approves_exactly_the_previewed_moves(self):
        proposal = self.assistant.begin("Organize the inbox")
        self.assertEqual(proposal.status, "awaiting_approval")
        self.assertEqual(proposal.action, Action.SORT)
        self.assertIn(("notes.txt", "Documents"), proposal.moves)
        self.assertFalse((self.inbox / "Documents").exists())
        self.assertEqual(len(self.assistant.history), 0)
        (self.inbox / "new.txt").write_text("arrived after preview", encoding="utf-8")
        documents = self.inbox / "Documents"
        documents.mkdir()
        (documents / "notes.txt").write_text("existing file", encoding="utf-8")

        result = self.assistant.confirm(proposal.approval_id, True)
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.message, "Organized 2 files in inbox. Skipped 1.")
        self.assertEqual((documents / "notes.txt").read_text(encoding="utf-8"), "existing file")
        self.assertTrue((self.inbox / "new.txt").is_file())
        self.assertTrue((self.inbox / "notes.txt").is_file())
        self.assertTrue((documents / "agenda.md").is_file())
        self.assertIsNone(self.assistant.pending)
        self.assertEqual(self.assistant.history[-1]["content"], result.message)

    def test_decline_and_repeated_approval_leave_files_in_place(self):
        proposal = self.assistant.begin("Organize the inbox")
        with self.assertRaisesRegex(JarvisError, "pending action"):
            self.assistant.begin("Explain the screen")
        result = self.assistant.confirm(proposal.approval_id, False)
        self.assertEqual(result.status, "declined")
        with self.assertRaisesRegex(JarvisError, "no longer awaiting approval"):
            self.assistant.confirm(proposal.approval_id, True)
        self.assertTrue((self.inbox / "notes.txt").is_file())

    def test_unconfigured_target_never_reaches_server_manager(self):
        model = Mock()
        model.decide.return_value = Decision(Action.START_SERVER, "unknown-project")
        assistant = Assistant(model, DemoDesktop(), self.settings, self.servers)
        result = assistant.begin("Start the server")
        self.assertEqual(result.status, "error")
        self.assertIsNone(result.approval_id)
        self.assertEqual(self.servers.processes, {})

    def test_terminal_callback_runs_the_same_approval_flow(self):
        confirm = Mock(return_value=True)
        self.assertEqual(self.assistant.respond("Organize the inbox", confirm), "Organized 3 files in inbox. Skipped 0.")
        confirm.assert_called_once()
        self.assertIn("Move these files?", confirm.call_args.args[0])
        self.assertTrue((self.inbox / "Spreadsheets" / "budget.csv").is_file())

    def test_explanations_do_not_route_another_action(self):
        model = Mock()
        model.decide.return_value = Decision(Action.CLIPBOARD)
        model.explain.return_value = "The sample release improved search."
        assistant = Assistant(model, DemoDesktop(), self.settings, self.servers)
        outcome = assistant.begin("Explain the clipboard")
        self.assertEqual(outcome.message, model.explain.return_value)
        model.decide.assert_called_once_with("Explain the clipboard", [])
        self.assertEqual(model.explain.call_args.args[1], "clipboard")
