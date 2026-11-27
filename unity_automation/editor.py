"""Adaptive visual workflow builder with a searchable draggable block palette."""

from copy import deepcopy
import json
import re
from uuid import uuid4

from .catalog import ACTIONS, TRIGGERS, Field
from .forms import ActionDialog, ConditionsDialog, FormDialog, PredicateDialog, ValueField, condition_title
from .script import RuleError
from .widgets import Adw, Gtk, box, button, icon, label, margin, row, scrolled
from gi.repository import Gdk, GLib, GObject
from .workflow import (action_spec, from_source, identifier, move_blocks, new_step, new_trigger,
                       to_source, validate_action)


LOGIC = (("if", "If / Else", "Choose different steps when conditions match"),
         ("wait", "Wait", "Pause for a duration"),
         ("until", "Wait Until", "Continue when conditions match, with a timeout"))


class WaitDialog(FormDialog):
    def __init__(self, editor, block, callback):
        self.block, self.editor = deepcopy(block), editor
        super().__init__("Wait Until" if block["kind"] == "until" else "Wait", callback)
        group = Adw.PreferencesGroup()
        self.content.append(group)
        seconds = block["seconds"]
        unit = 3600 if seconds >= 3600 and seconds % 3600 == 0 else 60 if seconds >= 60 and seconds % 60 == 0 else 1
        self.amount = ValueField(group, Field("amount", "Timeout" if block["kind"] == "until" else "Duration", "decimal", 5,
                                             minimum=.001, maximum=86_400), seconds / unit, lambda *_: None)
        self.unit = ValueField(group, Field("unit", "Unit", "choice", "Seconds", ("Seconds", "Minutes", "Hours")),
                               {1: "Seconds", 60: "Minutes", 3600: "Hours"}[unit], lambda *_: None)
        if block["kind"] == "until":
            self.condition_row = row("Continue When", condition_title(block["test"], editor.devices, editor.modes))
            self.condition_row.set_activatable(True)
            self.condition_row.add_suffix(icon("go-next-symbolic"))
            self.condition_row.connect("activated", self.edit_conditions)
            group.add(self.condition_row)
        self.finish_layout()

    def edit_conditions(self, *_):
        def apply(test):
            self.block["test"] = test
            self.condition_row.set_subtitle(condition_title(test, self.editor.devices, self.editor.modes))
        ConditionsDialog(self.editor, self.block["test"], apply).present(self)

    def value(self):
        seconds = self.amount.value() * {"Seconds": 1, "Minutes": 60, "Hours": 3600}[self.unit.value()]
        if not 0 < seconds <= 86_400:
            raise RuleError("Choose a duration between 0.001 seconds and 24 hours")
        return self.block | {"seconds": seconds}


class Editor(Adw.Dialog):
    def __init__(self, window, record):
        self.window, self.record, self.kind = window, record, record["kind"]
        self.devices = sorted(window.state.get("devices", []), key=lambda device: not device["connected"])
        self.modes = [rule for rule in window.state.get("rules", []) if rule["kind"] == "mode"]
        self.workflow = from_source(record["script"], self.kind)
        self.session = uuid4().hex
        self.drag_payloads = {}
        self.selected = set()
        self.palette_checked = set()
        self.saving = False
        self.destination = self.workflow["steps"]
        self.palette_kind = "Triggers"
        super().__init__(title=f"{'Edit' if record['id'] else 'New'} {self.kind.capitalize()}",
                         content_width=1050, content_height=760, width_request=320, height_request=360)
        toolbar = Adw.ToolbarView()
        self.set_child(toolbar)
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_start(button("Cancel", lambda *_: self.close()))
        self.library_button = Gtk.ToggleButton(icon_name="sidebar-show-symbolic", tooltip_text="Show Blocks (F9)", active=True)
        header.pack_start(self.library_button)
        self.save_button = button("Save", self.save, css="suggested-action")
        header.pack_end(self.save_button)
        toolbar.add_top_bar(header)
        self.split = Adw.OverlaySplitView(min_sidebar_width=230, max_sidebar_width=290, sidebar_width_fraction=.28)
        toolbar.set_content(self.split)
        self.library_button.bind_property("active", self.split, "show-sidebar", GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760sp"))
        breakpoint.add_setter(self.split, "collapsed", True)
        breakpoint.add_setter(self.split, "show-sidebar", False)
        self.add_breakpoint(breakpoint)
        shortcuts = Gtk.ShortcutController()
        shortcuts.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("F9"),
            Gtk.CallbackAction.new(lambda *_: (self.library_button.set_active(not self.library_button.get_active()), True)[1])))
        self.add_controller(shortcuts)
        self.build_palette()
        self.build_canvas()
        self.render()

    def default_device(self):
        return self.devices[0]["id"] if self.devices else ""

    def default_mode(self):
        return self.modes[0]["id"] if self.modes else ""

    def build_palette(self):
        palette = margin(box(True, 10), 12)
        palette.append(label("Blocks", "title-3"))
        self.search = Gtk.SearchEntry(placeholder_text="Search triggers and actions")
        self.search.update_property([Gtk.AccessibleProperty.LABEL], ["Search blocks"])
        self.search.connect("search-changed", lambda *_: self.palette.invalidate_filter())
        palette.append(self.search)
        self.tabs = Gtk.Stack()
        for name in ("Triggers", "Actions", "Logic"):
            self.tabs.add_titled(box(), name, name)
        switcher = Gtk.StackSwitcher(stack=self.tabs, halign=Gtk.Align.FILL)
        switcher.add_css_class("compact")
        palette.append(switcher)
        self.category = Gtk.DropDown.new_from_strings(["All Categories"])
        self.category.update_property([Gtk.AccessibleProperty.LABEL], ["Block category"])
        self.category.connect("notify::selected", lambda *_: self.palette.invalidate_filter())
        palette.append(self.category)
        self.palette = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE, activate_on_single_click=False)
        self.palette.add_css_class("boxed-list")
        self.palette.set_filter_func(self.filter_palette)
        self.palette.connect("row-activated", lambda _, item: self.add_palette_items([item.catalog_key]))
        self.palette.connect("selected-rows-changed", self.palette_selection_changed)
        listing = scrolled(self.palette)
        listing.set_vexpand(True)
        palette.append(listing)
        self.selection_label = label("Select one or more blocks", "dim-label", wrap=True)
        palette.append(self.selection_label)
        self.add_selected_button = button("Add Selected", lambda *_: self.add_palette_items(self.selected_palette_keys()))
        self.add_selected_button.set_sensitive(False)
        palette.append(self.add_selected_button)
        self.tabs.connect("notify::visible-child-name", self.switch_palette)
        self.split.set_sidebar(palette)
        self.switch_palette()

    def filter_palette(self, item):
        query = self.search.get_text().casefold().strip()
        selected = self.category.get_selected_item()
        category = selected.get_string() if selected else "All Categories"
        return (not query or all(part in item.query for part in query.split())) and (category == "All Categories" or item.category == category)

    def switch_palette(self, *_):
        self.palette_kind = self.tabs.get_visible_child_name() or "Triggers"
        self.palette_checked.clear()
        while child := self.palette.get_first_child():
            self.palette.remove(child)
        if self.palette_kind == "Triggers":
            entries = [("schedule", "Time and Days", "Time", "Start at a time on selected days")]
            entries += [(spec.key, spec.title, spec.category, "") for spec in TRIGGERS]
        elif self.palette_kind == "Actions":
            entries = [(spec.key, spec.title, spec.category, "") for spec in ACTIONS]
        else:
            entries = [(key, title, "Logic", description) for key, title, description in LOGIC]
        categories = ["All Categories", *sorted({entry[2] for entry in entries})]
        self.category.set_model(Gtk.StringList.new(categories))
        self.category.set_selected(0)
        for key, title, category, description in entries:
            item = Gtk.ListBoxRow()
            item.catalog_key, item.category = key, category
            item.query = (title + " " + category + " " + description).casefold()
            content = margin(box(spacing=8), 8)
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            check.update_property([Gtk.AccessibleProperty.LABEL], ["Select " + title])
            check.connect("toggled", lambda widget, key=key: self.check_palette_item(key, widget.get_active()))
            content.append(check)
            content.append(icon("list-drag-handle-symbolic", "dim-label"))
            copy = box(True, 3)
            copy.set_hexpand(True)
            copy.append(label(title, wrap=True))
            copy.append(label(category, "dim-label"))
            content.append(copy)
            item.set_child(content)
            item.set_tooltip_text(description or f"Drag {title.lower()} into the workflow")
            self.palette.append(item)
            drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)
            drag.connect("prepare", self.prepare_palette_drag, item)
            item.add_controller(drag)

    def palette_selection_changed(self, *_):
        count = len(self.selected_palette_keys())
        self.selection_label.set_text(f"{count} selected · Drag to the workflow" if count else "Select one or more blocks")
        self.add_selected_button.set_sensitive(count > 0)

    def check_palette_item(self, key, active):
        if active:
            self.palette_checked.add(key)
        else:
            self.palette_checked.discard(key)
        self.palette_selection_changed()

    def selected_palette_keys(self):
        if not self.palette_checked:
            return [item.catalog_key for item in self.palette.get_selected_rows()]
        result = []
        item = self.palette.get_first_child()
        while item is not None:
            if item.catalog_key in self.palette_checked:
                result.append(item.catalog_key)
            item = item.get_next_sibling()
        return result

    def drag_content(self, payload):
        if len(self.drag_payloads) >= 32:
            del self.drag_payloads[next(iter(self.drag_payloads))]
        token = identifier()
        self.drag_payloads[token] = payload
        value = GObject.Value(GObject.TYPE_STRING)
        value.set_string(self.session + ":" + token)
        return Gdk.ContentProvider.new_for_value(value)

    def prepare_palette_drag(self, source, x, y, item):
        if item.catalog_key in self.palette_checked:
            keys = self.selected_palette_keys()
        elif not item.is_selected():
            self.palette.unselect_all()
            self.palette.select_row(item)
            keys = [item.catalog_key]
        else:
            keys = [selected.catalog_key for selected in self.palette.get_selected_rows()]
        return self.drag_content({"source": "palette", "type": self.palette_kind, "keys": keys})

    def prepare_step_drag(self, source, x, y, block, trigger=False):
        if block["id"] not in self.selected:
            self.selected = {block["id"]}
        return self.drag_content({"source": "workflow", "type": "Triggers" if trigger else "Steps", "ids": set(self.selected)})

    def attach_drop(self, widget, destination, *, trigger=False, index=None):
        target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        target.connect("drop", lambda _, value, x, y: self.drop(value, destination, trigger, index))
        widget.add_controller(target)
        return target

    def drop(self, value, destination, trigger=False, index=None):
        if not isinstance(value, str) or not value.startswith(self.session + ":"):
            return False
        payload = self.drag_payloads.get(value.partition(":")[2])
        if payload is None:
            return False
        if trigger != (payload["type"] == "Triggers"):
            self.set_feedback("Drop triggers in When, and actions or logic in a step sequence", error=True)
            return False
        position = len(destination) if index is None else index
        try:
            if payload["source"] == "palette":
                blocks = self.create_blocks(payload["keys"], trigger)
                destination[position:position] = blocks
            elif trigger:
                source = self.workflow["triggers"]["items"]
                blocks = [item for item in source if item["id"] in payload["ids"]]
                if len(blocks) != len(payload["ids"]):
                    raise RuleError("Select only triggers to move them here")
                position -= sum(item in blocks for item in destination[:position])
                for block in blocks:
                    source.remove(block)
                destination[position:position] = blocks
            else:
                move_blocks(self.workflow, payload["ids"], destination, position)
                blocks = []
        except RuleError as error:
            self.set_feedback(str(error), error=True)
            return False
        del self.drag_payloads[value.partition(":")[2]]
        self.selected.clear()
        self.render()
        if payload["source"] == "palette" and len(blocks) == 1:
            GLib.idle_add(lambda: (self.configure(blocks[0], destination), False)[1])
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)
        return True

    def create_blocks(self, keys, trigger):
        factory = (lambda key: new_trigger(key, self.default_device(), self.default_mode())) if trigger else (lambda key: new_step(key, self.default_device()))
        return [factory(key) for key in keys]

    def add_palette_items(self, keys):
        if not keys:
            return
        trigger = self.palette_kind == "Triggers"
        destination = self.workflow["triggers"]["items"] if trigger else self.destination
        blocks = self.create_blocks(keys, trigger)
        destination.extend(blocks)
        self.selected.clear()
        self.render()
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)
        if len(blocks) == 1:
            self.configure(blocks[0], destination)

    def build_canvas(self):
        self.canvas = margin(box(True, 18), 18)
        self.scroller = scrolled(Adw.Clamp(maximum_size=780, child=self.canvas))
        self.split.set_content(self.scroller)
        self.general = Adw.PreferencesGroup()
        self.name = Adw.EntryRow(title="Name", text=self.record["name"])
        self.name.connect("changed", self.validate)
        self.general.add(self.name)
        self.automatic = Adw.SwitchRow(title="Activate Automatically" if self.kind == "mode" else "Run Automatically",
                                      active=self.record["enabled"])
        self.general.add(self.automatic)
        self.body = box(True, 18)
        self.feedback = label("", "dim-label", wrap=True)
        self.canvas.append(self.general)
        self.canvas.append(self.body)
        self.canvas.append(self.feedback)
        if self.record["id"]:
            self.canvas.append(button("Remove " + self.kind.capitalize(), self.remove, css="destructive-action"))

    def render(self):
        while child := self.body.get_first_child():
            self.body.remove(child)
        triggers = self.workflow["triggers"]
        self.render_triggers(triggers)
        self.render_sequence(self.workflow["steps"], "When Activated" if self.kind == "mode" else "Then", self.body)
        if self.kind == "mode":
            self.render_sequence(self.workflow["leave"], "When Ended", self.body)
        self.automatic.set_sensitive(bool(triggers["items"]))
        self.validate()

    def section_header(self, title, add):
        heading = box(spacing=8)
        text = label(title, "heading")
        text.set_hexpand(True)
        heading.append(text)
        heading.append(button("Add Blocks", add, icon_name="list-add-symbolic", css="flat"))
        return heading

    def choose_destination(self, sequence, triggers=False):
        if not triggers:
            self.destination = sequence
        self.tabs.set_visible_child_name("Triggers" if triggers else "Actions")
        self.split.set_show_sidebar(True)
        self.search.grab_focus()

    def render_triggers(self, triggers):
        section = box(True, 8)
        section.append(self.section_header("When", lambda *_: self.choose_destination(triggers["items"], True)))
        listing = Adw.PreferencesGroup()
        if triggers["items"]:
            match = Adw.ComboRow(title="Start When", model=Gtk.StringList.new(["All conditions match", "Any condition matches"]),
                                selected=0 if triggers["kind"] == "all" else 1)
            match.connect("notify::selected", lambda *_: (triggers.update(kind="all" if match.get_selected() == 0 else "any"), self.validate()))
            listing.add(match)
        else:
            listing.add(row("Run on Demand", "Add triggers for automatic activation", icon_name="media-playback-start-symbolic"))
        section.append(listing)
        for index, block in enumerate(triggers["items"]):
            group = Adw.PreferencesGroup()
            item = row(condition_title(block, self.devices, self.modes))
            item.set_activatable(True)
            item.connect("activated", lambda _, b=block: self.configure(b, triggers["items"]))
            self.add_block_controls(item, block, triggers["items"], trigger=True)
            self.attach_drop(item, triggers["items"], trigger=True, index=index)
            group.add(item)
            section.append(group)
        section.append(self.drop_zone(triggers["items"], True))
        self.body.append(section)

    def drop_zone(self, sequence, trigger=False):
        zone = button("Drop Triggers Here" if trigger else "Drop Actions or Logic Here",
                      lambda *_: self.choose_destination(sequence, trigger), css="drop-zone")
        zone.set_hexpand(True)
        self.attach_drop(zone, sequence, trigger=trigger)
        return zone

    def render_sequence(self, sequence, title, parent):
        section = box(True, 8)
        section.append(self.section_header(title, lambda *_: self.choose_destination(sequence)))
        for index, block in enumerate(sequence):
            self.render_step(block, sequence, index, section)
        section.append(self.drop_zone(sequence))
        parent.append(section)

    def render_step(self, block, sequence, index, parent):
        group = Adw.PreferencesGroup()
        kind = block["kind"]
        if kind == "if":
            item = Adw.ExpanderRow(title="If / Else", use_markup=False, expanded=True)
            item.set_subtitle(condition_title(block["test"], self.devices, self.modes))
            item.add_suffix(button("Configure Conditions", lambda *_: self.configure(block, sequence), icon_name="emblem-system-symbolic", css="flat"))
            branches = margin(box(True, 12), 12)
            self.render_sequence(block["then"], "If Conditions Match", branches)
            self.render_sequence(block["otherwise"], "Otherwise", branches)
            item.add_row(branches)
        else:
            title, subtitle, glyph = self.step_description(block)
            item = row(title, subtitle, icon_name=glyph)
            item.set_activatable(True)
            item.connect("activated", lambda *_: self.configure(block, sequence))
            item.add_suffix(icon("go-next-symbolic", "dim-label"))
        self.add_block_controls(item, block, sequence)
        self.attach_drop(item, sequence, index=index)
        group.add(item)
        parent.append(group)

    def step_description(self, block):
        if block["kind"] == "wait":
            return "Wait", self.duration_label(block["seconds"]), "alarm-symbolic"
        if block["kind"] == "until":
            return "Wait Until", condition_title(block["test"], self.devices, self.modes) + " · " + self.duration_label(block["seconds"]), "alarm-symbolic"
        action = block["action"]
        spec = action_spec(action)
        title = spec.title if spec else action.label.replace("_", " ").capitalize()
        device = next((device["name"] for device in self.devices if device["id"] == action.device), "Choose device" if action.targeted else "This computer")
        try:
            validate_action(action)
        except RuleError as error:
            return title, str(error), "dialog-warning-symbolic"
        return title, device, "system-run-symbolic"

    @staticmethod
    def duration_label(seconds):
        if seconds >= 3600 and seconds % 3600 == 0:
            return f"{seconds / 3600:g} hours"
        if seconds >= 60 and seconds % 60 == 0:
            return f"{seconds / 60:g} minutes"
        return f"{seconds:g} seconds"

    def add_block_controls(self, item, block, sequence, trigger=False):
        select = Gtk.CheckButton(active=block["id"] in self.selected, valign=Gtk.Align.CENTER,
                                 tooltip_text="Select this block for a group move")
        select.update_property([Gtk.AccessibleProperty.LABEL], ["Select block"])
        select.connect("toggled", lambda widget: self.selected.add(block["id"]) if widget.get_active() else self.selected.discard(block["id"]))
        item.add_prefix(select)
        handle = icon("list-drag-handle-symbolic", "dim-label")
        handle.set_tooltip_text("Drag to reorder selected blocks")
        drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        drag.connect("prepare", self.prepare_step_drag, block, trigger)
        handle.add_controller(drag)
        item.add_prefix(handle)
        menu = Gtk.MenuButton(icon_name="view-more-symbolic", tooltip_text="Block Options", valign=Gtk.Align.CENTER)
        popover = Gtk.Popover()
        actions = margin(box(True, 2), 5)
        for text, callback in (("Move Up", lambda: self.shift(sequence, block, -1)),
                               ("Move Down", lambda: self.shift(sequence, block, 1)),
                               ("Duplicate", lambda: self.duplicate(sequence, block)),
                               ("Remove", lambda: self.remove_block(sequence, block))):
            def activate(*_, callback=callback):
                popover.popdown()
                callback()
            actions.append(button(text, activate, css="flat"))
        popover.set_child(actions)
        menu.set_popover(popover)
        item.add_suffix(menu)

    def shift(self, sequence, block, offset):
        index = sequence.index(block)
        destination = index + offset
        if 0 <= destination < len(sequence):
            sequence[index], sequence[destination] = sequence[destination], sequence[index]
            self.render()

    def duplicate(self, sequence, block):
        copied = deepcopy(block)
        def renew(item):
            item["id"] = identifier()
            for key in ("then", "otherwise", "items"):
                for child in item.get(key, []):
                    renew(child)
            if "test" in item:
                renew(item["test"])
        renew(copied)
        sequence.insert(sequence.index(block) + 1, copied)
        self.render()

    def remove_block(self, sequence, block):
        sequence.remove(block)
        self.selected.discard(block["id"])
        if self.destination is not self.workflow["steps"] and block["kind"] == "if":
            self.destination = self.workflow["steps"]
        self.render()

    def configure(self, block, sequence):
        def apply(value):
            if block not in sequence:
                return
            index = sequence.index(block)
            sequence[index] = value
            self.render()
        kind = block["kind"]
        if kind == "action":
            ActionDialog(self, block["action"], lambda action: apply(block | {"action": action})).present(self)
        elif kind == "if":
            ConditionsDialog(self, block["test"], lambda test: apply(block | {"test": test})).present(self)
        elif kind in ("wait", "until"):
            WaitDialog(self, block, apply).present(self)
        elif kind in ("all", "any", "not"):
            ConditionsDialog(self, block, apply).present(self)
        else:
            PredicateDialog(self, block, apply).present(self)

    def source(self):
        return to_source(self.workflow, self.kind)

    def set_feedback(self, message, *, error=False):
        self.feedback.set_text(message)
        self.feedback.remove_css_class("dim-label" if error else "error")
        self.feedback.add_css_class("error" if error else "dim-label")

    def validate(self, *_):
        if not hasattr(self, "feedback"):
            return
        try:
            self.source()
        except RuleError as error:
            self.set_feedback(re.sub(r"^Line \d+ · ", "", str(error)), error=True)
            self.save_button.set_sensitive(False)
        else:
            self.set_feedback("Ready to save" if self.workflow["triggers"]["items"] else "Runs on demand")
            self.save_button.set_sensitive(not self.saving and bool(self.name.get_text().strip()))

    def save(self, *_):
        try:
            source = self.source()
        except RuleError as error:
            self.set_feedback(str(error), error=True)
            return
        self.saving = True
        self.save_button.set_sensitive(False)
        record = {"id": self.record["id"], "kind": self.kind, "name": self.name.get_text().strip(),
                  "enabled": self.automatic.get_sensitive() and self.automatic.get_active(), "script": source}
        def saved(identifier):
            self.window.toast(self.kind.capitalize() + " saved")
            self.close()
        def failed(error):
            self.saving = False
            self.validate()
            self.set_feedback(error, error=True)
        self.window.command("SaveRule", "(s)", (json.dumps(record),), saved, failed)

    def remove(self, *_):
        dialog = Adw.AlertDialog(heading=f"Remove {self.kind}?", body=f"“{self.record['name']}” will be removed.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _, choice: self.window.command("DeleteRule", "(s)", (self.record["id"],),
                       lambda _: self.close(), lambda error: self.set_feedback(error, error=True)) if choice == "remove" else None)
        dialog.present(self)
