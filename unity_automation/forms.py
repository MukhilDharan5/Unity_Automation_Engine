"""Typed, code-free configuration dialogs for workflow blocks."""

from copy import deepcopy
from dataclasses import replace
import re

from .catalog import Field, TRIGGERS, TRIGGER_BY_ID
from .script import Action, RuleError
from .widgets import Adw, Gtk, box, button, icon, label, margin, row, scrolled
from gi.repository import GLib
from .workflow import action_spec, expression_source, get_value, identifier, new_trigger, set_value, validate_action


OPERATORS = {"==": "is", "!=": "is not", "<": "is below", "<=": "is at most", ">": "is above", ">=": "is at least",
             "contains": "contains", "not contains": "does not contain", "in": "is one of", "not in": "is none of",
             "is unknown": "is unavailable", "is not unknown": "is available"}


def combo(title, pairs, value, changed=lambda *_: None):
    pairs = list(pairs)
    values = [item[0] for item in pairs]
    if value not in values:
        pairs.append((value, str(value) if value else "Choose…"))
        values.append(value)
    widget = Adw.ComboRow(title=title, use_markup=False,
                          model=Gtk.StringList.new([item[1] for item in pairs]), selected=values.index(value))
    widget.connect("notify::selected", changed)
    return widget, lambda: values[widget.get_selected()]


def device_combo(devices, selected, changed=lambda *_: None):
    options = [(device["id"], device["name"] + ("" if device["connected"] else " · Offline")) for device in devices]
    if not options:
        options = [("", "Pair a device in Unity")]
    return combo("Device", options, selected, changed)


class ValueField:
    def __init__(self, group, field, value, changed, choices=()):
        self.field, self.group, self.changed = field, group, changed
        self.reader = None
        if field.optional and field.kind in ("number", "decimal"):
            self.optional = Adw.ExpanderRow(title=field.label, show_enable_switch=True,
                                           enable_expansion=value is not None, expanded=value is not None)
            group.add(self.optional)
            nested = replace(field, label="Value", optional=False)
            self.child = ValueField(self.optional, nested, field.default if value is None else value, changed)
            self.optional.connect("notify::enable-expansion", changed)
            return
        if field.optional and field.kind == "bool":
            item, self.reader = combo(field.label, [(None, "Use default"), (True, "On"), (False, "Off")], value, changed)
        elif field.kind == "bool":
            item = Adw.SwitchRow(title=field.label, active=bool(value))
            item.connect("notify::active", changed)
            self.reader = item.get_active
        elif field.kind in ("number", "decimal"):
            adjustment = Gtk.Adjustment(value=field.default if value is None else value,
                                        lower=field.minimum, upper=field.maximum,
                                        step_increment=.01 if field.kind == "decimal" else 1, page_increment=10)
            item = Adw.SpinRow(title=field.label, adjustment=adjustment, digits=2 if field.kind == "decimal" else 0)
            item.connect("notify::value", changed)
            self.reader = item.get_value if field.kind == "decimal" else lambda: int(item.get_value())
        elif field.kind == "choice":
            options = [(entry, str(entry).replace("_", " ").capitalize()) for entry in field.choices]
            if field.optional:
                options.insert(0, (None, "Use default"))
            item, self.reader = combo(field.label, options, value, changed)
        elif field.kind == "multi-choice":
            values = list(dict.fromkeys([*field.choices, *(value or [])]))
            item = Adw.ExpanderRow(title=field.label, expanded=True)
            toggles = []
            for entry in values:
                toggle = Adw.SwitchRow(title=str(entry).capitalize(), active=entry in (value or []))
                toggle.connect("notify::active", changed)
                item.add_row(toggle)
                toggles.append((entry, toggle))
            self.reader = lambda: [entry for entry, toggle in toggles if toggle.get_active()]
        elif field.kind == "time":
            value = value or "09:00"
            hours, minutes = (value.split(":") if re.fullmatch(r"\d\d:\d\d", value) else ("09", "00"))
            item = row(field.label)
            time = box(spacing=4)
            hour = Gtk.SpinButton.new_with_range(0, 23, 1)
            minute = Gtk.SpinButton.new_with_range(0, 59, 1)
            hour.set_value(int(hours))
            minute.set_value(int(minutes))
            hour.update_property([Gtk.AccessibleProperty.LABEL], ["Hour"])
            minute.update_property([Gtk.AccessibleProperty.LABEL], ["Minute"])
            time.append(hour)
            time.append(label(":"))
            time.append(minute)
            item.add_suffix(time)
            hour.connect("value-changed", changed)
            minute.connect("value-changed", changed)
            self.reader = lambda: f"{hour.get_value_as_int():02}:{minute.get_value_as_int():02}"
        elif field.kind in ("app", "library-script"):
            options = list(choices)
            if not value:
                prompt = ("Choose a script" if choices else "Create or import a script in Scripts") if field.kind == "library-script" else "Choose an application"
                options.insert(0, ("", prompt))
            item, self.reader = combo(field.label, options, value or "", changed)
        elif field.kind in ("request-id", "sequence") and value == "auto":
            item = row(field.label, "Generated automatically for each execution")
            self.reader = lambda: "auto"
        elif field.kind == "contact-fields":
            item = Adw.ExpanderRow(title=field.label, expanded=True)
            self.contacts = deepcopy(value or [])
            self.contact_container = box(True, 6)
            content = margin(box(True, 6), 8)
            content.append(self.contact_container)
            content.append(button("Add Contact Field", self.add_contact))
            item.add_row(content)
            self.render_contacts()
            self.reader = lambda: deepcopy(self.contacts)
        elif field.kind == "multiline":
            item = Adw.ExpanderRow(title=field.label, expanded=True)
            view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, monospace=field.key == "script",
                                left_margin=8, right_margin=8, top_margin=8, bottom_margin=8)
            view.update_property([Gtk.AccessibleProperty.LABEL], [field.label])
            buffer = view.get_buffer()
            buffer.set_text(value or "")
            buffer.connect("changed", changed)
            area = scrolled(view, height=240 if field.key == "script" else 90)
            area.add_css_class("frame")
            item.add_row(margin(area, 8))
            self.reader = lambda: buffer.get_text(*buffer.get_bounds(), True)
        else:
            item = Adw.EntryRow(title=field.label + (" (optional)" if field.optional else ""), text=str(value) if value is not None else "")
            item.connect("changed", changed)
            self.reader = item.get_text
            options = list(choices)
            if options:
                picker = Gtk.MenuButton(icon_name="view-list-symbolic", tooltip_text="Choose from available values")
                popover = Gtk.Popover()
                listing = box(True, 2)
                for key, title in options:
                    def choose(*_, key=key):
                        item.set_text(str(key))
                        popover.popdown()
                    listing.append(button(title, choose, css="flat"))
                viewport = scrolled(listing, height=220)
                viewport.set_min_content_width(220)
                popover.set_child(viewport)
                picker.set_popover(popover)
                item.add_suffix(picker)
            if field.kind in ("file", "image"):
                item.add_suffix(button("Choose File", lambda *_: self.pick_file(item), icon_name="document-open-symbolic", css="flat"))
        self.widget = item
        if isinstance(group, Adw.ExpanderRow):
            group.add_row(item)
        else:
            group.add(item)

    def value(self):
        if hasattr(self, "optional"):
            return self.child.value() if self.optional.get_enable_expansion() else None
        value = self.reader()
        return None if self.field.optional and value == "" else value

    def pick_file(self, entry):
        dialog = Gtk.FileDialog(title="Choose a File")
        def selected(source, result):
            try:
                file = source.open_finish(result)
                entry.set_text(file.get_path() or "")
            except GLib.Error:
                pass
        dialog.open(entry.get_root(), None, selected)

    def add_contact(self, *_):
        if len(self.contacts) < 50:
            self.contacts.append({"mime": "vnd.android.cursor.item/phone_v2", "value": ""})
            self.render_contacts()
            self.changed()

    def render_contacts(self):
        while child := self.contact_container.get_first_child():
            self.contact_container.remove(child)
        for index, contact in enumerate(self.contacts):
            group = Adw.PreferencesGroup()
            types = [("vnd.android.cursor.item/phone_v2", "Phone"), ("vnd.android.cursor.item/email_v2", "Email"),
                     ("vnd.android.cursor.item/postal-address_v2", "Address"), ("vnd.android.cursor.item/organization", "Organization"),
                     ("vnd.android.cursor.item/website", "Website"), ("vnd.android.cursor.item/note", "Note")]
            kind, reader = combo("Type", types, contact.get("mime"), lambda *_, c=contact: None)
            kind.connect("notify::selected", lambda *_, c=contact, r=reader: (c.update(mime=r()), self.changed()))
            kind.add_suffix(button("Remove Field", lambda *_, index=index: self.remove_contact(index), icon_name="user-trash-symbolic", css="flat"))
            group.add(kind)
            for key in ("value", "label", "extra"):
                item = Adw.EntryRow(title=key.capitalize(), text=contact.get(key, ""))
                item.connect("changed", lambda widget, k=key, c=contact: (c.update({k: widget.get_text()}), self.changed()))
                group.add(item)
            self.contact_container.append(group)

    def remove_contact(self, index):
        self.contacts.pop(index)
        self.render_contacts()
        self.changed()


class FormDialog(Adw.Dialog):
    def __init__(self, title, callback):
        super().__init__(title=title, content_width=550, content_height=560)
        self.callback = callback
        toolbar = Adw.ToolbarView()
        self.set_child(toolbar)
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_start(button("Cancel", lambda *_: self.close()))
        self.apply = button("Apply", self.submit, css="suggested-action")
        header.pack_end(self.apply)
        toolbar.add_top_bar(header)
        self.content = margin(box(True, 15), 18)
        toolbar.set_content(scrolled(Adw.Clamp(child=self.content)))
        self.feedback = label("", "error", wrap=True)

    def finish_layout(self):
        self.content.append(self.feedback)

    def submit(self, *_):
        try:
            value = self.value()
        except (RuleError, ValueError) as error:
            self.feedback.set_text(str(error))
            return
        self.callback(value)
        self.close()


class ActionDialog(FormDialog):
    def __init__(self, parent, action, callback):
        self.action = deepcopy(action)
        self.spec = action_spec(action)
        self.parent_editor = parent
        super().__init__(self.spec.title if self.spec else action.label.replace("_", " ").capitalize(), callback)
        group = Adw.PreferencesGroup()
        self.target = lambda: ""
        if action.targeted:
            device, self.target = device_combo(parent.devices, action.device)
            group.add(device)
        if action.kind == "unity":
            self.capability = label("", "dim-label", wrap=True)
            device.connect("notify::selected", self.show_capability)
        self.payload = deepcopy(action.payload)
        self.fields = list(self.spec.fields) if self.spec else []
        covered = {item.key for item in self.fields}
        fixed = set(self.spec.fixed) if self.spec else set()
        def extra(data, prefix=""):
            for key, value in data.items():
                path = prefix + key
                if path in covered or not prefix and key in fixed and not isinstance(value, dict):
                    continue
                if isinstance(value, dict):
                    extra(value, path + ".")
                elif type(value) in (str, int, float, bool):
                    kind = {str: "text", int: "number", float: "decimal", bool: "bool"}[type(value)]
                    self.fields.append(Field(path, key.replace("_", " ").capitalize(), kind, value, minimum=-2**53, maximum=2**53))
        extra(action.payload)
        self.content.append(group)
        if action.kind == "shell" or action.feature == "shell":
            target = "your Linux account" if action.kind == "shell" else "Unity's app permissions or its approved Shizuku shell"
            self.content.append(label("Runs with " + target + ". Activity saves output from the latest four script steps.", "dim-label", wrap=True))
        if action.kind == "unity":
            self.content.append(self.capability)
            self.show_capability()
        if action.targeted:
            device.connect("notify::selected", self.device_changed)
        self.parameter_group = None
        self.build_parameters()
        if not self.fields:
            self.content.append(label("This action has no additional options.", "dim-label", wrap=True))
        self.finish_layout()

    def build_parameters(self):
        if self.parameter_group is not None:
            self.content.remove(self.parameter_group)
        self.parameter_group = Adw.PreferencesGroup()
        self.parameters = []
        choices = self.parent_editor.window.state.get("choices", {}).get(self.target(), {})
        for item in self.fields:
            options = choices.get(item.kind, [])
            if item.kind == "app":
                from gi.repository import Gio
                apps = {app.get_id(): app.get_display_name() for app in Gio.AppInfo.get_all() if app.get_id() and app.should_show()}
                apps.update({app["id"]: app["name"] for app in self.parent_editor.window.state.get("applications", [])})
                options = sorted(apps.items(), key=lambda pair: pair[1].casefold())
            elif item.kind == "library-script":
                from .scripts.core import Store as ScriptStore
                if not self.parent_editor.window.demo:
                    options = [(script.id, script.name + ("" if script.enabled else " · Disabled"))
                               for script in ScriptStore().library_scripts()]
                else:
                    options = []
            control = ValueField(self.parameter_group, item, get_value(self.payload, item.key), lambda *_: None, options)
            self.parameters.append((item.key, control))
        self.content.append(self.parameter_group)

    def device_changed(self, *_):
        for key, control in self.parameters:
            set_value(self.payload, key, control.value())
        for item in self.fields:
            if item.kind in ("media-session", "desktop_media-session", "desktop-output", "phone-output", "track",
                             "notification", "notification-action", "call", "photo", "remote-file", "screen-session", "peripheral", "headset"):
                set_value(self.payload, item.key, None if item.optional else item.default)
        self.build_parameters()

    def show_capability(self, *_):
        device = next((device for device in self.parent_editor.devices if device["id"] == self.target()), None)
        cap = device.get("capabilities", {}).get(self.action.feature, {}) if device else {}
        status = cap.get("status", "unavailable").replace("_", " ").capitalize()
        self.capability.set_text(status + (" · " + cap["reason"] if cap.get("reason") else ""))

    def value(self):
        payload = deepcopy(self.payload)
        for key, field in self.parameters:
            set_value(payload, key, field.value())
        action = Action(self.action.kind, payload, self.target(), self.action.feature, self.action.command)
        validate_action(action)
        return action


def trigger_spec(block):
    return next((spec for spec in TRIGGERS if spec.path == block.get("path")), None)


def condition_title(block, devices=(), modes=()):
    kind = block["kind"]
    if kind in ("all", "any"):
        return ("All" if kind == "all" else "Any") + f' of {len(block["items"])} conditions'
    if kind == "not":
        return "Reverse · " + condition_title(block["items"][0], devices, modes)
    if kind == "schedule":
        return "At " + block["time"] + " · " + ", ".join(day.capitalize() for day in block["days"])
    if kind == "expression":
        return "Existing custom condition"
    spec = trigger_spec(block)
    title = spec.title if spec else block["path"].replace(".", " · ").replace("_", " ").capitalize()
    target = next((device["name"] for device in devices if device["id"] == block.get("target")), "")
    if block["path"] == "modes":
        target = next((mode["name"] for mode in modes if mode["id"] == block.get("target")), block.get("target", ""))
    value = block.get("value")
    displayed = "On" if value is True else "Off" if value is False else ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    operator = OPERATORS[block["operator"]]
    return (target + " · " if target else "") + title + " " + operator + (" " + displayed if "unknown" not in block["operator"] else "")


class PredicateDialog(FormDialog):
    def __init__(self, editor, block, callback):
        self.editor, self.block = editor, deepcopy(block)
        super().__init__("Condition", callback)
        self.form = Adw.PreferencesGroup()
        self.content.append(self.form)
        self.value_group = Adw.PreferencesGroup()
        self.content.append(self.value_group)
        if block["kind"] == "schedule":
            self.time = ValueField(self.form, Field("time", "Time", "time", "09:00"), block["time"], lambda *_: None)
            self.days = ValueField(self.form, Field("days", "Days", "multi-choice", [], tuple(("mon", "tue", "wed", "thu", "fri", "sat", "sun"))), block["days"], lambda *_: None)
            self.finish_layout()
            return
        spec = trigger_spec(block)
        options = [(item.key, item.category + " · " + item.title) for item in TRIGGERS]
        options.sort(key=lambda item: item[1])
        self.spec_row, self.selected_spec = combo("Condition", options, spec.key if spec else "", self.spec_changed)
        self.form.add(self.spec_row)
        self.target_group = Adw.PreferencesGroup()
        self.content.insert_child_after(self.target_group, self.form)
        self.build_predicate(spec)
        self.finish_layout()

    def spec_changed(self, *_):
        spec = TRIGGER_BY_ID.get(self.selected_spec())
        if spec:
            self.block = new_trigger(spec.key, self.editor.default_device(), self.editor.default_mode())
            self.build_predicate(spec)

    def build_predicate(self, spec):
        old = self.target_group
        self.target_group = Adw.PreferencesGroup()
        self.content.insert_child_after(self.target_group, old)
        self.content.remove(old)
        self.target = lambda: self.block.get("target", "")
        if self.block.get("path", "").startswith("devices"):
            item, self.target = device_combo(self.editor.devices, self.block.get("target", ""))
            self.target_group.add(item)
            if spec and spec.value.kind == "headset":
                item.connect("notify::selected", lambda *_: self.build_value())
        elif self.block.get("path") == "modes":
            item, self.target = combo("Mode", [(mode["id"], mode["name"]) for mode in self.editor.modes] or [("", "Create a mode first")], self.block.get("target", ""))
            self.target_group.add(item)
        field = spec.value if spec else Field("value", "Value", "text", self.block.get("value", ""))
        if field.kind == "bool":
            operators = ("==", "!=", "is unknown", "is not unknown")
        elif field.kind in ("number", "decimal", "time"):
            operators = ("==", "!=", "<", "<=", ">", ">=", "is unknown", "is not unknown")
        else:
            operators = ("==", "!=", "contains", "not contains", "in", "not in", "is unknown", "is not unknown")
        current = self.block.get("operator", "==")
        self.operator_row, self.operator = combo("Comparison", [(op, OPERATORS[op]) for op in operators], current, self.operator_changed)
        self.target_group.add(self.operator_row)
        self.value_field_spec = field
        self.build_value()

    def operator_changed(self, *_):
        if getattr(self, "value_control", None):
            self.block["value"] = self.value_control.value()
        self.build_value()

    def build_value(self):
        old = self.value_group
        self.value_group = Adw.PreferencesGroup()
        self.content.insert_child_after(self.value_group, old)
        self.content.remove(old)
        self.value_control = None
        if self.operator() in ("is unknown", "is not unknown"):
            return
        value = self.block.get("value")
        field = self.value_field_spec
        if self.operator() in ("in", "not in"):
            value = value if isinstance(value, list) else [value]
            field = replace(field, kind="multi-choice", choices=field.choices or tuple(value))
        elif isinstance(value, list):
            value = value[0] if value else field.default
        applications = self.editor.window.state.get("applications", [])
        options = [(app.get("focus_id", app["id"].removesuffix(".desktop")), app["name"]) for app in applications] if field.kind == "focused-app" else []
        if field.kind == "headset":
            options = self.editor.window.state.get("choices", {}).get(self.target(), {}).get("headset", [])
        self.value_control = ValueField(self.value_group, field, value, lambda *_: None, options)

    def value(self):
        if self.block["kind"] == "schedule":
            block = self.block | {"time": self.time.value(), "days": self.days.value()}
        else:
            spec = TRIGGER_BY_ID.get(self.selected_spec())
            if not spec and self.block["kind"] == "expression":
                return self.block
            if not spec and not self.block.get("path"):
                raise RuleError("Choose a condition")
            block = self.block | {"kind": "predicate", "path": spec.path if spec else self.block["path"],
                                  "target": self.target(), "operator": self.operator(),
                                  "value": self.value_control.value() if self.value_control else None}
        expression_source(block)
        return block


class ConditionsDialog(FormDialog):
    def __init__(self, editor, test, callback):
        self.editor = editor
        self.test = deepcopy(test)
        if self.test["kind"] not in ("all", "any"):
            self.test = {"id": identifier(), "kind": "all", "items": [self.test]}
        super().__init__("Conditions", callback)
        self.tree = box(True, 12)
        self.content.append(self.tree)
        self.finish_layout()
        self.render()

    def render(self):
        while child := self.tree.get_first_child():
            self.tree.remove(child)
        self.render_group(self.test, self.tree)

    def render_group(self, test, parent):
        if test["kind"] == "not":
            parent.append(label("Reverse this result", "heading"))
            self.render_group(test["items"][0], parent)
            return
        group = Adw.PreferencesGroup()
        if test["kind"] not in ("all", "any"):
            parent.append(group)
            self.add_condition_row(test, group, lambda value: self.replace_root(value))
            return
        item, selected = combo("Match", [("all", "All conditions"), ("any", "Any condition")], test["kind"])
        item.connect("notify::selected", lambda *_: test.update(kind=selected()))
        group.add(item)
        parent.append(group)
        for child in test["items"]:
            if child["kind"] in ("all", "any", "not"):
                container = margin(box(True, 8), 8)
                container.add_css_class("condition-group")
                self.render_group(child, container)
                container.append(button("Remove Group", lambda _, child=child: self.remove(test, child)))
                parent.append(container)
            else:
                self.add_condition_row(child, group, lambda value, child=child: self.replace_child(test, child, value), test)
        actions = box(spacing=8)
        actions.append(button("Add Condition", lambda *_: PredicateDialog(self.editor, new_trigger("workload", self.editor.default_device()),
                       lambda value: self.append(test, value)).present(self)))
        actions.append(button("Add Group", lambda *_: self.append(test, {"id": identifier(), "kind": "all", "items": []})))
        parent.append(actions)

    def add_condition_row(self, child, group, replace_child, parent=None):
        item = row(condition_title(child, self.editor.devices, self.editor.modes))
        item.set_activatable(True)
        item.connect("activated", lambda *_: PredicateDialog(self.editor, child, replace_child).present(self))
        if parent:
            item.add_suffix(button("Remove Condition", lambda *_: self.remove(parent, child), icon_name="user-trash-symbolic", css="flat"))
        group.add(item)

    def replace_root(self, value):
        self.test = {"id": identifier(), "kind": "all", "items": [value]}
        self.render()

    def replace_child(self, parent, child, value):
        parent["items"][parent["items"].index(child)] = value
        self.render()

    def append(self, parent, value):
        parent["items"].append(value)
        self.render()

    def remove(self, parent, child):
        parent["items"].remove(child)
        self.render()

    def value(self):
        expression_source(self.test)
        return self.test
