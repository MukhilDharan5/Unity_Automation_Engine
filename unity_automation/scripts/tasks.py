"""Validated desktop tasks shared by script hooks and the routine engine."""

import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess

APP_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.desktop"


def validate_tasks(tasks):
    if not isinstance(tasks, list) or len(tasks) > 32:
        raise ValueError("Use up to 32 tasks before or after a script.")
    for task in tasks:
        if not isinstance(task, dict):
            raise ValueError("Choose a task type.")
        kind = task.get("kind")
        if kind in ("launch", "close"):
            if set(task) != {"kind", "app"} or not isinstance(task["app"], str) or not re.fullmatch(APP_PATTERN, task["app"]):
                raise ValueError("Choose an installed application desktop ID.")
        elif kind == "wait":
            seconds = task.get("seconds")
            if (set(task) != {"kind", "seconds"} or type(seconds) not in (int, float)
                    or not math.isfinite(seconds) or not 0 < seconds <= 86400):
                raise ValueError("Choose a wait between 0.001 seconds and 24 hours.")
        elif kind == "command":
            argv = task.get("argv")
            if (set(task) != {"kind", "argv"} or not isinstance(argv, list) or not 1 <= len(argv) <= 128
                    or any(not isinstance(arg, str) or "\0" in arg or len(arg) > 8192 for arg in argv)
                    or not argv[0]):
                raise ValueError("Enter a program and its arguments.")
        else:
            raise ValueError("Choose Open app, Close app, Wait, or Run command.")


def desktop_info(identifier):
    import gi
    gi.require_version("Gio", "2.0")
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository.GioUnix import DesktopAppInfo
    except ValueError:
        from gi.repository.Gio import DesktopAppInfo
    if not re.fullmatch(APP_PATTERN, identifier):
        raise ValueError("Choose an installed application desktop ID.")
    app = DesktopAppInfo.new(identifier)
    if app is None:
        raise ValueError(f"Application {identifier} is not installed.")
    return app


def launch_app(identifier):
    if not desktop_info(identifier).launch([], None):
        raise ValueError(f"Could not open {identifier}.")


def app_scope_matches(cgroups, identifier):
    app_id = identifier.removesuffix(".desktop")
    escaped = app_id.replace("-", r"\x2d")
    instance = r"(?:[0-9]+|[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
    for name in (app_id, escaped):
        scope = rf"app-(?:gnome-)?{re.escape(name)}-{instance}\.scope"
        service = rf"app-{re.escape(name)}@[^/]+\.service"
        for part in cgroups.split("/"):
            part = part.strip()
            if re.fullmatch(scope, part) or re.fullmatch(service, part):
                return True
    return False


def close_app(identifier):
    """Request app quit, then use exact native executable matching as a fallback."""
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
    app = desktop_info(identifier)
    bus_name = identifier.removesuffix(".desktop")
    # GTK applications advertise their supported actions; never guess a PID from a title.
    if Gio.dbus_is_name(bus_name):
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        object_path = "/" + bus_name.replace(".", "/").replace("-", "_")
        try:
            actions = connection.call_sync(bus_name, object_path, "org.gtk.Actions", "List", None,
                                           GLib.VariantType.new("(as)"), Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
            if "quit" in actions.unpack()[0]:
                connection.call_sync(bus_name, object_path, "org.gtk.Actions", "Activate",
                                     GLib.Variant("(sava{sv})", ("quit", [], {})), None,
                                     Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
                return
        except GLib.Error:
            pass
    flatpak = app.get_string("X-Flatpak")
    if flatpak:
        result = subprocess.run(["flatpak", "kill", flatpak], capture_output=True, text=True, timeout=5)
        if result.returncode and "not running" not in result.stderr.lower():
            raise ValueError(result.stderr.strip() or f"Could not close {identifier}.")
        return
    command = shlex.split(app.get_commandline() or "")
    executable = shutil.which(command[0]) if command else None
    # Interpreters, wrappers and launchers are shared by unrelated applications.
    shared = {"env", "sh", "bash", "dash", "zsh", "fish", "node", "nodejs", "ruby", "perl", "flatpak", "gjs", "xdg-open"}
    shared.update({"java", "javaw", "dotnet", "mono", "electron", "wine", "wine64", "busybox", "php", "lua", "luajit", "Rscript"})
    native = bool(executable) and Path(executable).name not in shared and not re.fullmatch(r"(?:python|pypy|ruby|perl|electron|php|lua)[0-9.-]*", Path(executable).name)
    required = [argument for argument in command[1:] if not re.search(r"%[fFuUdDnNickvm]", argument)]
    if native:
        with open(executable, "rb") as stream:
            native = not stream.read(2).startswith(b"#!")
    closed = False
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            if proc.stat().st_uid != os.getuid() or int(proc.name) == os.getpid():
                continue
            # pidfds pin identity so PID reuse cannot signal an unrelated process.
            fd = os.pidfd_open(int(proc.name))
            try:
                scope = app_scope_matches((proc / "cgroup").read_text(), identifier)
                arguments = [os.fsdecode(value) for value in (proc / "cmdline").read_bytes().split(b"\0")]
                if scope or (native and (proc / "exe").resolve() == Path(executable).resolve()
                             and all(argument in arguments[1:] for argument in required)):
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
                    closed = True
            finally:
                os.close(fd)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    if not closed and not native:
        raise ValueError(f"{identifier} does not offer a supported close action. Use its own quit command.")
