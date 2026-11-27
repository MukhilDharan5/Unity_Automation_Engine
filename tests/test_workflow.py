"""Regression coverage for visual compilation, group moves, and action defaults."""

import ast
import asyncio
from copy import deepcopy
import json
import unittest

from unity_automation.engine import Engine, Store
from unity_automation.script import Action, RuleError, parse, truth
from unity_automation.templates import DEMO_PHONE, mode_templates, routine_templates
from unity_automation.unity import command_payload
from unity_automation.workflow import from_source, move_blocks, new_step, new_trigger, to_source


def program_signature(program):
    def steps(values):
        return [(step.kind, ast.dump(step.test) if step.test else None, step.seconds, step.action,
                 steps(step.then_steps), steps(step.else_steps)) for step in values]
    return (program.trigger, ast.dump(program.test) if program.test else None,
            program.schedule, steps(program.steps), steps(program.leave))


class WorkflowTests(unittest.TestCase):
    def test_existing_routines_and_modes_keep_their_execution(self):
        examples = [("routine", source) for _, _, source in routine_templates(DEMO_PHONE)]
        examples += [("mode", source) for _, _, source in mode_templates()]
        examples += [("routine", f'when {test}\ndo notify {{"title":"Legacy"}}') for test in (
            'not (context.idle == true or context.compiling == false)',
            'context.compiling',
            'context["compiling"]',
            'context["a.b"] == "None of these"',
            'context.activity == ("Coding",)',
            'context.workload in ["Coding", "Meetings"]',
            'context.compiling in [True, False]',
            '"Coding" == context.workload',
            'devices["legacy-peer"].connected is not unknown',
        )]
        for kind, source in examples:
            with self.subTest(source=source):
                output = to_source(from_source(source, kind), kind)
                self.assertEqual(program_signature(parse(source, kind)), program_signature(parse(output, kind)))

    def test_multiple_triggers_compile_with_all_and_any_semantics(self):
        workflow = from_source('when manual\ndo notify {"title":"Ready"}', "routine")
        workflow["triggers"]["items"] = [new_trigger("compiling"), new_trigger("battery", DEMO_PHONE)]
        facts = {"context": {"compiling": True}, "devices": {DEMO_PHONE: {"state": {"battery": {"level": 60}}}}}
        self.assertFalse(truth(parse(to_source(workflow, "routine")).test, facts))
        workflow["triggers"]["kind"] = "any"
        self.assertTrue(truth(parse(to_source(workflow, "routine")).test, facts))
        self.assertIsNone(truth(parse(to_source(workflow, "routine")).test, {}))

    def test_group_moves_preserve_order_and_reject_self_nesting_atomically(self):
        workflow = from_source('when manual\ndo notify {"title":"First"}', "routine")
        second, branch = new_step("wait"), new_step("if")
        child = new_step("notify")
        branch["then"].append(child)
        workflow["steps"].extend([second, branch])
        first = workflow["steps"][0]
        move_blocks(workflow, {first["id"], second["id"]}, branch["otherwise"], 0)
        self.assertEqual(branch["otherwise"], [first, second])
        before = deepcopy(workflow)
        with self.assertRaises(RuleError):
            move_blocks(workflow, {branch["id"]}, branch["then"], 0)
        self.assertEqual(workflow, before)
        move_blocks(workflow, {branch["id"], child["id"]}, workflow["steps"], 0)
        self.assertEqual(workflow["steps"], [branch])
        self.assertEqual(branch["then"], [child])

    def test_optional_legacy_parameters_and_shared_root_are_preserved(self):
        for feature, command, payload in (("audio", "start", {}), ("screen", "start", {"source": "desktop"}),
                                          ("scrcpy", "start", {}), ("browsing", "list", {"id": ""})):
            source = f'when manual\ndo unity "{DEMO_PHONE}" {feature} {command} {json.dumps(payload)}'
            output = to_source(from_source(source, "routine"), "routine")
            self.assertEqual(parse(output).steps[0].action.payload, payload)
        self.assertEqual(new_step("browsing-list", DEMO_PHONE)["action"].payload, {"id": ""})

    def test_repeated_message_actions_get_fresh_request_ids(self):
        action = new_step("sms-sendSms", DEMO_PHONE)["action"]
        first = json.loads(command_payload(action))["args"]["nonce"]
        second = json.loads(command_payload(action))["args"]["nonce"]
        self.assertNotEqual(first, second)
        self.assertEqual(len(first), 32)
        self.assertEqual(action.payload["args"]["nonce"], "auto")
        explicit = Action("unity", {"method": "sendSms", "args": {"nonce": "a" * 32}}, DEMO_PHONE, "sms", "messages")
        self.assertEqual(json.loads(command_payload(explicit))["args"]["nonce"], "a" * 32)


class VisualExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_visual_branch_wait_and_multiple_actions_run_through_engine(self):
        calls = []
        async def execute(action):
            calls.append(action.payload["title"])
        workflow = from_source('when manual\ndo notify {"title":"First"}', "routine")
        branch = new_step("if")
        branch["then"] = [new_step("notify"), new_step("wait"), new_step("notify")]
        branch["then"][1]["seconds"] = .001
        workflow["steps"].append(branch)
        engine = Engine(Store(None), execute)
        try:
            rule = engine.save({"id": "", "name": "Visual", "kind": "routine", "enabled": False,
                                "script": to_source(workflow, "routine")})
            engine.update_context({"compiling": True}, "test")
            run = engine.run(rule)
            await engine.runs[run].task
            await asyncio.sleep(0)
            self.assertEqual(calls, ["First", "Routine update", "Routine update"])
            self.assertEqual(engine.history[0]["status"], "completed")
        finally:
            await engine.close()
