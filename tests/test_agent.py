import io
import unittest
from contextlib import redirect_stdout
from threading import Event
from unittest.mock import Mock

from jarvis.__main__ import _session
from jarvis.agent import Control, DesktopAgent, Observation, ScreenChanged
from jarvis.agent_model import AgentStep, _step_schema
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
        voice.listen.side_effect = ["Hey Jarvis, take over and prepare the board", "Hey Jarvis, quit"]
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
