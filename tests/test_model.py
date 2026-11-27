import json
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.config import Project, Settings
from jarvis.model import Action, OllamaModel


class TargetResolutionTest(unittest.TestCase):
    def setUp(self):
        self.model = OllamaModel(Settings(
            folders={"inbox": Path("inbox"), "downloads": Path("downloads")},
            projects={"docs": Project(Path("docs"), ()), "dashboard": Project(Path("dashboard"), ())},
        ))

    def route(self, action, request, history=()):
        response = json.dumps({"action": action.value, "message": ""})
        with patch.object(self.model, "_chat", return_value=response):
            return self.model.decide(request, history)

    def test_folder_target_comes_from_the_users_request(self):
        decision = self.route(Action.PREVIEW_SORT, "Preview sorting INBOX.")
        self.assertEqual(decision.action, Action.PREVIEW_SORT)
        self.assertEqual(decision.target, "inbox")

    def test_missing_or_ambiguous_project_requires_clarification(self):
        for request in ("Start the server", "Start the payment API", "Start docs and dashboard"):
            with self.subTest(request=request):
                decision = self.route(Action.START_SERVER, request)
                self.assertEqual(decision.action, Action.REPLY)
                self.assertEqual(decision.target, "")
                self.assertIn("docs", decision.message)

    def test_a_named_target_in_the_previous_request_can_resolve_it(self):
        history = [{"role": "user", "content": "Start the docs server."}]
        decision = self.route(Action.STOP_SERVER, "Now stop it.", history)
        self.assertEqual(decision.target, "docs")

    def test_an_unconfigured_target_does_not_inherit_a_previous_alias(self):
        history = [{"role": "user", "content": "Start the docs server."}]
        decision = self.route(Action.START_SERVER, "Start the payment server.", history)
        self.assertEqual(decision.action, Action.REPLY)
        self.assertEqual(decision.target, "")

    def test_invalid_route_retries_with_the_same_action_constraints(self):
        history = [
            {"role": "user", "content": "Stop the docs server."},
            {"role": "assistant", "content": "Stopped docs."},
        ]
        replies = [
            '{"action":"stop_server","message":""}',
            '{"action":"read_clipboard","message":""}',
        ]
        with patch.object(self.model, "_chat", side_effect=replies) as chat:
            decision = self.model.decide("Summarize the text currently on the clipboard.", history)
        self.assertEqual(decision.action, Action.CLIPBOARD)
        self.assertEqual(chat.call_count, 2)
        for call in chat.call_args_list:
            self.assertEqual(len(call.args[0]), 2)
            candidates = call.kwargs["schema"]["properties"]["action"]["enum"]
            self.assertEqual(candidates, (Action.REPLY, Action.CLIPBOARD))

    def test_unclear_speech_does_not_reopen_an_unrelated_project_question(self):
        history = [
            {"role": "user", "content": "Start the server."},
            {"role": "assistant", "content": "Which project should I use?"},
        ]
        with patch.object(self.model, "_chat", return_value='{"action":"reply","message":"Which tab?"}') as chat:
            self.assertEqual(self.model.decide("Which tap?", history).action, Action.REPLY)
            self.assertEqual(chat.call_args.kwargs["schema"]["properties"]["action"]["enum"], (Action.REPLY,))
            self.assertEqual(len(chat.call_args.args[0]), 2)

    def test_explicit_sort_cannot_be_replaced_by_an_echo(self):
        replies = [
            '{"action":"reply","message":"Organize inbox by file type"}',
            '{"action":"sort_folder","message":""}',
        ]
        with patch.object(self.model, "_chat", side_effect=replies) as chat:
            decision = self.model.decide("Organize the inbox by file type.", [])
        self.assertEqual((decision.action, decision.target), (Action.SORT, "inbox"))
        self.assertEqual(chat.call_count, 2)
        self.assertEqual(chat.call_args.kwargs["schema"]["properties"]["action"]["enum"], (Action.SORT,))
