"""The complete script workspace, owned by the Unity application."""

from pathlib import Path
import tempfile

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .controller import Controller
from .core import Store
from .window import MainWindow


class ScriptWindow(MainWindow):
    script_workspace = True

    def __init__(self, application, demo=False):
        self.demo_directory = tempfile.TemporaryDirectory(prefix='unity-script-demo-') if demo else None
        store = Store(Path(self.demo_directory.name)) if demo else Store()
        if demo:
            store.set_setting('roots', [str(store.scripts_dir)])
            store.set_setting('auto_discover', False)
        appearance = min(max(store.get_setting('appearance', 0), 0), 2)
        Adw.StyleManager.get_default().set_color_scheme(
            [Adw.ColorScheme.DEFAULT, Adw.ColorScheme.FORCE_LIGHT, Adw.ColorScheme.FORCE_DARK][appearance])
        controller = Controller(store)
        if demo:
            # Demo edits and schedule saves never touch real systemd units.
            from .scheduler import Scheduler
            controller.scheduler = Scheduler(store, store.directory / 'units', run=lambda _: 'yes')
            controller.run = lambda script: controller.emit('message', 'Script run simulated in Demo Mode.')
        super().__init__(application, controller)
        self.set_title('Scripts · Unity Automation Engine')
        self.set_default_size(store.get_setting('window_width', 1160), store.get_setting('window_height', 800))
        style = Gtk.CssProvider()
        style.load_from_path(str(Path(__file__).with_name('style.css')))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.css_provider = style
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(Path(__file__).resolve().parent.parent / 'icons'))
        actions = {
            'new': self.new_script, 'new-group': self.new_group, 'import': self.import_script,
            'preferences': self.show_preferences, 'refresh': controller.scan,
            'search': lambda: self._return_to_library(then=self.search.grab_focus),
            'remove-script': self.remove_script, 'reveal-script': self.reveal_script,
            'edit': self.edit_script, 'duplicate': self.duplicate_script, 'copy-path': self.copy_path,
            'last-output': self.show_latest_output, 'run': self.run_current,
            'back': self._return_to_library, 'shortcuts': self.shortcuts, 'about': self.about,
        }
        for name, callback in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda _, parameter, callback=callback: callback())
            self.add_action(action)
        action = Gio.SimpleAction.new('script', GLib.VariantType.new('(ss)'))
        action.connect('activate', lambda _, parameter: self.script_action(*parameter.unpack()))
        self.add_action(action)
        for name, shortcut in {'new':'<Control>n', 'import':'<Control>o', 'preferences':'<Control>comma',
                               'refresh':'<Control>r', 'search':'<Control>f', 'shortcuts':'<Control>question',
                               'edit':'<Control>e', 'duplicate':'<Control>d', 'run':'<Control>Return', 'back':'<Alt>Left'}.items():
            application.set_accels_for_action('win.' + name, [shortcut])

    def about(self):
        dialog = Adw.AboutDialog(application_name='Unity Automation Engine',
                                comments='Scripts workspace, migrated from SimpleScheduler.', license_type=Gtk.License.GPL_3_0)
        dialog.add_credit_section('SimpleScheduler', ['SimpleScheduler Contributors'])
        dialog.present(self)

    def shortcuts(self):
        dialog = Adw.AlertDialog(heading='Script Shortcuts', body='New: Ctrl+N\nImport: Ctrl+O\nSearch: Ctrl+F\nEdit: Ctrl+E\nDuplicate: Ctrl+D\nRun/stop: Ctrl+Enter\nDiscover: Ctrl+R\nPreferences: Ctrl+,\nBack: Alt+Left\n\nEditor: Ctrl+S saves, Ctrl+F finds, Ctrl+W closes.')
        dialog.add_response('close', 'Close')
        dialog.present(self)

    def cleanup(self):
        if self.theme_handler:
            Adw.StyleManager.get_default().disconnect(self.theme_handler)
            self.theme_handler = None
        self.controller.close()
        Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), self.css_provider)
        if self.demo_directory:
            self.demo_directory.cleanup()
            self.demo_directory = None

    def _close(self, window):
        blocked = super()._close(window)
        if not blocked:
            self.cleanup()
        return blocked
