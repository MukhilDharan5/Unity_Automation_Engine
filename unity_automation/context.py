"""Provider-authenticated context ingestion from Unity Context Engine."""

import asyncio
import json

from dbus_next import DBusError, ErrorType, Message, MessageType
from dbus_next.service import ServiceInterface, method, signal

from . import ENGINE_PATH, APP_ID
from .script import RuleError
from .unity import DBUS, DBUS_PATH, BusError, call, object_json


CONTEXT_BUS = "io.github.MukhilDharan5.UnityContextEngine.Context1"
CONTEXT_PATH = "/io/github/MukhilDharan5/UnityContextEngine/Context1"
SINK_INTERFACE = APP_ID + ".ContextSink1"
SINK_PATH = ENGINE_PATH + "/Context"
LEASE_SECONDS = 45
MAX_PACKET = 512 * 1024
CONTEXT_FIELDS = {
    "activity", "focus", "last_window", "open_windows", "media", "media_playing",
    "fullscreen_media", "fullscreen_media_players", "game", "game_apps", "compiling", "compilers",
    "active_processes", "system_load", "idle", "session", "sources", "workloads", "workload",
    "workload_names", "devices", "choices", "applications", "clock", "observer", "read_only",
}


def snapshot(raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_PACKET:
        raise RuleError("Context update exceeds 512 KiB")
    response = object_json(raw)
    if type(response.get("api_version")) is not int or response["api_version"] != 1:
        raise RuleError("Context Sink API v1 is required")
    data, revision = response.get("data"), response.get("revision")
    if not isinstance(data, dict) or type(revision) is not int or not 1 <= revision < 2**64:
        raise RuleError("Invalid context update")
    if set(data) - CONTEXT_FIELDS:
        raise RuleError("Context update contains unsupported fields")
    for field in ("devices", "choices", "clock", "observer", "sources"):
        if field in data and not isinstance(data[field], dict):
            raise RuleError(f"Context field {field} must be an object")
    if data.get("focus") is not None and not isinstance(data["focus"], dict):
        raise RuleError("Context focus must be an object or null")
    if any(not isinstance(source, dict) for source in data.get("sources", {}).values()):
        raise RuleError("Context sources must contain source objects")
    for identifier, device in data.get("devices", {}).items():
        if (not isinstance(device, dict) or device.get("id") != identifier
                or not isinstance(device.get("name"), str) or type(device.get("connected")) is not bool
                or not isinstance(device.get("capabilities"), dict) or not isinstance(device.get("state"), dict)):
            raise RuleError("Context devices require id, name, connected, capabilities, and state")
        if any(not isinstance(cap, dict) for cap in device["capabilities"].values()):
            raise RuleError("Device capabilities must contain objects")
        if any(not isinstance(device["state"].get(name, {}), dict) for name in ("battery", "transport")):
            raise RuleError("Device battery and transport readings must be objects")
    if "applications" in data and not isinstance(data["applications"], list):
        raise RuleError("Context applications must be a list")
    if any(not isinstance(app, dict) or any(not isinstance(app.get(key), str) for key in ("id", "name", "focus_id"))
           for app in data.get("applications", [])):
        raise RuleError("Context applications require id, name, and focus_id strings")
    for choices in data.get("choices", {}).values():
        if not isinstance(choices, dict) or any(not isinstance(items, list) or any(
                not isinstance(item, list) or len(item) != 2 or any(not isinstance(value, str) for value in item)
                for item in items) for items in choices.values()):
            raise RuleError("Context choices must contain lists of value and label pairs")
    try:
        json.dumps(data, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise RuleError("Context values must be finite JSON values") from None
    return revision, data


class ContextIngress(ServiceInterface):
    """Accept complete leased updates only from the owner of Context1."""

    def __init__(self, bus, engine):
        super().__init__(SINK_INTERFACE)
        self.bus, self.engine = bus, engine
        self.owner = None
        self.revision = 0
        self.last_data = None
        self.last_received = 0
        self.live = False
        self.lease_changed = asyncio.Event()
        self.fields = tuple(engine.context_fields())
        self.requirements_revision = 1

    def authenticate(self, message):
        if (message.message_type == MessageType.METHOD_CALL and message.path == SINK_PATH
                and message.interface == SINK_INTERFACE):
            if not self.owner or message.sender != self.owner:
                return Message.new_error(message, ErrorType.ACCESS_DENIED, "Only the current Unity Context Engine provider may publish context")
            if message.member == "PublishSnapshot" and message.signature == "s":
                try:
                    revision = self.receive(message.body[0])
                except (RuleError, UnicodeError) as error:
                    return Message.new_error(message, ErrorType.INVALID_ARGS, str(error))
                return Message.new_method_return(message, "t", [revision])
        return None

    def set_owner(self, owner):
        if owner != self.owner:
            self.owner, self.revision, self.last_data = owner, 0, None
            self.live = False
            self.lease_changed.set()
            self.engine.update_context({}, "Waiting for Context Engine to publish" if owner else "Open Unity Context Engine or run unity-context --serve")

    def handle_message(self, message):
        if (message.message_type == MessageType.SIGNAL and message.sender == DBUS and message.interface == DBUS
                and message.member == "NameOwnerChanged" and message.body[0] == CONTEXT_BUS):
            self.set_owner(message.body[2])

    async def start(self):
        self.bus.add_message_handler(self.authenticate)
        self.bus.add_message_handler(self.handle_message)
        await call(self.bus, DBUS, DBUS_PATH, DBUS, "AddMatch", "s", [
            f"type='signal',sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged',arg0='{CONTEXT_BUS}'",
        ])
        try:
            (owner,) = await call(self.bus, DBUS, DBUS_PATH, DBUS, "GetNameOwner", "s", [CONTEXT_BUS])
        except BusError as error:
            if error.name != DBUS + ".Error.NameHasNoOwner":
                raise
            owner = ""
        if self.owner is None:
            self.set_owner(owner)
        self.bus.export(SINK_PATH, self)

    @method()
    def GetRequirements(self) -> 's':
        return json.dumps({"api_version": 1, "revision": self.requirements_revision,
                           "fields": list(self.fields), "lease_seconds": LEASE_SECONDS})

    @method()
    def PublishSnapshot(self, packet: 's') -> 't':
        try:
            return self.receive(packet)
        except (RuleError, UnicodeError) as error:
            raise DBusError(ErrorType.INVALID_ARGS, str(error)) from None

    def receive(self, packet):
        revision, data = snapshot(packet)
        if set(data) - set(self.fields):
            raise RuleError("Publish only fields from GetRequirements")
        if revision < self.revision or revision == self.revision and data != self.last_data:
            raise RuleError("Use an increasing revision for changed context")
        self.revision, self.last_data = revision, data
        self.last_received = asyncio.get_running_loop().time()
        self.live = True
        self.lease_changed.set()
        self.engine.update_context(data, "Receiving updates from Context Engine")
        return revision

    @signal()
    def RequirementsChanged(self, revision) -> 't':
        return revision

    def requirements_changed(self):
        fields = tuple(self.engine.context_fields())
        if fields != self.fields:
            self.fields = fields
            self.requirements_revision += 1
            self.engine.update_context({key: value for key, value in self.engine.context.items() if key in fields},
                                       self.engine.context_status)
            self.RequirementsChanged(self.requirements_revision)

    async def watch(self):
        try:
            while True:
                self.lease_changed.clear()
                if not self.live:
                    await self.lease_changed.wait()
                    continue
                remaining = self.last_received + LEASE_SECONDS - asyncio.get_running_loop().time()
                try:
                    await asyncio.wait_for(self.lease_changed.wait(), max(.001, remaining))
                except TimeoutError:
                    self.expire()
        finally:
            self.bus.remove_message_handler(self.authenticate)
            self.bus.remove_message_handler(self.handle_message)

    def expire(self):
        if self.live and asyncio.get_running_loop().time() - self.last_received > LEASE_SECONDS:
            self.live = False
            self.engine.update_context({}, "Waiting for fresh Context Engine updates")

