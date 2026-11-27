"""Exercise provider-authenticated context publication on a private session bus."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from dbus_next import NameFlag, RequestNameReply
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method

from unity_automation import ENGINE_INTERFACE, ENGINE_PATH, engine_name
from unity_automation.context import CONTEXT_BUS, CONTEXT_PATH, SINK_INTERFACE, SINK_PATH
from unity_automation.unity import BusError, call


class ContextProvider(ServiceInterface):
    def __init__(self):
        super().__init__(CONTEXT_BUS)
        self.reads = 0

    @method()
    def GetSnapshot(self) -> 's':
        self.reads += 1
        raise RuntimeError("Automation must consume published context")


@unittest.skipUnless(os.environ.get("UNITY_AUTOMATION_TEST_BUS") == "1", "requires a private D-Bus session")
class IPCTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_identity_revisions_requirements_and_disconnect(self):
        with tempfile.TemporaryDirectory(prefix="automation-bus-") as directory:
            path = Path(directory)
            environment = os.environ | {"XDG_RUNTIME_DIR": str(path), "XDG_DATA_HOME": str(path / "data")}
            client = await MessageBus().connect()
            provider = await MessageBus().connect()
            fixture = ContextProvider()
            provider.export(CONTEXT_PATH, fixture)
            self.assertEqual(await provider.request_name(CONTEXT_BUS, NameFlag.DO_NOT_QUEUE), RequestNameReply.PRIMARY_OWNER)
            daemon = await asyncio.create_subprocess_exec(sys.executable, "-m", "unity_automation", "daemon", env=environment)
            credential = path / "unity-automation" / "engine.token"

            async def state():
                raw, = await call(client, engine_name(), ENGINE_PATH, ENGINE_INTERFACE, "GetState", "s", [credential.read_text()])
                return json.loads(raw)

            async def wait_for(predicate):
                async with asyncio.timeout(4):
                    while True:
                        try:
                            current = await state()
                        except (FileNotFoundError, BusError):
                            current = None
                        if current and predicate(current):
                            return current
                        await asyncio.sleep(.03)

            async def publish(revision, data, sender=provider):
                return await call(sender, engine_name(), SINK_PATH, SINK_INTERFACE, "PublishSnapshot", "s",
                                  [json.dumps({"api_version": 1, "revision": revision, "data": data})])

            try:
                await wait_for(lambda current: True)
                raw, = await call(provider, engine_name(), SINK_PATH, SINK_INTERFACE, "GetRequirements")
                self.assertNotIn("focus", json.loads(raw)["fields"])
                with self.assertRaises(BusError) as rejected:
                    await publish(1, {"workload": "Coding"}, client)
                self.assertEqual(rejected.exception.name, "org.freedesktop.DBus.Error.AccessDenied")
                await publish(1, {"workload": "Coding"})
                await wait_for(lambda current: current["context"]["workload"] == "Coding")
                await publish(1, {"workload": "Coding"})
                with self.assertRaises(BusError):
                    await publish(1, {"workload": "Meetings"})
                await publish(2, {"workload": "Meetings"})
                await wait_for(lambda current: current["context"]["workload"] == "Meetings")
                with self.assertRaises(BusError):
                    await publish(1, {"workload": "Coding"})
                await provider.release_name(CONTEXT_BUS)
                await wait_for(lambda current: not current["context"]["available"])
                await provider.request_name(CONTEXT_BUS, NameFlag.DO_NOT_QUEUE)
                await asyncio.sleep(.04)
                await publish(1, {"workload": "Gaming"})
                await wait_for(lambda current: current["context"]["workload"] == "Gaming")
                rule = {"id": "", "name": "App condition", "kind": "routine", "enabled": False,
                        "script": 'when context.focus.app == "code"\ndo notify {"title":"Ready"}'}
                await call(client, engine_name(), ENGINE_PATH, ENGINE_INTERFACE, "SaveRule", "ss",
                           [credential.read_text(), json.dumps(rule)])
                raw, = await call(provider, engine_name(), SINK_PATH, SINK_INTERFACE, "GetRequirements")
                self.assertIn("focus", json.loads(raw)["fields"])
                self.assertEqual(fixture.reads, 0)
            finally:
                if daemon.returncode is None:
                    daemon.terminate()
                await asyncio.wait_for(daemon.wait(), timeout=5)
                provider.disconnect()
                client.disconnect()
                await asyncio.gather(provider.wait_for_disconnect(), client.wait_for_disconnect())
                provider._finalize()
                client._finalize()
            self.assertFalse(credential.exists())
