"""Native ordered before/after task controls for script details."""

from copy import deepcopy
import shlex

from gi.repository import Adw, Gio, Gtk

from .tasks import validate_tasks
from .widgets import button, clear


class TaskList(Adw.PreferencesGroup):
    def __init__(self, title, description, tasks, changed):
        super().__init__(title=title, description=description)
        self.tasks = deepcopy(tasks)
        self.changed = changed
        self.rows = []
        menu = Gtk.MenuButton(icon_name='list-add-symbolic', tooltip_text='Add task')
        popover = Gtk.Popover()
        choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for kind, name in [('launch', 'Open app'), ('close', 'Close app'), ('wait', 'Wait'), ('command', 'Run command')]:
            def add(_, kind=kind):
                popover.popdown()
                self.add_task(kind)
            choices.append(button(text=name, css='flat', clicked=add))
        popover.set_child(choices)
        menu.set_popover(popover)
        self.set_header_suffix(menu)
        self.applications = sorted([(app.get_id(), app.get_display_name()) for app in Gio.AppInfo.get_all()
                                    if app.get_id() and app.get_id().endswith('.desktop') and app.should_show()],
                                   key=lambda pair: pair[1].casefold())
        self.render()

    def value(self):
        validate_tasks(self.tasks)
        return deepcopy(self.tasks)

    def add_task(self, kind):
        if len(self.tasks) >= 32:
            return
        self.tasks.append({'kind': kind, **({'seconds': 5} if kind == 'wait' else {'argv': []} if kind == 'command' else {'app': ''})})
        self.render()
        self.changed()

    def move(self, index, delta):
        other = index + delta
        if 0 <= other < len(self.tasks):
            self.tasks[index], self.tasks[other] = self.tasks[other], self.tasks[index]
            self.render()
            self.changed()

    def remove_task(self, index):
        self.tasks.pop(index)
        self.render()
        self.changed()

    def render(self):
        for item in self.rows:
            self.remove(item)
        self.rows = []
        for index, task in enumerate(self.tasks):
            kind = task['kind']
            titles = {'launch': 'Open app', 'close': 'Close app', 'wait': 'Wait', 'command': 'Run command'}
            item = Adw.ExpanderRow(title=f'{index + 1}. {titles[kind]}', expanded=True)
            for delta, icon, name in [(-1, 'go-up-symbolic', 'Move up'), (1, 'go-down-symbolic', 'Move down')]:
                control = button(icon=icon, tooltip=name, css='flat', clicked=lambda _, i=index, d=delta: self.move(i, d))
                control.set_sensitive(0 <= index + delta < len(self.tasks))
                item.add_suffix(control)
            item.add_suffix(button(icon='edit-delete-symbolic', tooltip='Remove task', css='flat',
                                   clicked=lambda _, i=index: self.remove_task(i)))
            def update(key, value, task=task):
                task[key] = value
                self.changed()
            if kind in ('launch', 'close'):
                pairs = [('', 'Choose an application'), *self.applications]
                if task['app'] and task['app'] not in [pair[0] for pair in pairs]:
                    pairs.append((task['app'], task['app']))
                app_ids = [pair[0] for pair in pairs]
                selector = Adw.ComboRow(title='Application', model=Gtk.StringList.new([pair[1] for pair in pairs]), selected=app_ids.index(task['app']))
                selector.connect('notify::selected', lambda row, _, ids=app_ids, update=update: update('app', ids[row.get_selected()]))
                item.add_row(selector)
                if kind == 'close':
                    item.set_subtitle('Requests quit or sends SIGTERM. Apps may prompt to save work.')
            elif kind == 'wait':
                delay = Adw.SpinRow(title='Seconds', digits=3,
                                    adjustment=Gtk.Adjustment(value=task['seconds'], lower=.001, upper=86400, step_increment=1, page_increment=60))
                delay.connect('notify::value', lambda row, _, update=update: update('seconds', row.get_value()))
                item.add_row(delay)
            else:
                entry = Adw.EntryRow(title='Program and arguments', text=shlex.join(task['argv']))
                def command_changed(row, update=update):
                    try:
                        argv = shlex.split(row.get_text())
                    except ValueError:
                        argv = []
                    update('argv', argv)
                entry.connect('changed', command_changed)
                item.add_row(entry)
                item.set_subtitle('Runs directly. Use quotes for paths with spaces; shell operators are literal.')
            self.add(item)
            self.rows.append(item)
