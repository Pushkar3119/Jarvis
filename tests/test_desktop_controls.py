import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from jarvis import JarvisError
from jarvis.assistant import Assistant
from jarvis.automation import Servers
from jarvis.config import load_settings
from jarvis.demo import DemoDesktop, create_demo
from jarvis.desktop_requests import control_request
from jarvis.links import http_url, youtube_destination, youtube_result
from jarvis.model import Action


class DesktopRequestTest(unittest.TestCase):
    def test_direct_requests_keep_names_and_spoken_percentages(self):
        cases = (
            ("Jarvis, set the volume to forty five percent.", Action.VOLUME, "set", 45),
            ("Turn the brightness down.", Action.BRIGHTNESS, "decrease", 10),
            ("It's too loud.", Action.VOLUME, "decrease", 10),
            ("The screen is too dark.", Action.BRIGHTNESS, "increase", 10),
            ("Set brightness to one hundred percent.", Action.BRIGHTNESS, "set", 100),
            ("Could you open Visual Studio Code?", Action.OPEN_TARGET, "Visual Studio Code", None),
            ("Switch to Notepad", Action.FOCUS_APP, "Notepad", None),
            ("Minimize the Google Chrome window", Action.MINIMIZE_APP, "the Google Chrome window", None),
            ("Open YouTube channel at MKBHD", Action.YOUTUBE_CHANNEL, "at MKBHD", None),
            ("Open YouTube and play Me at the zoo", Action.YOUTUBE_VIDEO, "Me at the zoo", None),
            ("Search for Python on YouTube", Action.YOUTUBE_SEARCH, "Python", None),
            ("Play the second YouTube result", Action.YOUTUBE_RESULT, "", 2),
            ("Open the link I copied", Action.OPEN_CLIPBOARD_LINK, "", None),
            ("Pause playback", Action.MEDIA, "pause", None),
            ("Check my battery", Action.BATTERY, "", None),
            ("Take a screenshot", Action.SCREENSHOT, "", None),
        )
        for phrase, action, target, value in cases:
            with self.subTest(phrase=phrase):
                decision = control_request(phrase)
                self.assertEqual((decision.action, decision.target, decision.value), (action, target, value))

    def test_bad_percentages_do_not_turn_into_a_level_change(self):
        for phrase in ("Set volume to 120 percent", "Set volume to -5 percent", "Lower brightness by lots"):
            with self.subTest(phrase=phrase), self.assertRaises(JarvisError):
                control_request(phrase)

    def test_existing_project_and_context_requests_still_go_to_the_model(self):
        for phrase in ("Start demo", "Start the demo server", "Explain the screen", "Check CPU and RAM"):
            self.assertIsNone(control_request(phrase, {"demo"}))
        self.assertEqual(control_request("Do not close Chrome").action, Action.REPLY)

    def test_shortcuts_are_relative_to_their_config_file(self):
        with TemporaryDirectory() as directory:
            config = Path(directory) / "settings.toml"
            config.write_text('[shortcuts]\nreport = "docs/report.pdf"\n', encoding="utf-8")
            self.assertEqual(load_settings(config).shortcuts["report"], config.parent.resolve() / "docs/report.pdf")


class DesktopTurnTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        settings = create_demo(root)
        self.model = Mock()
        self.assistant = Assistant(self.model, DemoDesktop(), settings, Servers(settings.projects, root))

    def test_direct_turns_apply_demo_levels_without_calling_a_model(self):
        self.assertIn("65%", self.assistant.begin("Increase volume by fifteen").message)
        self.assertIn("65%", self.assistant.begin("Check the volume").message)
        self.assertIn("0%", self.assistant.begin("Lower brightness by eighty").message)
        self.model.decide.assert_not_called()

    def test_close_requires_an_approval_for_the_named_app(self):
        proposal = self.assistant.begin("Close Notepad")
        self.assertEqual(proposal.status, "awaiting_approval")
        self.assertEqual(proposal.target, "Notepad")
        declined = self.assistant.confirm(proposal.approval_id, False)
        self.assertEqual(declined.status, "declined")
        self.assertEqual(declined.message, "Kept Notepad open.")
        next_proposal = self.assistant.begin("Close Notepad")
        result = self.assistant.confirm(next_proposal.approval_id, True)
        self.assertEqual(result.message, "Demo asked Notepad to close.")

    def test_clipboard_open_rejects_a_non_web_path(self):
        with patch.object(self.assistant.desktop, "clipboard_text", return_value=r"C:\Temp\command.exe"):
            result = self.assistant.begin("Open my clipboard link")
        self.assertEqual(result.action, Action.OPEN_CLIPBOARD_LINK)
        self.assertEqual(result.status, "error")
        self.assertIn("HTTP or HTTPS", result.message)


class LinkTest(unittest.TestCase):
    def test_browser_links_validate_the_scheme_and_host(self):
        self.assertEqual(http_url("example.com/page"), "https://example.com/page")
        self.assertEqual(http_url("https://example.com/report.pdf"), "https://example.com/report.pdf")
        for url in ("file:///C:/hidden", "javascript:alert(1)", "https://user@example.com", "https://host:99999", "https://a\\b"):
            self.assertIsNone(http_url(url))

    def test_youtube_handle_opens_directly(self):
        with patch("jarvis.links._video_results") as lookup:
            url, _ = youtube_destination("at MKBHD", "channel")
        self.assertEqual(url, "https://www.youtube.com/@MKBHD")
        lookup.assert_not_called()

    def test_youtube_play_prefers_matching_public_title_and_handles_lookup_failure(self):
        videos = [{"id": "jNQXAC9IVRw", "title": "Me at the zoo"}]
        with patch("jarvis.links._video_results", return_value=videos):
            url, _ = youtube_destination("Me at the zoo", "video")
            self.assertEqual(url, "https://www.youtube.com/watch?v=jNQXAC9IVRw")
        with patch("jarvis.links._video_results", return_value=[]):
            url, _ = youtube_destination("a missing video", "video")
            self.assertEqual(url, "https://www.youtube.com/results?search_query=a+missing+video")

    def test_ranked_results_accept_video_ids_only(self):
        videos = [{"id": "not a video"}, {"id": "jNQXAC9IVRw", "title": "Me at the zoo"}]
        with patch("jarvis.links._video_results", return_value=videos):
            self.assertEqual(youtube_result("zoo", 1)[0], "https://www.youtube.com/watch?v=jNQXAC9IVRw")
            with self.assertRaises(JarvisError):
                youtube_result("zoo", 2)
