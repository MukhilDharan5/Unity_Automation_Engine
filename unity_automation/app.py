"""Adaptive Libadwaita workspace for Unity Automation Engine."""

from datetime import datetime
from pathlib import Path

from . import APP_ID, APP_NAME, DISPLAY_NAME
from .client import Client
from .widgets import Adw, Gtk, box, button, icon, label, margin, row, scrolled
from gi.repository import Gdk, Gio, GLib

from .editor import Editor
from .templates import mode_templates, routine_templates


PAGES = {
    "routines": ("Routines", "system-run-symbolic"),
    "scripts": ("Scripts", "text-x-script-symbolic"),
    "modes": ("Modes", "weather-clear-night-symbolic"),
    "devices": ("Devices", "phone-symbolic"),
    "activity": ("Activity", "document-open-recent-symbolic"),
    "guide": ("Builder Guide", "help-browser-symbolic"),
}
RESULT_ICONS = {
    "completed": ("Completed", "emblem-ok-symbolic"),
    "unconfirmed": ("Unconfirmed", "dialog-information-symbolic"),
    "blocked": ("Needs attention", "dialog-warning-symbolic"),
    "failed": ("Failed", "dialog-error-symbolic"),
    "cancelled": ("Stopped", "media-playback-stop-symbolic"),
}


def trigger_text(rule, devices):
    from .forms import condition_title
    from .workflow import from_source
    triggers = from_source(rule["script"], rule["kind"])["triggers"]
    items = triggers["items"]
    if not items:
        return "On demand"
    return condition_title(items[0] if len(items) == 1 else triggers, devices)


def group(title, description=""):
    return Adw.PreferencesGroup(title=title, description=description)


class Window(Adw.ApplicationWindow):
    def __init__(self, application, demo):
        super().__init__(application=application, title=DISPLAY_NAME, icon_name=APP_ID,
                         default_width=1090, default_height=730)
        self.demo = demo
        self.state = {}
        self.available = False
        self.problem = "Connecting to the background engine…"
        self.page = "routines"
        self.last_render = None
        self.expanded_devices = set()
        self.client = Client(demo, self.update)
        self.split = Adw.NavigationSplitView(min_sidebar_width=214, max_sidebar_width=246, sidebar_width_fraction=0.23)
        self.toasts = Adw.ToastOverlay(child=self.split)
        self.set_content(self.toasts)
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 680sp"))
        breakpoint.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(breakpoint)
        self.build_sidebar()
        self.build_content()
        self.split.set_show_content(True)
        self.render()
        self.client.start()

    def build_sidebar(self):
        shell = Adw.ToolbarView()
        shell.add_top_bar(Adw.HeaderBar())
        sidebar = box(True, 6)
        navigation = self.navigation = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        navigation.add_css_class("navigation-sidebar")
        self.nav = {}
        for key, (title, image) in PAGES.items():
            item = Gtk.ListBoxRow()
            item.name = key
            inner = box(spacing=10)
            inner.append(icon(image))
            inner.append(label(title))
            item.set_child(inner)
            self.nav[key] = item
            navigation.append(item)
        navigation.select_row(self.nav[self.page])
        navigation.connect("row-activated", lambda _, item: self.navigate(item.name))
        sidebar.append(navigation)
        spacer = box()
        spacer.set_vexpand(True)
        sidebar.append(spacer)
        engine = margin(box(spacing=9), 12)
        self.engine_label = label("Connecting", "dim-label", wrap=True)
        self.engine_label.set_hexpand(True)
        engine.append(self.engine_label)
        self.pause_button = button("Pause automatic triggers", self.toggle_pause,
                                   icon_name="media-playback-pause-symbolic", css="flat")
        engine.append(self.pause_button)
        sidebar.append(engine)
        shell.set_content(sidebar)
        self.split.set_sidebar(Adw.NavigationPage.new(shell, DISPLAY_NAME))

    def build_content(self):
        shell = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.new_button = Gtk.MenuButton(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER)
        self.new_button.add_css_class("flat")
        header.pack_start(self.new_button)
        shell.add_top_bar(header)
        if self.demo:
            shell.add_top_bar(Adw.Banner(title="Demo Mode", revealed=True))
        self.content = margin(box(True, 21), 22)
        self.content.set_valign(Gtk.Align.START)
        self.scroller = scrolled(Adw.Clamp(maximum_size=870, child=self.content))
        self.scroller.set_vexpand(True)
        shell.set_content(self.scroller)
        self.content_page = Adw.NavigationPage.new(shell, PAGES[self.page][0])
        self.split.set_content(self.content_page)

    def navigate(self, name):
        if name != self.page:
            self.page = name
            self.navigation.select_row(self.nav[name])
            self.content_page.set_title(PAGES[name][0])
            self.scroller.get_vadjustment().set_value(0)
            self.render()
        self.split.set_show_content(True)

    def update(self, state, problem):
        self.state = state or {}
        self.available = state is not None
        self.problem = problem
        self.render()

    def toast(self, text):
        toast = Adw.Toast(use_markup=False)
        toast.set_title(text)
        self.toasts.add_toast(toast)

    def copy(self, text, feedback):
        self.get_clipboard().set(text)
        self.toast(feedback)

    def command(self, method, signature="()", args=(), done=None, failed=None):
        def success(value):
            if done:
                done(value)
            self.client.refresh()

        def failure(error):
            (failed or self.toast)(error)
            self.last_render = None
            self.render()
            self.client.refresh()

        self.client.call(method, signature, args, success, failure)

    def toggle_pause(self, *_):
        paused = self.state.get("paused", False)
        self.command("SetPaused", "(b)", (not paused,),
                     lambda _: self.toast("Automatic triggers resumed" if paused else "Automatic triggers paused"))

    def render(self):
        paused = self.state.get("paused", False)
        self.engine_label.set_text("Triggers paused" if paused else "Engine running" if self.available else "Engine unavailable")
        self.pause_button.set_sensitive(self.available)
        pause_label = "Resume automatic triggers" if paused else "Pause automatic triggers"
        self.pause_button.set_tooltip_text(pause_label)
        self.pause_button.update_property([Gtk.AccessibleProperty.LABEL], [pause_label])
        self.pause_button.set_icon_name("media-playback-start-symbolic" if paused else "media-playback-pause-symbolic")
        keys = {
            "routines": ("rules", "runs", "devices"),
            "modes": ("rules", "modes", "devices"),
            "devices": ("devices", "context", "unity"),
            "activity": ("runs", "history"),
            "guide": (),
            "scripts": (),
        }
        signature = (self.page, self.available, self.problem, *(self.state.get(key) for key in keys[self.page]))
        if signature == self.last_render:
            return
        adjustment = self.scroller.get_vadjustment()
        scroll_position = adjustment.get_value()
        self.last_render = signature
        while child := self.content.get_first_child():
            self.content.remove(child)
        self.new_button.set_visible(self.available and self.page in ("routines", "modes"))
        if not self.available and self.page not in ("guide", "scripts"):
            status = group("Background Engine")
            item = row("Engine Status", self.problem)
            item.add_suffix(button("Start Engine", lambda *_: self.client.spawn()))
            status.add(item)
            self.content.append(status)
            return
        getattr(self, f"show_{self.page}")()
        if scroll_position:
            GLib.idle_add(lambda: (adjustment.set_value(scroll_position), False)[1])

    def templates(self, kind):
        if kind == "mode":
            return mode_templates()
        devices = sorted(self.state.get("devices", []), key=lambda device: not device["connected"])
        return routine_templates(devices[0]["id"] if devices else "")

    def new_menu(self, kind):
        tooltip = f"New {kind.capitalize()}"
        self.new_button.set_tooltip_text(tooltip)
        self.new_button.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
        popover = Gtk.Popover()
        items = margin(box(True, 3), 6)
        for title, name, source in self.templates(kind):
            def create(*_, name=name, source=source):
                popover.popdown()
                self.edit_new(kind, name, source)
            entry = button(title, create, css="flat")
            entry.get_child().set_xalign(0)
            items.append(entry)
        popover.set_child(items)
        self.new_button.set_popover(popover)

    def edit_new(self, kind, name, script):
        Editor(self, {"id": "", "kind": kind, "name": name, "script": script, "enabled": False}).present(self)

    def edit_rule(self, widget, record):
        Editor(self, record).present(self)

    def templates_group(self, kind):
        starter = group("Templates")
        for title, name, source in self.templates(kind):
            item = row(title, name, icon_name="document-new-symbolic")
            item.set_activatable(True)
            item.add_suffix(icon("go-next-symbolic", "dim-label"))
            item.connect("activated", lambda _, n=name, s=source: self.edit_new(kind, n, s))
            starter.add(item)
        self.content.append(starter)

    def show_routines(self):
        records = [rule for rule in self.state["rules"] if rule["kind"] == "routine"]
        self.new_menu("routine")
        if not records:
            self.templates_group("routine")
            return
        listing = group("Saved Routines")
        running = {run["rule"] for run in self.state["runs"]}
        for rule in records:
            identifier = rule["id"]
            glyph = {"manual": "system-run-symbolic", "schedule": "alarm-symbolic",
                     "condition": "preferences-system-symbolic"}[rule["trigger"]]
            item = row(rule["name"], trigger_text(rule, self.state["devices"]), icon_name=glyph)
            item.set_activatable(True)
            item.connect("activated", self.edit_rule, rule)
            if rule["trigger"] != "manual":
                control = Gtk.Switch(active=rule["enabled"], valign=Gtk.Align.CENTER)
                control.update_property([Gtk.AccessibleProperty.LABEL], [f"Run {rule['name']} automatically"])
                control.set_tooltip_text("Run automatically")
                control.connect("state-set", lambda _, active, key=identifier: self.switch("SetEnabled", key, active))
                item.add_suffix(control)
            play = button(f"Run {rule['name']}", lambda _, key=identifier: self.run_routine(key),
                          icon_name="media-playback-start-symbolic", css="flat")
            play.set_sensitive(identifier not in running)
            item.add_suffix(play)
            item.add_suffix(icon("go-next-symbolic", "dim-label"))
            listing.add(item)
        self.content.append(listing)

    def switch(self, method, key, active):
        self.command(method, "(sb)", (key, active))
        return True

    def run_routine(self, key):
        self.command("RunRoutine", "(s)", (key,), lambda _: self.toast("Routine started · See Activity"))

    def show_scripts(self):
        scripts = group("Script Library", "Create, discover, edit, organize, and schedule local scripts.")
        item = row("Open Script Library", "Favorites, Quick Scripts, application groups, schedules, and live output.", icon_name="text-x-script-symbolic")
        item.add_suffix(button("Open Library", lambda *_: self.open_scripts(), css="suggested-action"))
        scripts.add(item)
        scripts.add(row("After login", "Choose When I log in in Script Details, then enter a delay in seconds or minutes."))
        scripts.add(row("Before and after", "Add ordered app, wait, or command tasks in Script Details and save settings."))
        scripts.add(row("Use in routines", "Add Run a library script from the Actions palette. Its before/after tasks run automatically."))
        self.content.append(scripts)
        if not self.demo:
            from .scripts.migration import legacy_directory
            source = legacy_directory()
            if (source / "library.db").is_file():
                migration = group("Import from SimpleScheduler", "Moves a copy of your library and takes over its enabled schedules. Original script files and history remain available.")
                item = row("SimpleScheduler Library", str(source))
                self.import_button = button("Import Library", lambda *_: self.import_legacy_scripts(), css="suggested-action")
                item.add_suffix(self.import_button)
                migration.add(item)
                self.content.append(migration)

    def open_scripts(self):
        if getattr(self, "importing_scripts", False):
            self.toast("Library import is still in progress.")
            return
        try:
            from .scripts.host import ScriptWindow
        except (ImportError, ValueError) as error:
            self.toast(f"Script editing requires GtkSourceView 5 and Python GI: {error}")
            return
        for window in self.get_application().get_windows():
            if isinstance(window, ScriptWindow):
                window.present()
                return
        ScriptWindow(self.get_application(), self.demo).present()

    def import_legacy_scripts(self):
        import threading
        from .scripts.core import Store as ScriptStore
        from .scripts.migration import legacy_directory, migrate_library
        if any(getattr(window, "script_workspace", False) for window in self.get_application().get_windows()):
            self.toast("Close the Script Library before importing.")
            return
        if getattr(self, "importing_scripts", False):
            return
        self.importing_scripts = True
        application = self.get_application()
        application.hold()
        self.import_button.set_sensitive(False)
        def work():
            try:
                count = migrate_library(legacy_directory(), ScriptStore())
                message = f"Imported {count} scripts and their schedules."
            except Exception as error:
                message = str(error)
            def finish():
                self.importing_scripts = False
                self.import_button.set_sensitive(True)
                self.toast(message)
                application.release()
                return False
            GLib.idle_add(finish)
        threading.Thread(target=work, daemon=True).start()

    def show_modes(self):
        records = [rule for rule in self.state["rules"] if rule["kind"] == "mode"]
        active = self.state["modes"]
        self.new_menu("mode")
        if not records:
            self.templates_group("mode")
            return
        listing = group("Saved Modes")
        for rule in records:
            identifier = rule["id"]
            status = "Active" if active.get(identifier) else "Inactive"
            if rule["enabled"]:
                status += " · " + trigger_text(rule, self.state["devices"])
            item = row(rule["name"], status, icon_name="weather-clear-night-symbolic")
            item.set_activatable(True)
            item.connect("activated", self.edit_rule, rule)
            control = Gtk.Switch(active=active.get(identifier, False), valign=Gtk.Align.CENTER)
            control.update_property([Gtk.AccessibleProperty.LABEL], [f"Activate {rule['name']} mode"])
            control.connect("state-set", lambda _, value, key=identifier: self.switch("SetMode", key, value))
            item.add_suffix(control)
            item.add_suffix(icon("go-next-symbolic", "dim-label"))
            listing.add(item)
        self.content.append(listing)

    def request_access(self, control):
        def requested(client):
            command = "unityctl authorize " + client
            dialog = Adw.AlertDialog(heading="Authorize Actions in Unity", body="Run this command to approve device actions from Automation Engine.\n\n" + command)
            dialog.add_response("close", "Close")
            dialog.add_response("copy", "Copy command")
            dialog.set_response_appearance("copy", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_close_response("close")
            dialog.connect("response::copy", lambda *_: self.copy(command, "Authorization command copied"))
            dialog.present(self)
        self.command("RequestUnityAccess", "(b)", (control,), requested)

    def show_devices(self):
        unity = self.state["unity"]
        connection = group("Unity Action Access")
        item = row("Unity Linux", unity.get("detail", unity.get("status", "Connecting")), icon_name="network-workgroup-symbolic")
        connection.add(item)
        if not self.demo and unity.get("status") in {"available", "pending", "approved"}:
            if "control" not in unity.get("scopes", []):
                item.add_suffix(button("Request control", lambda *_: self.request_access(True), css="suggested-action"))
        if unity.get("status") == "pending" and unity.get("client"):
            command = f"unityctl authorize {unity['client']}"
            approval = row("Approve this connection", command)
            approval.add_suffix(button("Copy approval command", lambda *_: self.copy(command, "Authorization command copied"),
                                       icon_name="edit-copy-symbolic", css="flat"))
            connection.add(approval)
        self.content.append(connection)

        observer = self.state.get("observer", {})
        observations = group("Context Engine Readings")
        observed = row("Device Context", observer.get("detail", "Waiting for Context Engine"), icon_name="preferences-system-symbolic")
        observations.add(observed)
        if observer.get("status") == "pending" and observer.get("client", "").startswith(":"):
            command = "unityctl authorize " + observer["client"]
            observed.add_suffix(button("Copy Context Engine Approval", lambda *_: self.copy(command, "Context Engine approval command copied"),
                                       icon_name="edit-copy-symbolic", css="flat"))
        self.content.append(observations)

        devices = self.state["devices"]
        listing = group("Paired Devices", "From Context Engine" if devices else "Context Engine supplies your paired devices.")
        for device in devices:
            identifier = device["id"]
            description = ["Connected" if device["connected"] else "Offline"]
            if device["transport"]:
                description.append({"lan": "LAN", "bluetooth": "Bluetooth", "both": "LAN and Bluetooth"}.get(device["transport"], device["transport"]))
            battery = device["battery"].get("level")
            if battery is not None:
                description.append(f"Battery {battery}%" + (" · Charging" if device["battery"].get("charging") else ""))
            entry = Adw.ExpanderRow(use_markup=False, expanded=identifier in self.expanded_devices)
            entry.set_title(device["name"])
            entry.set_subtitle(" · ".join(description))
            entry.add_prefix(icon("phone-symbolic"))
            entry.add_suffix(button("Copy device ID", lambda _, key=identifier: self.copy(key, "Device ID copied"),
                                    icon_name="edit-copy-symbolic", css="flat"))
            entry.add_row(row("Device ID", identifier))
            for name, cap in sorted(device["capabilities"].items(), key=lambda item: (item[1]["status"] != "available", item[0])):
                title = name.replace("_", " ").capitalize()
                status = cap["status"].replace("_", " ").capitalize()
                details = status + (f" · {cap['reason']}" if cap["reason"] else "")
                entry.add_row(row(title, details))
            entry.connect("notify::expanded", self.device_expanded, identifier)
            listing.add(entry)
        self.content.append(listing)

        context = self.state["context"]
        sources = group("Desktop Context")
        sources.add(row("Unity Context Engine", context["status"], icon_name="preferences-system-symbolic"))
        if context["available"]:
            for title, text in (("Workload", context.get("workload")), ("Focused app", context.get("app"))):
                if text:
                    sources.add(row(title, text))
            for name, status in sorted(context["sources"].items()):
                sources.add(row(name.capitalize(), status.capitalize()))
        self.content.append(sources)

    def device_expanded(self, widget, param, identifier):
        if widget.get_expanded():
            self.expanded_devices.add(identifier)
        else:
            self.expanded_devices.discard(identifier)

    def show_activity(self):
        runs, history = self.state["runs"], self.state["history"]
        if runs:
            live = group("In Progress")
            for run in runs:
                item = row(run["name"], run["detail"], icon_name="content-loading-symbolic")
                item.add_suffix(button("Stop run", lambda _, key=run["id"]: self.command("CancelRun", "(s)", (key,)),
                                       icon_name="media-playback-stop-symbolic", css="flat"))
                live.add(item)
            self.content.append(live)
        recent = group("Recent Runs", "" if history else "No runs yet.")
        for run in history:
            status, image = RESULT_ICONS.get(run["status"], (run["status"], "dialog-information-symbolic"))
            try:
                when = datetime.fromisoformat(run["started"]).astimezone().strftime("%b %d · %H:%M")
            except (ValueError, TypeError):
                when = ""
            subtitle = " · ".join(filter(None, (status, when, run["reason"], run["detail"])))
            item = row(run["name"], subtitle, icon_name=image)
            if run.get("outputs"):
                item.add_suffix(button("View Script Output", lambda _, record=run: self.show_output(record),
                                       icon_name="utilities-terminal-symbolic", css="flat"))
            recent.add(item)
        self.content.append(recent)

    def show_output(self, run):
        dialog = Adw.Dialog(title="Script Output", content_width=650, content_height=480)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        contents = []
        for output in run["outputs"]:
            contents.append(f"Line {output['line']} · {output['target']} · Exit {output['exit_code']}")
            if output.get("stdout"):
                contents.append(output["stdout"])
            if output.get("stderr"):
                contents.append("Standard error\n" + output["stderr"])
            if output.get("truncated"):
                contents.append("Output truncated to the capture or saved-output limit")
            if output.get("timed_out"):
                contents.append("Script timed out")
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            left_margin=18, right_margin=18, top_margin=12, bottom_margin=12)
        view.get_buffer().set_text("\n\n".join(contents))
        toolbar.set_content(scrolled(view))
        dialog.set_child(toolbar)
        dialog.present(self)

    def show_guide(self):
        help = group("Build a Routine")
        for title, description, image in (
            ("Choose Blocks", "Open a routine and use the Blocks panel. Search or filter Triggers, Actions, and Logic.", "view-list-symbolic"),
            ("Drag One or More Blocks", "Select multiple palette items with Ctrl or Shift, then drag them into When or Then. Add Selected also works with a keyboard or touch.", "list-drag-handle-symbolic"),
            ("Set Trigger Conditions", "Choose whether all conditions or any condition must match. Click a condition to choose its device, comparison, and value.", "preferences-system-symbolic"),
            ("Configure Actions", "Click an action to choose its device and options. The available permissions are shown alongside the device selector.", "emblem-system-symbolic"),
            ("Branch and Wait", "Use If / Else to create separate sequences. Drop actions into either branch. Wait pauses for a duration, and Wait Until follows conditions with a timeout.", "alarm-symbolic"),
            ("Reorder or Move Groups", "Drag a block's handle to move it. Select several blocks using their checkboxes to move them together. The options menu also has Move Up, Move Down, Duplicate, and Remove.", "view-more-symbolic"),
            ("Activate a Mode", "A mode has separate When Activated and When Ended sequences. Add a condition to activate it automatically, or use its switch in Modes.", "weather-clear-night-symbolic"),
            ("Save and Run", "Enable Run Automatically for condition-based routines. The play button starts a routine on demand. Activity shows progress and results.", "media-playback-start-symbolic"),
        ):
            help.add(row(title, description, icon_name=image))
        self.content.append(help)


class Application(Adw.Application):
    def __init__(self, demo):
        super().__init__(application_id=APP_ID + (".Demo" if demo else ""))
        self.demo = demo

    def do_startup(self):
        Adw.Application.do_startup(self)
        assets = Path(__file__).resolve().parent
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(str(assets / "icons"))
        style = Gtk.CssProvider()
        style.load_from_path(str(assets / "style.css"))
        Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: [window.close() for window in self.get_windows()])
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Primary>q"])

    def do_activate(self):
        window = self.get_active_window()
        if window is None:
            window = Window(self, self.demo)
            window.connect("close-request", lambda *_: (window.client.close(), False)[1])
        window.present()

    def do_shutdown(self):
        for window in self.get_windows():
            if hasattr(window, "client"):
                window.client.close()
            elif hasattr(window, "cleanup"):
                window.cleanup()
        Adw.Application.do_shutdown(self)


def run_app(demo):
    if not hasattr(Adw, "Dialog"):
        raise SystemExit(f"{APP_NAME} requires Libadwaita 1.5 or newer")
    if not Gtk.init_check():
        raise SystemExit("Open Automation Engine inside a graphical Linux desktop session")
    return Application(demo).run([])
