import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from jarvis.assistant import Assistant
from jarvis.automation import Servers
from jarvis.demo import DemoDesktop, DemoModel, create_demo
from jarvis.workbench import Workbench


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="jarvis-workbench-test-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        settings = create_demo(root)
        self.inbox = settings.folders["inbox"]
        servers = Servers(settings.projects, root)
        self.addCleanup(servers.close)
        assistant = Assistant(DemoModel(), DemoDesktop(), settings, servers)
        self.app = Workbench(assistant, demo=True, model_name="Demo router")
        self.addCleanup(self.app.server_close)
        worker = threading.Thread(target=self.app.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.app.shutdown)
        self.opener = build_opener(ProxyHandler({}))

    def request(self, route, payload=None, *, authenticate=True, origin=None):
        headers = {"Authorization": f"Bearer {self.app.session_key}"} if authenticate else {}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers.update({"Content-Type": "application/json", "Origin": origin or self.app.origin})
        request = Request(self.app.origin + route, data=data, headers=headers)
        with self.opener.open(request, timeout=3) as response:
            return json.load(response)

    def test_browser_session_requires_its_key_and_origin(self):
        with self.assertRaises(HTTPError) as unauthorized:
            self.request("/api/session", authenticate=False)
        self.assertEqual(unauthorized.exception.code, 401)
        with self.assertRaises(HTTPError) as wrong_origin:
            self.request("/api/turn", {"message": "Organize the inbox"}, origin="https://example.test")
        self.assertEqual(wrong_origin.exception.code, 403)
        session = self.request("/api/session")
        self.assertTrue(session["demo"])
        self.assertIsNone(session["pending"])
        self.assertTrue((self.inbox / "notes.txt").is_file())

    def test_web_approval_applies_once_and_survives_reload(self):
        proposal = self.request("/api/turn", {"message": "Organize the inbox"})
        self.assertEqual(proposal, self.request("/api/session")["pending"])
        self.assertTrue((self.inbox / "notes.txt").is_file())
        approval = {"approval_id": proposal["approval_id"], "approved": True}
        result = self.request("/api/approval", approval)
        self.assertEqual(result["status"], "completed")
        self.assertTrue((self.inbox / "Documents" / "notes.txt").is_file())
        with self.assertRaises(HTTPError) as replay:
            self.request("/api/approval", approval)
        self.assertEqual(replay.exception.code, 409)

    def test_assets_are_served_without_external_scripts(self):
        with self.opener.open(self.app.origin, timeout=3) as response:
            self.assertIn(b"Jarvis Workbench", response.read())
            self.assertIn("script-src 'self'", response.headers["Content-Security-Policy"])
        with self.opener.open(self.app.origin + "/workbench.js", timeout=3) as response:
            self.assertEqual(response.headers.get_content_type(), "text/javascript")
