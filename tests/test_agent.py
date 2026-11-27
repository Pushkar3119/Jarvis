import io
import unittest
from contextlib import redirect_stdout
from threading import Event
from unittest.mock import Mock

from jarvis import JarvisError
from jarvis.__main__ import _session
from jarvis.agent import Control, DesktopAgent, Observation, OpenedApp, ScreenChanged
from jarvis.agent_model import AgentBrain, AgentStep, _step_schema
from jarvis.agent_voice import run_in_voice
from jarvis.assistant import Turn
from jarvis.model import Action


def frame(*controls, text=(), image=None, title="Task board"):
    return Observation(10, title, "fixture", (0, 0, 800, 600), tuple(controls), text, image=image)


class Fixture:
    def __init__(self, frames):
        self.frames = frames
        self.actions = []

    def begin(self):
        pass

    def open_named_app(self, target):
        return None

    def stop_requested(self):
        return False

    def settle(self):
        pass

    def observe(self, goal, *, visual=False):
        screen = self.frames[min(len(self.actions), len(self.frames) - 1)]
        if visual:
            return frame(*screen.controls, text=screen.text, image="local screenshot", title=screen.title)
        return screen

    def label(self, step, screen):
        return screen.control(step.target).label if step.action in {"click", "fill"} else ""

    def perform(self, step, screen):
        self.actions.append(step)


class DesktopAgentTest(unittest.TestCase):
    def run_agent(self, steps, fixture, vision=False, confirm=None):
        brain = Mock(vision=vision)
        brain.step.side_effect = steps
        brain.verify.return_value = None
        runner = DesktopAgent(brain, fixture, max_steps=6)
        confirm = confirm or Mock(return_value=True)
        return runner.run("Arrange the task board.", confirm, Mock(), Mock(), lambda: False), brain

    def test_opens_notepad_and_verifies_a_generated_draft_without_clicking_the_old_window(self):
        desktop = Fixture([frame(Control("MenuItem", "File"), title="VS Code")])
        app = OpenedApp("Notepad", 25, draft_editor=True)
        desktop.open_named_app = Mock(return_value=app)
        desktop.write_draft = Mock(return_value=True)
        desktop.observe = Mock(wraps=desktop.observe)
        brain = Mock(vision=False)
        brain.compose.return_value = "1. Pack a charger\n2. Pack a jacket\n3. Pack toiletries"
        runner = DesktopAgent(brain, desktop)
        result = runner.run(
            "And then, please open Notepad and write the three item packing checklist.",
            Mock(), Mock(), Mock(), lambda: False,
        )
        self.assertEqual(result.status, "completed")
        desktop.open_named_app.assert_called_once_with("Notepad")
        brain.compose.assert_called_once_with("the three item packing checklist.")
        self.assertEqual(desktop.write_draft.call_args.args[:2], (app, brain.compose.return_value))
        desktop.observe.assert_not_called()
        brain.step.assert_not_called()
        self.assertEqual(desktop.actions, [])

    def test_keeps_follow_up_actions_in_the_goal_after_opening_the_app(self):
        desktop = Fixture([frame(text=("Draft saved",), title="Notepad")])
        desktop.open_named_app = Mock(return_value=OpenedApp("Notepad", 25, draft_editor=True))
        brain = Mock(vision=False)
        brain.step.return_value = AgentStep("finish", "Draft saved", "Saved the draft.")
        result = DesktopAgent(brain, desktop).run(
            "Open Notepad, then write a short note, then save it.", Mock(), Mock(), Mock(), lambda: False,
        )
        self.assertEqual(result.status, "completed")
        self.assertEqual(brain.step.call_args.args[0], "write a short note, then save it.")
        brain.compose.assert_not_called()

    def test_blocks_a_menu_toggle_when_it_returns_to_the_same_view(self):
        file_menu = Control("MenuItem", "File", runtime_id=(1, 2), point=(20, 10))
        focused_file = Control("MenuItem", "File", state="focused", runtime_id=(1, 2), point=(21, 10))
        desktop = Fixture([
            frame(file_menu, Control("Button", "New card")),
            frame(focused_file, Control("MenuItem", "Open")),
            frame(Control("Button", "New card", state="focused"), focused_file),
            frame(text=("Card created",)),
        ])
        result, brain = self.run_agent([
            AgentStep("click", "c1", "File"), AgentStep("click", "c1", "File"),
            AgentStep("click", "c2", "Click: File"), AgentStep("click", "c1", "New card"),
            AgentStep("finish", "Card created", "Created a card."),
        ], desktop)
        self.assertEqual(result.status, "completed")
        self.assertEqual([step.target for step in desktop.actions], ["c1", "c1", "c1"])
        self.assertIn(("click", "c2"), brain.step.call_args_list[2].args[1]["failed_actions"])
        self.assertIn("Do not repeat click c2", brain.step.call_args_list[3].args[2][-1])

    def test_compose_enforces_the_requested_item_count(self):
        ollama = Mock(model="local")
        ollama._chat.side_effect = [
            '{"items":["Check the battery","Charge the camera"]}',
            '{"items":["Check the battery"]}',
        ]
        brain = AgentBrain(ollama)
        self.assertEqual(brain.compose("two-item camera checklist"), "1. Check the battery\n2. Charge the camera")
        items = ollama._chat.call_args.kwargs["schema"]["properties"]["items"]
        self.assertEqual((items["minItems"], items["maxItems"]), (2, 2))
        with self.assertRaisesRegex(JarvisError, "requested 2 draft items"):
            brain.compose("a list of two items to check")

    def test_replans_from_controls_that_appear_after_each_action(self):
        desktop = Fixture([
            frame(Control("Button", "New card")),
            frame(Control("Edit", "Title", state="editable"), Control("Button", "Save card")),
            frame(Control("Edit", "Title", "Budget Review", "editable"), Control("Button", "Save card")),
            frame(text=("Card saved: Budget Review",)),
        ])
        result, brain = self.run_agent([
            AgentStep("click", "c1"),
            AgentStep("fill", "c1", "Budget Review"),
            AgentStep("click", "c2"),
            AgentStep("finish", "Card saved: Budget Review", "Created the card."),
        ], desktop)
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(desktop.actions), 3)
        self.assertIn("c1 Edit: Title [editable]", brain.step.call_args_list[1].args[1]["controls"])
        self.assertIn("screen changed", brain.step.call_args_list[1].args[2][0])

    def test_looks_at_pixels_when_visible_controls_do_not_show_the_target(self):
        desktop = Fixture([frame(), frame(text=("Board opened",))])
        result, brain = self.run_agent([
            AgentStep("look"), AgentStep("point", "500,340"), AgentStep("finish", "Board opened", "Opened the board."),
        ], desktop, vision=True)
        self.assertEqual(result.status, "completed")
        self.assertEqual(desktop.actions, [AgentStep("point", "500,340")])
        self.assertEqual(brain.step.call_args_list[1].args[3], "local screenshot")

    def test_rejects_consequential_action_when_confirmation_is_declined(self):
        desktop = Fixture([frame(Control("Button", "Send update"))])
        confirm = Mock(return_value=False)
        result, _ = self.run_agent([AgentStep("click", "c1")], desktop, confirm=confirm)
        self.assertEqual(result.status, "declined")
        self.assertEqual(desktop.actions, [])
        confirm.assert_called_once_with("Activate Send update in Task board?")

    def test_stale_target_is_observed_again_before_the_next_action(self):
        desktop = Fixture([frame(Control("Button", "Open panel")), frame(text=("Panel shown",))])
        perform = desktop.perform
        def changed_once(step, screen):
            if desktop.perform.call_count == 1:
                raise ScreenChanged("Moved.")
            perform(step, screen)

        desktop.perform = Mock(side_effect=changed_once)
        result, brain = self.run_agent([
            AgentStep("click", "c1"), AgentStep("click", "c1"), AgentStep("finish", "Panel shown", "Panel opened."),
        ], desktop)
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(desktop.actions), 1)
        self.assertIn("No input was sent", " ".join(brain.step.call_args_list[1].args[2]))

    def test_retries_observation_when_the_foreground_changes_during_read(self):
        initial = frame(Control("Button", "Open panel"))
        after = frame(text=("Panel shown",))
        desktop = Fixture([initial, after])
        desktop.observe = Mock(side_effect=[ScreenChanged("Foreground changed."), initial, after, after])
        result, brain = self.run_agent(
            [AgentStep("click", "c1"), AgentStep("finish", "Panel shown", "Panel opened.")], desktop,
        )
        self.assertEqual(result.status, "completed")
        self.assertEqual(desktop.actions, [AgentStep("click", "c1")])
        self.assertEqual(brain.step.call_args_list[0].args[1]["controls"], ["c1 Button: Open panel"])

    def test_remembered_visible_text_stays_available_after_switching_windows(self):
        desktop = Fixture([
            frame(text=("Order ID Cedar-42",), title="Orders"),
            frame(Control("Edit", "Reference"), title="Draft"),
            frame(text=("Draft reference Cedar-42",), title="Draft"),
        ])
        result, brain = self.run_agent([
            AgentStep("remember", "Cedar-42"), AgentStep("focus", "w1"),
            AgentStep("fill", "c1", "Cedar-42"), AgentStep("finish", "Draft reference Cedar-42", "Draft filled."),
        ], desktop)
        self.assertEqual(result.status, "completed")
        self.assertIn("Remembered on screen: Cedar-42", brain.step.call_args_list[2].args[2])

    def test_does_not_claim_success_for_invented_evidence(self):
        desktop = Fixture([frame(Control("Button", "Open panel"))])
        reply = AgentStep("finish", "Panel closed", "Finished.")
        result, _ = self.run_agent([reply, reply], desktop)
        self.assertEqual(result.status, "error")
        self.assertEqual(desktop.actions, [])

    def test_reads_back_new_visible_success_before_issuing_more_input(self):
        desktop = Fixture([frame(Control("Button", "Open panel")), frame(text=("Panel opened",))])
        brain = Mock(vision=False)
        brain.step.return_value = AgentStep("click", "c1")
        brain.verify.return_value = AgentStep("finish", "Panel opened", "The panel is open.")
        result = DesktopAgent(brain, desktop).run("Open the panel", Mock(), Mock(), Mock(), lambda: False)
        self.assertEqual(result.message, "The panel is open.")
        brain.step.assert_called_once()
        self.assertEqual(len(desktop.actions), 1)

    def test_stops_when_the_users_explicit_screen_check_appears(self):
        desktop = Fixture([frame(Control("Button", "Open panel")), frame(text=("Panel is open",))])
        brain = Mock(vision=False)
        brain.step.return_value = AgentStep("click", "c1")
        runner = DesktopAgent(brain, desktop)
        result = runner.run(
            "Open the panel. Verify that the panel is open.", Mock(), Mock(), Mock(), lambda: False,
        )
        self.assertEqual(result.message, "Verified on screen that the panel is open.")
        brain.step.assert_called_once()
        brain.verify.assert_not_called()

    def test_model_action_schema_uses_live_editor_ids_and_excludes_failed_actions(self):
        observation = frame(
            Control("Edit", "Name", state="editable, focused"),
            Control("Button", "Discard"),
            Control("Button", "Keep"),
        ).brief()
        observation["failed_actions"] = [("click", "c2"), ("type", "")]
        schema, actions = _step_schema(observation, False)
        by_action = {
            action: item["properties"]["target"]
            for item in schema["oneOf"] for action in item["properties"]["action"]["enum"]
        }
        self.assertEqual(by_action["click"]["enum"], ["c3"])
        self.assertEqual(by_action["fill"]["enum"], ["c1"])
        self.assertNotIn("point", actions)
        self.assertNotIn("type", actions)

    def test_voice_routes_a_goal_directly_to_the_desktop_agent(self):
        voice = Mock()
        voice.listen.side_effect = ["Hey Jarvis, take over, and prepare the board", "Hey Jarvis, quit"]
        agent = Mock()
        agent.run.return_value = Turn("Board is ready.", Action.DESKTOP_AGENT)
        with redirect_stdout(io.StringIO()), self.assertRaises(EOFError):
            _session(Mock(), voice, "Hey Jarvis", agent=agent)
        self.assertEqual(agent.run.call_args.args[0], "prepare the board")

    def test_voice_cancel_is_listened_for_while_the_model_works(self):
        agent = Mock()
        voice = Mock()
        voice.listen.return_value = "Cancel the task."
        finished = Event()

        def wait_for_cancel(goal, confirm, ask, report, cancel):
            while not cancel():
                finished.wait(0.02)
            finished.set()
            return Turn("Stopped.", Action.DESKTOP_AGENT, status="declined")

        agent.run.side_effect = wait_for_cancel
        result = run_in_voice(agent, "Update the board", voice, str, Mock(), Mock(), Mock(), lambda: False)
        self.assertEqual(result.status, "declined")
        self.assertTrue(finished.wait(1))
