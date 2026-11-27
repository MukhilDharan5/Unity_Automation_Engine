import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unity_automation.context import snapshot
from unity_automation.engine import Blocked, Engine, Store
from unity_automation.script import Action, RuleError, condition, parse, truth
from unity_automation.unity import operation_result


class ScriptTests(unittest.TestCase):
    def test_missing_data_and_boolean_short_circuit(self):
        facts = {"context": {"compiling": None}, "devices": {"phone": {"connected": False}}}
        self.assertIsNone(truth(condition("context.compiling == false"), facts))
        self.assertTrue(truth(condition("context.compiling is unknown"), facts))
        self.assertFalse(truth(condition('devices["phone"].connected and context.compiling'), facts))
        self.assertTrue(truth(condition("true or context.compiling"), facts))
        self.assertFalse(truth(condition("true == 1"), facts))

    def test_rejects_executable_expressions_and_secrets(self):
        for source in (
            'when __import__("os").system("id")\ndo notify {"title":"invalid"}',
            'when manual\ndo launch {"app":"/tmp/script.desktop"}',
            'when manual\nif context.compiling == true\nwait 10s',
            'when at 09:00 on mon,mon\nwait 2s',
            'when manual\nwait until true',
            'when manual\ndo unity "' + "a" * 32 + '" unlock unlock {"credential":"1234"}',
        ):
            with self.subTest(source=source), self.assertRaises(RuleError):
                parse(source)

    def test_versioned_context_data_and_result_status(self):
        revision, data = snapshot(json.dumps({
            "api_version": 1, "revision": 4,
            "data": {"activity": ["Compiling"], "focus": None, "sources": {"media": {"status": "live"}},
                     "media_playing": False, "workload": "Compiling", "workload_names": ["Compiling", "Coding"]},
        }))
        self.assertEqual(revision, 4)
        self.assertTrue(truth(condition('context.workload == "Compiling" and "Coding" in context.workload_names'),
                              {"context": data}))
        self.assertFalse(data["media_playing"])
        with self.assertRaisesRegex(RuleError, "API v1"):
            snapshot('{"api_version": 2}')
        action = Action("unity", {}, feature="samsung_routines", command="hotspot_on")
        self.assertIn("unconfirmed", operation_result({"result": {"state": "trigger_sent", "confirmed": False}}, action))
        with self.assertRaises(Blocked):
            operation_result({"result": {"state": "user_action_required"}}, action)


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.engine = Engine(Store(None), self.execute)

    async def asyncTearDown(self):
        await self.engine.close()

    async def execute(self, action):
        self.calls.append(action.payload["title"])

    def save(self, source, *, kind="routine", enabled=False, name="Test"):
        return self.engine.save({"id": "", "name": name, "kind": kind, "script": source, "enabled": enabled})

    async def finish(self, identifier):
        await asyncio.gather(self.engine.runs[identifier].task, return_exceptions=True)
        return next(entry for entry in self.engine.history if entry["id"] == identifier)

    async def test_wait_and_nested_branch_use_new_context(self):
        identifier = self.save('''when manual
wait until context.compiling == false within 1s
if context.focus.app == "terminal" then
  if context.idle == false
    do notify {"title":"Terminal ready"}
  else
    do notify {"title":"Idle"}
  end
else
  do notify {"title":"Other"}
end
wait 0.01s
do notify {"title":"Done"}
''')
        self.engine.update_context({"compiling": True}, "test")
        run = self.engine.run(identifier)
        await asyncio.sleep(0.02)
        self.assertEqual(self.calls, [])
        self.engine.update_context({"compiling": False, "focus": {"app": "terminal"}, "idle": False}, "test")
        self.assertEqual((await self.finish(run))["status"], "completed")
        self.assertEqual(self.calls, ["Terminal ready", "Done"])

    async def test_unknown_does_not_take_else_and_cancel_stops_after_wait(self):
        identifier = self.save('''when manual
if context.idle == true
  do notify {"title":"Idle"}
else
  do notify {"title":"Active"}
end
wait 30s
do notify {"title":"Too late"}
''')
        self.assertEqual((await self.finish(self.engine.run(identifier)))["status"], "blocked")
        self.assertEqual(self.calls, [])
        self.engine.update_context({"idle": False}, "test")
        run = self.engine.run(identifier)
        await asyncio.sleep(0)
        self.engine.cancel(run)
        self.assertEqual((await self.finish(run))["status"], "cancelled")
        self.assertEqual(self.calls, ["Active"])

    async def test_condition_edges_preserve_last_value_and_edits_do_not_rearm(self):
        identifier = self.save('when context.compiling\ndo notify {"title":"Started"}', enabled=True)
        self.engine.update_context({"compiling": True}, "test")
        self.engine.evaluate()
        await self.finish(self.engine.by_rule[identifier].id)
        self.engine.update_context({}, "offline")
        self.engine.evaluate()
        self.engine.update_context({"compiling": True}, "test")
        self.engine.evaluate()
        previous = self.engine.rules[identifier].record()
        self.engine.save(previous | {"name": "Rename", "script": previous["script"] + "\n# keep trigger"})
        self.engine.evaluate()
        self.assertFalse(self.engine.by_rule)
        self.assertEqual(self.calls, ["Started"])
        self.engine.update_context({"compiling": False}, "test")
        self.engine.evaluate()
        self.engine.update_context({"compiling": True}, "test")
        with patch("unity_automation.engine.monotonic", return_value=self.engine.last_automatic_start[identifier] + 3):
            self.engine.evaluate()
        await self.finish(self.engine.by_rule[identifier].id)
        self.assertEqual(self.calls, ["Started", "Started"])

    async def test_leave_cancels_pending_enter_steps(self):
        identifier = self.save('''when context.idle
enter
  do notify {"title":"Entered"}
  wait 1h
  do notify {"title":"After enter"}
leave
  do notify {"title":"Left"}
''', kind="mode", enabled=True)
        self.engine.update_context({"idle": True}, "test")
        self.engine.evaluate()
        await asyncio.sleep(0)
        self.assertTrue(self.engine.modes[identifier])
        self.engine.update_context({}, "offline")
        self.engine.evaluate()
        self.assertTrue(self.engine.modes[identifier])
        self.engine.update_context({"idle": False}, "test")
        self.engine.evaluate()
        await self.finish(self.engine.by_rule[identifier].id)
        self.assertFalse(self.engine.modes[identifier])
        self.assertEqual(self.calls, ["Entered", "Left"])
        self.assertEqual({entry["status"] for entry in self.engine.history}, {"cancelled", "completed"})

    async def test_schedule_and_mode_selection_survive_restart(self):
        now = lambda: datetime(2026, 11, 6, 9, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "automations.json"
            self.engine = Engine(Store(path), self.execute, now=now)
            self.engine.update_context({"clock": {"time": "09:00", "day": "fri", "date": "2026-11-06"}}, "test")
            schedule = self.save('when at 09:00 on fri\ndo notify {"title":"Scheduled"}', enabled=True)
            mode = self.save('when manual\nenter\nleave\n  do notify {"title":"Left"}', kind="mode", name="Focus")
            self.engine.set_mode(mode, True)
            await self.finish(self.engine.by_rule[mode].id)
            self.engine.evaluate()
            await self.finish(self.engine.by_rule[schedule].id)
            await self.engine.close()
            self.engine = Engine(Store(path), self.execute, now=now)
            self.assertTrue(self.engine.modes[mode])
            self.engine.update_context({"clock": {"time": "09:00", "day": "fri", "date": "2026-11-06"}}, "test")
            self.engine.evaluate()
            self.assertFalse(self.engine.runs)
            self.engine.set_mode(mode, False)
            await self.finish(self.engine.by_rule[mode].id)
            self.assertEqual(self.calls, ["Scheduled", "Left"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            await self.engine.close()


class EventDrivenEngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_latches_a_brief_matching_update(self):
        calls = []
        async def execute(action):
            calls.append(action.payload["title"])
        engine = Engine(Store(None), execute)
        try:
            rule = engine.save({"id": "", "name": "Wait", "kind": "routine", "enabled": False,
                                "script": 'when manual\nwait until context.compiling == true within 1s\n'
                                          'do notify {"title":"Seen"}'})
            engine.update_context({"compiling": False}, "test")
            run = engine.run(rule)
            await asyncio.sleep(0)
            engine.update_context({"compiling": True}, "test")
            engine.update_context({"compiling": False}, "test")
            await asyncio.wait_for(engine.runs[run].task, 0.5)
            self.assertEqual(calls, ["Seen"])
        finally:
            await engine.close()

    async def test_condition_engine_sleeps_until_facts_change(self):
        async def execute(action):
            pass
        engine = Engine(Store(None), execute)
        with patch.object(engine, "evaluate", wraps=engine.evaluate) as evaluate:
            worker = asyncio.create_task(engine.watch())
            try:
                await asyncio.sleep(0.01)
                initial = evaluate.call_count
                await asyncio.sleep(1.1)
                self.assertEqual(evaluate.call_count, initial)
                engine.update_context({"idle": False}, "test")
                await asyncio.sleep(0.01)
                self.assertGreater(evaluate.call_count, initial)
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                await engine.close()

    async def test_feedback_cooldown_has_a_deadline_without_a_poll_loop(self):
        calls = []
        async def execute(action):
            calls.append(action.payload["title"])
        engine = Engine(Store(None), execute)
        worker = asyncio.create_task(engine.watch())
        try:
            engine.save({"id": "", "name": "Cooldown", "kind": "routine", "enabled": True,
                         "script": 'when context.compiling\ndo notify {"title":"Started"}'})
            engine.update_context({"compiling": True}, "test")
            async with asyncio.timeout(1):
                while not calls or engine.runs:
                    await asyncio.sleep(0.01)
            engine.update_context({"compiling": False}, "test")
            engine.update_context({"compiling": True}, "test")
            self.assertEqual(calls, ["Started"])
            async with asyncio.timeout(3):
                while len(calls) < 2:
                    await asyncio.sleep(0.01)
            self.assertEqual(calls, ["Started", "Started"])
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            await engine.close()
