"""Client of Unity Linux's versioned session D-Bus API."""

import asyncio
from copy import deepcopy
from contextlib import suppress
import json
import re
from uuid import uuid4

from dbus_next import Message, MessageType

from . import APP_NAME
from .engine import Blocked, clean
from .script import RuleError, ScriptResult


BUS = "org.unityconnect"
MANAGER = BUS + ".Manager1"
MANAGER_PATH = "/org/unityconnect/Manager"
DEVICE = BUS + ".Device1"
DEVICE_PREFIX = "/org/unityconnect/devices/d_"
OPERATION = BUS + ".Operation1"
OPERATION_PATH = re.compile(r"/org/unityconnect/operations/o_[0-9a-f]{32}\Z")
DBUS = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"
PROPERTIES = "org.freedesktop.DBus.Properties"


class BusError(RuleError):
    def __init__(self, name, message):
        super().__init__(message or name)
        self.name = name


async def call(bus, owner, path, interface, member, signature="", body=(), timeout=6):
    try:
        reply = await asyncio.wait_for(bus.call(Message(
            destination=owner, path=path, interface=interface, member=member,
            signature=signature, body=list(body),
        )), timeout=timeout)
    except (TimeoutError, OSError, EOFError) as error:
        raise BusError("", f"{member} could not reach its service or timed out") from error
    if reply.message_type == MessageType.ERROR:
        message = reply.body[0] if reply.body else ""
        raise BusError(reply.error_name, clean(message))
    return reply.body


def object_json(text):
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        raise RuleError("Unity returned an invalid JSON snapshot") from None
    if not isinstance(value, dict):
        raise RuleError("Unity returned an unexpected snapshot")
    return value


def command_payload(action):
    payload = deepcopy(action.payload)
    if (action.feature == "sms" and action.command == "messages" and payload.get("method") == "sendSms"
            and payload.get("args", {}).get("nonce") == "auto"):
        payload["args"]["nonce"] = uuid4().hex
    return json.dumps(payload, ensure_ascii=True, allow_nan=False)


class Unity:
    def __init__(self, bus, update, devices):
        self.bus, self.update, self.device_context = bus, update, devices
        self.owner = ""
        self.saw_owner_change = False
        self.access = {}
        self.desired = []
        self.requested_owner = ""
        self.event = asyncio.Event()
        self.operations = {}
        self.target_locks = {}
        self.request_lock = asyncio.Lock()

    async def manager(self, owner, method, signature="", body=(), timeout=6):
        return await call(self.bus, owner, MANAGER_PATH, MANAGER, method, signature, body, timeout)

    def publish(self, status, detail, scopes=(), requested=()):
        self.access = {"status": status, "detail": detail, "scopes": list(scopes),
                       "requested": list(requested), "client": self.bus.unique_name if requested else ""}
        self.update(self.access)

    def set_owner(self, owner):
        if owner != self.owner or not self.access:
            self.owner = owner
            self.requested_owner = ""
            self.publish("available" if owner else "offline",
                         "Unity is available for actions" if owner else "Start the Unity Linux service")
            for event in self.operations.values():
                event.set()
            self.event.set()

    def handle_message(self, message):
        if message.message_type != MessageType.SIGNAL:
            return
        if (message.sender == DBUS and message.interface == DBUS
                and message.member == "NameOwnerChanged" and message.body[0] == BUS):
            self.saw_owner_change = True
            self.set_owner(message.body[2])
        elif message.sender == self.owner and message.member == "Changed":
            if message.interface == MANAGER and message.body == [MANAGER_PATH]:
                self.event.set()
            if message.interface == OPERATION:
                event = self.operations.get((message.sender, message.path))
                if event is not None:
                    event.set()

    async def watch(self):
        self.bus.add_message_handler(self.handle_message)
        try:
            for rule in (
                f"type='signal',sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged',arg0='{BUS}'",
                f"type='signal',sender='{BUS}',interface='{MANAGER}',member='Changed',arg0='{MANAGER_PATH}'",
                f"type='signal',sender='{BUS}',interface='{OPERATION}',member='Changed'",
            ):
                await call(self.bus, DBUS, DBUS_PATH, DBUS, "AddMatch", "s", [rule])
            try:
                (owner,) = await call(self.bus, DBUS, DBUS_PATH, DBUS, "GetNameOwner", "s", [BUS])
            except BusError as error:
                if error.name != DBUS + ".Error.NameHasNoOwner":
                    raise
                owner = ""
            if not self.saw_owner_change:
                self.set_owner(owner)
            while True:
                self.event.clear()
                owner = self.owner
                if owner:
                    try:
                        await self.refresh(owner)
                    except RuleError as error:
                        if owner == self.owner:
                            self.publish("error", clean(str(error)))
                try:
                    await asyncio.wait_for(self.event.wait(), timeout=5)
                except TimeoutError:
                    pass
                await asyncio.sleep(0.25)
        finally:
            self.bus.remove_message_handler(self.handle_message)

    async def request_scopes(self, control):
        if not self.owner:
            raise Blocked("Start the Unity Linux service before requesting access")
        if not control:
            raise RuleError("Context Engine supplies readings. Request Unity control for actions.")
        scopes = ["control"]
        async with self.request_lock:
            owner = self.owner
            (client,) = await self.manager(owner, "RequestAccess", "sas", [APP_NAME, scopes])
            if owner != self.owner:
                raise Blocked("Unity restarted. Request access again.")
            self.desired, self.requested_owner = scopes, owner
            self.event.set()
            return client

    async def refresh(self, owner):
        (version,) = await call(self.bus, owner, MANAGER_PATH, PROPERTIES, "Get", "ss", [MANAGER, "ApiVersion"])
        if version.value != 1:
            raise RuleError("This engine needs Unity D-Bus API v1")
        async with self.request_lock:
            if self.desired and self.requested_owner != owner and self.owner == owner:
                await self.manager(owner, "RequestAccess", "sas", [APP_NAME, self.desired])
                self.requested_owner = owner
        (status_json,) = await self.manager(owner, "GetAccessStatus")
        status = object_json(status_json)
        requested = ["control"] if "control" in status.get("scopes", []) else []
        scopes = requested if status.get("approved") is True else []
        if owner != self.owner:
            return
        if scopes:
            self.publish("approved", "Action control granted", scopes, requested)
        elif status.get("requested"):
            self.publish("pending", "Authorize this connection with unityctl", requested=requested)
        else:
            self.publish("available", "Request control to run device actions")

    def control_owner(self):
        if not self.owner:
            raise Blocked("Unity is offline")
        if "control" not in self.access.get("scopes", []):
            raise Blocked("Unity control approval is required. Open Devices to request it.")
        return self.owner

    async def execute(self, action):
        # A sequence waits for Unity's owned operation before issuing another step.
        # Serialize submissions for the same target even across separate routines.
        lock = self.target_locks.setdefault(action.device, asyncio.Lock())
        async with lock:
            owner = self.control_owner()
            payload = command_payload(action)
            try:
                if action.kind == "peripherals":
                    await self.manager(owner, "ControlPeripherals", "ss", [action.command, payload], timeout=35)
                    return None
                device = self.device_context().get(action.device)
                if not device or not device["connected"]:
                    raise Blocked("Target device is unavailable or disconnected")
                capability = device["capabilities"].get(action.feature, {})
                if capability.get("status") not in ("available", "user_action_required"):
                    raise Blocked(capability.get("reason") or f"Unity does not advertise {action.feature} on this device")
                path = await self.submit(owner, action, payload)
                return await self.wait_operation(owner, path, action)
            except BusError as error:
                if error.name in {BUS + ".Error.NotAuthorized", BUS + ".Error.Disconnected"} or owner != self.owner:
                    self.event.set()
                    raise Blocked(str(error)) from None
                raise

    async def submit(self, owner, action, payload):
        path = DEVICE_PREFIX + action.device
        submission = asyncio.create_task(call(self.bus, owner, path, DEVICE, "Execute", "sss",
                                               [action.feature, action.command, payload]))
        try:
            (operation,) = await asyncio.shield(submission)
        except asyncio.CancelledError:
            with suppress(RuleError):
                (operation,) = await submission
                if OPERATION_PATH.fullmatch(operation):
                    await self.cancel_operation(owner, operation)
            raise
        if not OPERATION_PATH.fullmatch(operation):
            raise RuleError("Unity returned an invalid operation path")
        return operation

    async def cancel_operation(self, owner, path):
        with suppress(RuleError):
            await call(self.bus, owner, path, OPERATION, "Cancel", timeout=3)

    async def wait_operation(self, owner, path, action):
        event = self.operations[owner, path] = asyncio.Event()
        timeout = 900 if action.feature in ("files", "photos", "browsing") else 135
        try:
            async with asyncio.timeout(timeout):
                while True:
                    event.clear()
                    try:
                        (raw,) = await call(self.bus, owner, path, OPERATION, "GetStatus")
                    except BusError as error:
                        if error.name == DBUS + ".Error.UnknownMethod":
                            raise Blocked("Update Unity Linux to support control-only command receipts") from None
                        raise
                    operation = object_json(raw)
                    status = operation.get("status")
                    if status == "completed":
                        self.event.set()
                        return operation_result(operation, action)
                    if status != "running":
                        raise RuleError(clean(operation.get("error")) or f"Unity operation ended with {status}")
                    try:
                        await asyncio.wait_for(event.wait(), timeout=2)
                    except TimeoutError:
                        pass
        except (asyncio.CancelledError, TimeoutError) as error:
            await self.cancel_operation(owner, path)
            if isinstance(error, TimeoutError):
                raise RuleError("Unity operation timed out. The device may have received the request.") from None
            raise
        finally:
            del self.operations[owner, path]


def operation_result(operation, action):
    result = operation.get("result")
    if action.feature == "shell" and operation.get("status") == "completed":
        if not isinstance(result, dict) or type(result.get("exit_code")) is not int:
            raise RuleError("Update Unity to receive the Android script's exit code and output")
        return ScriptResult(result["exit_code"], str(result.get("stdout", ""))[:8192],
                            str(result.get("stderr", ""))[:8192], result.get("truncated") is True,
                            result.get("timed_out") is True)
    if not isinstance(result, dict):
        return None
    state = result.get("state")
    if state in ("user_action_required", "permission_required", "credential_required"):
        raise Blocked(f"{action.label} needs attention on the target device ({state.replace('_', ' ')})")
    if result.get("confirmed") is False or state in ("trigger_sent", "submitted_to_modem", "submitted"):
        return f"{action.label} submitted · device outcome unconfirmed"
    return None
