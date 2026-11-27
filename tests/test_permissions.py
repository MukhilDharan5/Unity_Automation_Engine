import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from dbus_next import Variant

from unity_automation.context import ContextIngress, LEASE_SECONDS, snapshot
from unity_automation.engine import Engine, Store
from unity_automation.script import Action, RuleError
from unity_automation.unity import DEVICE, MANAGER, OPERATION, Unity


class PermissionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_control_and_owned_receipts_are_used_on_unity(self):
        device_id = "a" * 32
        devices = {device_id: {"connected": True, "capabilities": {"ringer": {"status": "available"}}}}
        updates = []
        bus = type("Bus", (), {"unique_name": ":1.5"})()
        client = Unity(bus, updates.append, lambda: devices)
        client.owner = ":1.10"
        seen = []
        async def reply(bus, owner, path, interface, member, signature="", body=(), timeout=6):
            seen.append((interface, member, body))
            if member == "RequestAccess":
                self.assertEqual(body[1], ["control"])
                return [":1.5"]
            if member == "GetAccessStatus":
                return [json.dumps({"approved": True, "requested": True, "scopes": ["control"]})]
            if member == "Get":
                return [Variant("u", 1)]
            if member == "Execute":
                return ["/org/unityconnect/operations/o_" + "b" * 32]
            if member == "GetStatus":
                return [json.dumps({"status": "completed", "result": {"state": "applied"}, "error": ""})]
            self.fail("Unexpected read " + member)
        with patch("unity_automation.unity.call", side_effect=reply):
            await client.request_scopes(True)
            await client.refresh(client.owner)
            await client.execute(Action("unity", {"mode": "dnd"}, device_id, "ringer", "set"))
        self.assertEqual(client.access["scopes"], ["control"])
        self.assertIn((OPERATION, "GetStatus", ()), seen)
        self.assertFalse(any(member in ("GetState", "GetAll", "ListDevices") for _, member, _ in seen))

    async def test_context_is_the_only_source_of_device_and_clock_facts(self):
        async def execute(action):
            return None
        engine = Engine(Store(None), execute)
        self.assertEqual(engine.facts()["clock"], {})
        snapshot = {"devices": {"phone": {"connected": True}},
                    "clock": {"time": "08:30", "day": "sat", "date": "2026-11-07"}}
        engine.update_context(snapshot, "test")
        self.assertEqual(engine.facts()["devices"], snapshot["devices"])
        self.assertEqual(engine.facts()["clock"], snapshot["clock"])
        engine.update_context({}, "provider disconnected")
        self.assertEqual(engine.facts()["devices"], {})
        self.assertEqual(engine.facts()["clock"], {})
        await engine.close()

    async def test_expired_provider_clears_facts_and_heartbeat_can_restore_them(self):
        engine = Engine(Store(None), AsyncMock())
        ingress = ContextIngress(None, engine)
        packet = json.dumps({"api_version": 1, "revision": 7, "data": {"workload": "Coding"}})
        ingress.receive(packet)
        ingress.last_received -= LEASE_SECONDS + 1
        ingress.expire()
        self.assertEqual(engine.context, {})
        ingress.receive(packet)
        self.assertEqual(engine.context["workload"], "Coding")
        with self.assertRaises(RuleError):
            ingress.receive(json.dumps({"api_version": 1, "revision": 8, "data": {"focus": {"app": "test"}}}))
        self.assertEqual(engine.context["workload"], "Coding")
        await engine.close()

    async def test_wait_observes_a_brief_update_and_manual_mode_change(self):
        actions = []
        async def execute(action):
            actions.append(action.payload["title"])
        engine = Engine(Store(None), execute)
        mode = engine.save({"id": "", "name": "Focus", "kind": "mode", "enabled": False,
                            "script": 'when manual\nenter\n do notify {"title":"entered"}'})
        routine = engine.save({"id": "", "name": "Wait", "kind": "routine", "enabled": False,
                               "script": f'when manual\nwait until context.compiling == true within 1s\n'
                                         f'wait until modes["{mode}"] == true within 1s\n'
                                         'do notify {"title":"done"}'})
        try:
            run = engine.run(routine)
            await asyncio.sleep(0)
            engine.update_context({"compiling": True}, "test")
            engine.update_context({"compiling": False}, "test")
            await asyncio.sleep(.01)
            engine.set_mode(mode, True)
            await engine.runs[run].task
            await asyncio.sleep(0)
            self.assertIn("done", actions)
        finally:
            await engine.close()


class SnapshotTests(unittest.TestCase):
    def test_rejects_invalid_shapes_before_replacing_live_data(self):
        for data in ({"devices": {"phone": {}}}, {"applications": ["bad"]},
                     {"sources": {"focus": None}}, {"choices": {"phone": {"call": [[1, "call"]]}}},
                     {"focus": []}, {"workload": float("nan")}):
            with self.subTest(data=data), self.assertRaises(RuleError):
                snapshot(json.dumps({"api_version": 1, "revision": 1, "data": data}))
