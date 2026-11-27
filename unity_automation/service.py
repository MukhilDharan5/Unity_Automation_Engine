"""Headless session service and the small D-Bus interface used by the editor."""

import asyncio
from functools import wraps
from html import escape
from hmac import compare_digest
import json
import logging
import os
from pathlib import Path
import secrets
import signal as os_signal
import stat
import tempfile

from dbus_next import DBusError, ErrorType, Message, MessageType, NameFlag, RequestNameReply, Variant
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method, signal

from . import APP_ID, APP_NAME, ENGINE_INTERFACE, ENGINE_PATH, engine_name, token_path
from .context import ContextIngress
from .engine import Blocked, Engine, Store, clean
from .headphones import HeadphoneHandoff
from .shell import run_shell
from .script import RuleError
from .templates import DEMO_PHONE, DEMO_SECOND, mode_templates, routine_templates
from .unity import Unity, call


LOG = logging.getLogger(__name__)


def dbus_error(error):
    return DBusError(APP_ID + ".Error.Automation", clean(str(error), 350) or "Automation request failed")


def user_method(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except (RuleError, OSError) as error:
            raise dbus_error(error) from None
    return method()(wrapper)


def create_token(path):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuleError("The engine needs a private unity-automation directory in XDG_RUNTIME_DIR")
    token = secrets.token_hex(32)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as output:
            output.write(token)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return token


def guard(token):
    def authenticate(message):
        if (message.message_type == MessageType.METHOD_CALL and message.path == ENGINE_PATH
                and message.interface == ENGINE_INTERFACE):
            supplied = message.body[0] if message.body else None
            if not isinstance(supplied, str) or not supplied.isascii() or not compare_digest(supplied, token):
                return Message.new_error(message, ErrorType.ACCESS_DENIED, "The engine requires its local session credential")
        return None
    return authenticate


class EngineInterface(ServiceInterface):
    def __init__(self, engine, unity=None, context_api=None):
        super().__init__(ENGINE_INTERFACE)
        self.engine = engine
        self.unity = unity
        self.context_api = context_api
        self.pending_signal = False
        engine.changed = self.schedule_changed

    def schedule_changed(self):
        if not self.pending_signal:
            self.pending_signal = True
            asyncio.get_running_loop().call_soon(self.emit_changed)

    def emit_changed(self):
        self.pending_signal = False
        if self.context_api is not None:
            self.context_api.requirements_changed()
        self.Changed()

    @signal()
    def Changed(self):
        return None

    @method()
    def GetState(self, token: 's') -> 's':
        return json.dumps(self.engine.state(), ensure_ascii=True)

    @user_method
    def SaveRule(self, token: 's', record: 's') -> 's':
        if len(record) > 220_000:
            raise RuleError("Automation definition is too large")
        try:
            data = json.loads(record)
        except (ValueError, RecursionError):
            raise RuleError("Invalid automation definition") from None
        return self.engine.save(data)

    @user_method
    def SetEnabled(self, token: 's', identifier: 's', enabled: 'b'):
        self.engine.enable(identifier, enabled)

    @user_method
    def DeleteRule(self, token: 's', identifier: 's'):
        self.engine.delete(identifier)

    @user_method
    def SetMode(self, token: 's', identifier: 's', active: 'b'):
        self.engine.set_mode(identifier, active)

    @user_method
    def SetPaused(self, token: 's', paused: 'b'):
        self.engine.pause(paused)

    @user_method
    def RunRoutine(self, token: 's', identifier: 's') -> 's':
        return self.engine.run(identifier)

    @user_method
    def CancelRun(self, token: 's', run_id: 's'):
        self.engine.cancel(run_id)

    @method()
    async def RequestUnityAccess(self, token: 's', control: 'b') -> 's':
        if self.unity is None:
            return ":1.demo"
        try:
            return await self.unity.request_scopes(control)
        except RuleError as error:
            raise dbus_error(error) from None


def launch_app(identifier):
    import gi
    gi.require_version("Gio", "2.0")
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository.GioUnix import DesktopAppInfo
    except ValueError:
        from gi.repository.Gio import DesktopAppInfo
    app = DesktopAppInfo.new(identifier)
    if app is None or not app.launch([], None):
        raise RuleError(f"Could not launch {identifier}. Check the installed desktop ID.")


class Actions:
    def __init__(self, bus, unity, demo):
        self.bus, self.unity, self.demo = bus, unity, demo
        self.headphones = None

    async def __call__(self, action):
        if self.demo:
            await asyncio.sleep(0.18)
            if action.feature == "samsung_routines":
                return f"{action.label} simulated · device outcome unconfirmed"
            return None
        if action.kind in {"unity", "peripherals"}:
            return await self.unity.execute(action)
        if action.kind == "headphones":
            return await self.headphones.run(action)
        if action.kind == "shell":
            return await run_shell(action.payload)
        if action.kind == "notify":
            await call(self.bus, "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                       "org.freedesktop.Notifications", "Notify", "susssasa{sv}i",
                       [APP_NAME, 0, "preferences-system-symbolic", action.payload["title"],
                        escape(action.payload.get("body", "")), [], {"desktop-entry": Variant("s", APP_ID)}, -1])
        elif action.kind == "script":
            from .scripts.execution import execute_library_script
            await execute_library_script(action.payload["id"])
        elif action.kind in {"launch", "close"}:
            from gi.repository import GLib
            try:
                from .scripts.tasks import close_app
                await asyncio.to_thread(launch_app if action.kind == "launch" else close_app, action.payload["app"])
            except (GLib.Error, ValueError, OSError) as error:
                raise RuleError(clean(str(error))) from None
        return None


def seed_demo(engine):
    for index, (_, name, script) in enumerate(routine_templates(DEMO_PHONE)):
        if index:
            engine.save({"id": "", "kind": "routine", "name": name, "script": script, "enabled": index in (2, 3)})
    for index, (_, name, script) in enumerate(mode_templates()):
        if index != 1:
            engine.save({"id": "", "kind": "mode", "name": name, "script": script, "enabled": False})
    engine.update_context({"activity": ["Observing"], "focus": {"app": "org.gnome.Ptyxis"},
                           "sources": {key: {"status": "live"} for key in ("focus", "media", "processes")},
                           "compiling": False, "game": {"detected": False}, "media_playing": False,
                           "workload": "Terminal work", "workload_names": ["Terminal work"], "idle": False},
                          "Sample desktop context")
    capabilities = {key: {"status": "available", "reason": ""}
                    for key in ("battery", "ringer", "sound", "media", "find", "lock", "screen", "scrcpy", "samsung_routines")}
    devices = {DEMO_PHONE: {"id": DEMO_PHONE, "name": "Galaxy S24", "connected": True,
                                     "capabilities": capabilities, "state": {"battery": {"level": 68, "charging": False},
                                                                             "transport": {"kind": "lan"}}},
                         DEMO_SECOND: {"id": DEMO_SECOND, "name": "Pixel 8", "connected": False,
                                       "capabilities": {}, "state": {}}}
    engine.update_context(engine.context | {"devices": devices,
                          "applications": [{"id": "org.gnome.Settings.desktop", "name": "Settings", "focus_id": "org.gnome.Settings"},
                                           {"id": "org.gnome.TextEditor.desktop", "name": "Text Editor", "focus_id": "org.gnome.TextEditor"}],
                          "clock": {"time": "12:00", "day": "sat", "date": "2026-11-07"}}, "Sample desktop context")
    engine.update_unity({"status": "approved", "detail": "Simulated action control", "scopes": ["control"],
                        "requested": [], "client": ""})
    engine.set_mode("focus", True, "Demo")


async def serve(demo=False):
    bus = await MessageBus().connect()
    credential = None
    try:
        result = await bus.request_name(engine_name(demo), NameFlag.DO_NOT_QUEUE)
        if result != RequestNameReply.PRIMARY_OWNER:
            return
        store = Store(None) if demo else Store.default()
        unity = None if demo else Unity(bus, lambda access: engine.update_unity(access), lambda: engine.devices)
        actions = Actions(bus, unity, demo)
        engine = Engine(store, actions)
        actions.headphones = HeadphoneHandoff(bus, unity, engine)
        if demo:
            seed_demo(engine)
        path = token_path(demo)
        token = create_token(path)
        credential = path
        bus.add_message_handler(guard(token))
        context_api = None if demo else ContextIngress(bus, engine)
        if context_api is not None:
            await context_api.start()
        bus.export(ENGINE_PATH, EngineInterface(engine, unity, context_api))
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (os_signal.SIGINT, os_signal.SIGTERM):
            loop.add_signal_handler(signum, stopped.set)
        tasks = [asyncio.create_task(engine.watch()), asyncio.create_task(bus.wait_for_disconnect()),
                 asyncio.create_task(stopped.wait())]
        if not demo:
            tasks.extend((asyncio.create_task(unity.watch()), asyncio.create_task(context_api.watch())))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            await engine.close()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for signum in (os_signal.SIGINT, os_signal.SIGTERM):
                loop.remove_signal_handler(signum)
    finally:
        if credential:
            credential.unlink(missing_ok=True)
        bus.disconnect()


def run_daemon(demo):
    logging.basicConfig(format="%(levelname)s %(message)s", level=logging.INFO)
    try:
        asyncio.run(serve(demo))
    except (RuleError, OSError, DBusError, ValueError) as error:
        LOG.error("%s", error)
        return 1
    return 0
