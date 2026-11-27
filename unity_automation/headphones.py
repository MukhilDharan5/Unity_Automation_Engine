"""Offer an opt-in handoff using only observations from Context Engine."""

import asyncio
from contextlib import suppress
from html import escape
from uuid import uuid4

from dbus_next import MessageType, Variant

from . import APP_ID, APP_NAME
from .engine import Blocked, clean
from .script import Action, RuleError
from .unity import DBUS, DBUS_PATH, call


NOTIFICATIONS = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
PROMPT_SECONDS = 90


class HeadphoneHandoff:
    def __init__(self, bus, unity, engine):
        self.bus, self.unity, self.engine = bus, unity, engine

    def device(self, action, facts):
        return facts["devices"].get(action.device, {})

    def headset(self, action, facts):
        state = self.device(action, facts).get("state", {})
        return state.get("peripherals", {}).get("headsets", {}).get(action.payload["phone_headset"], {})

    def eligible(self, action, facts):
        device = self.device(action, facts)
        state = device.get("state", {})
        return (not self.engine.store.data["paused"] and facts["context"].get("idle") is False
                and device.get("connected") is True and state.get("media", {}).get("any_playing") is False
                and self.headset(action, facts).get("connected") is True
                and state.get("audio", {}).get("state") not in ("starting", "streaming"))

    async def notify(self, owner, title, body, actions=(), timeout=-1):
        return await call(self.bus, owner, PATH, NOTIFICATIONS, "Notify", "susssasa{sv}i",
                          [APP_NAME, 0, "audio-headphones-symbolic", title, escape(body), list(actions),
                           {"desktop-entry": Variant("s", APP_ID)}, timeout])

    async def choose(self, owner, action, name):
        loop = asyncio.get_running_loop()
        answer = loop.create_future()
        keys = {f"{uuid4().hex}-{choice}": choice for choice in ("Grab", "Route", "Ignore")}
        buttons = [item for key, title in keys.items() for item in (key, title)]
        notification = None
        early = []
        invalidated = None
        match = f"type='signal',sender='{owner}',interface='{NOTIFICATIONS}',path='{PATH}'"

        def reply(message):
            if (message.message_type != MessageType.SIGNAL or message.sender != owner
                    or message.interface != NOTIFICATIONS or message.path != PATH or answer.done()):
                return
            if message.member == "ActionInvoked" and message.signature == "us" and message.body[1] in keys:
                if notification is None:
                    early.append(message)
                elif message.body[0] == notification:
                    answer.set_result(keys[message.body[1]])
            elif message.member == "NotificationClosed" and message.signature == "uu" and message.body[0] == notification:
                answer.set_result(None)

        self.bus.add_message_handler(reply)
        matched = False
        try:
            await call(self.bus, DBUS, DBUS_PATH, DBUS, "AddMatch", "s", [match])
            matched = True
            if not self.eligible(action, self.engine.facts()):
                return None
            invalidated = asyncio.create_task(self.engine.wait_until(lambda facts: not self.eligible(action, facts)))
            (notification,) = await self.notify(owner, "Do you want to grab your headphones?",
                f"{name} is connected to your phone. Grab moves it to this laptop. Route sends laptop audio to your phone over LAN.",
                buttons, PROMPT_SECONDS * 1000)
            for message in early:
                reply(message)
            done, _ = await asyncio.wait((answer, invalidated), timeout=PROMPT_SECONDS,
                                         return_when=asyncio.FIRST_COMPLETED)
            if invalidated not in done and answer in done:
                return answer.result()
            return None
        finally:
            self.bus.remove_message_handler(reply)
            if invalidated is not None:
                invalidated.cancel()
                await asyncio.gather(invalidated, return_exceptions=True)
            if notification is not None:
                with suppress(RuleError):
                    await call(self.bus, owner, PATH, NOTIFICATIONS, "CloseNotification", "u", [notification], timeout=2)
            if matched:
                with suppress(RuleError):
                    await call(self.bus, DBUS, DBUS_PATH, DBUS, "RemoveMatch", "s", [match], timeout=2)

    async def run(self, action):
        if not self.eligible(action, self.engine.facts()):
            return
        name = clean(self.headset(action, self.engine.facts()).get("name"), 100) or "Your headphones"
        (owner,) = await call(self.bus, DBUS, DBUS_PATH, DBUS, "GetNameOwner", "s", [NOTIFICATIONS])
        choice = await self.choose(owner, action, name)
        if choice in (None, "Ignore") or not self.eligible(action, self.engine.facts()):
            return
        try:
            if choice == "Grab":
                await self.grab(action)
            elif choice == "Route":
                return await self.route(action)
        except RuleError as error:
            with suppress(RuleError):
                await self.notify(owner, "Headphone handoff needs attention", clean(str(error)))
            raise

    async def grab(self, action):
        facts = self.engine.facts()
        state = self.device(action, facts)["state"]["peripherals"]
        if state.get("control") is not True or self.headset(action, facts).get("link_control") is not True:
            raise Blocked("Enable phone Bluetooth control in Unity before grabbing the headphones.")
        await self.unity.execute(Action("unity", {"id": action.payload["phone_headset"]},
                                        action.device, "peripherals", "bluetooth_disconnect"))
        try:
            await self.engine.wait_until(lambda facts: self.headset(action, facts).get("connected") is False, 18)
        except TimeoutError:
            raise Blocked("The phone did not confirm that the headphones disconnected.") from None
        await self.unity.execute(Action("peripherals", {"id": action.payload["laptop_headset"]},
                                        command="bluetooth_connect"))

    async def route(self, action):
        transport = self.device(action, self.engine.facts())["state"].get("transport", {})
        if transport.get("kind") not in ("lan", "both") and transport.get("bulk") != "lan":
            raise Blocked("Connect the phone and laptop through Unity over LAN to route audio.")
        return await self.unity.execute(Action("unity", {"source": "desktop", "transport": "lan"},
                                               action.device, "audio", "start"))
