"""Non-blocking GTK client of the session automation engine."""

import json
import signal
import sys

from gi.repository import Gio, GLib

from . import ENGINE_INTERFACE, ENGINE_PATH, engine_name, token_path


class Client:
    def __init__(self, demo, changed):
        self.demo, self.changed = demo, changed
        self.name = engine_name(demo)
        self.owner = ""
        self.watch = self.subscription = 0
        self.bus = self.child = None
        self.started = self.reading = self.dirty = self.closed = False
        self.startup_reads = 0

    def start(self):
        if self.bus or self.closed:
            return
        Gio.bus_get(Gio.BusType.SESSION, None, self.connected)

    def connected(self, source, result):
        if self.closed:
            return
        try:
            self.bus = Gio.bus_get_finish(result)
        except GLib.Error as error:
            self.changed(None, f"Session bus unavailable · {error.message}")
            return
        self.subscription = self.bus.signal_subscribe(
            self.name, ENGINE_INTERFACE, "Changed", ENGINE_PATH, None, Gio.DBusSignalFlags.NONE,
            lambda *_: self.refresh(),
        )
        self.watch = Gio.bus_watch_name_on_connection(
            self.bus, self.name, Gio.BusNameWatcherFlags.NONE, self.appeared, self.vanished,
        )

    def appeared(self, connection, name, owner):
        self.owner = owner
        self.started = True
        self.startup_reads = 5
        self.refresh()

    def vanished(self, connection, name):
        self.owner = ""
        if not self.started:
            self.spawn()
        else:
            self.changed(None, "Background engine stopped")

    def spawn(self):
        if self.child or self.owner or self.closed:
            return
        if not self.bus:
            self.start()
            return
        self.started = True
        self.changed(None, "Starting the background engine…")
        argv = [sys.executable, "-m", "unity_automation", "daemon"]
        if self.demo:
            argv.append("--demo")
        try:
            self.child = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_SILENCE)
            self.child.wait_async(None, self.child_finished)
        except GLib.Error as error:
            self.changed(None, error.message)

    def child_finished(self, child, result):
        self.child = None
        if not self.closed and not self.owner:
            try:
                child.wait_finish(result)
                detail = "Background engine stopped. Run unity-automation daemon to see its output."
            except GLib.Error as error:
                detail = error.message
            self.changed(None, detail)

    def call(self, method, signature="()", args=(), done=None, failed=None):
        if not self.owner:
            if failed:
                failed("Start the background engine first")
            return
        owner = self.owner
        try:
            token = token_path(self.demo).read_text(encoding="ascii")
        except (OSError, UnicodeError):
            if failed:
                failed("The background engine credential is unavailable")
            return

        def complete(connection, result):
            if self.closed:
                return
            try:
                value = connection.call_finish(result).unpack()
                if owner != self.owner:
                    if failed:
                        failed("The background engine restarted")
                    return
            except GLib.Error as error:
                Gio.DBusError.strip_remote_error(error)
                if failed:
                    failed(error.message)
                return
            if done:
                done(value[0] if value else None)

        parameters = GLib.Variant("(s" + signature[1:], (token, *args))
        self.bus.call(owner, ENGINE_PATH, ENGINE_INTERFACE, method, parameters,
                      None, Gio.DBusCallFlags.NO_AUTO_START, 10_000, None, complete)

    def refresh(self):
        if not self.owner or self.closed:
            return
        if self.reading:
            self.dirty = True
            return
        self.reading = True

        def finish(raw=None, error=""):
            self.reading = False
            if raw is not None:
                self.startup_reads = 0
                self.changed(json.loads(raw), "")
            elif not self.dirty:
                if self.startup_reads and self.owner:
                    self.startup_reads -= 1
                    GLib.timeout_add(175, lambda: (self.refresh(), False)[1])
                else:
                    self.changed(None, error)
            if self.dirty:
                self.dirty = False
                self.refresh()

        self.call("GetState", done=finish, failed=lambda error: finish(error=error))

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.watch:
            Gio.bus_unwatch_name(self.watch)
        if self.subscription:
            self.bus.signal_unsubscribe(self.subscription)
        if self.demo and self.child:
            self.child.send_signal(signal.SIGTERM)
