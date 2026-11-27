"""Run inside a private D-Bus/display with temporary XDG directories."""

import os
from pathlib import Path
import sys
import traceback

from unity_automation.app import Application
from unity_automation.scripts.host import ScriptWindow
from gi.repository import Gdk, GLib, Graphene, Gtk

app = Application(True)
failures = []
stage = 0
waits = 0
window = None
library = None
script = None


def tick():
    global stage, waits, window, library, script
    waits += 1
    try:
        if stage == 0:
            window = app.get_active_window()
            if window is None:
                assert waits < 100
                return True
            Gtk.Settings.get_default().set_property('gtk-enable-animations', False)
            window.navigate('scripts')
            window.open_scripts()
            library = next(w for w in app.get_windows() if isinstance(w, ScriptWindow))
            script = library.controller.store.create('Smoke script', 'python', 'print("hello")\n')
            library.show_script(script)
            library.schedule_combo.set_selected(1)
            library.login_delay_spin.set_value(2)
            library.login_delay_unit.set_selected(1)
            library.before_tasks.add_task('wait')
            library.before_tasks.add_task('command')
            library.before_tasks.tasks[1]['argv'] = ['echo', 'ready']
            library.before_tasks.render()
            library.before_tasks.move(1, -1)
            library.after_tasks.add_task('launch')
            library.after_tasks.tasks[0]['app'] = 'org.gnome.Calendar.desktop'
            library.after_tasks.render()
            assert library.detail_dirty
            library._save_schedule(None)
            stage = 1
        elif stage == 1:
            if library.controller.pending:
                assert waits < 100
                return True
            saved = library.controller.store.get(script.id)
            assert saved.login_delay == 120
            assert saved.before_tasks[0]['kind'] == 'command'
            assert saved.after_tasks[0]['kind'] == 'launch'
            assert not library.detail_dirty
            scroller = library.detail_page.get_child().get_content()
            adjustment = scroller.get_vadjustment()
            adjustment.set_value(min(700, adjustment.get_upper() - adjustment.get_page_size()))
            stage = 2
            return True
        elif stage == 2:
            folder = os.environ.get('UNITY_AUTOMATION_CAPTURE_DIR')
            if folder:
                widget = library.get_content()
                snapshot = Gtk.Snapshot.new()
                background = Gdk.RGBA()
                background.parse('#fafafa')
                snapshot.append_color(background, Graphene.Rect().init(0, 0, widget.get_width(), widget.get_height()))
                widget.get_parent().snapshot_child(widget, snapshot)
                node = snapshot.to_node()
                if node is None:
                    library.queue_draw()
                    assert waits < 80, 'Script settings did not produce a drawable frame'
                    return True
                texture = library.get_renderer().render_texture(node, None)
                texture.save_to_png(str(Path(folder) / 'script-tasks.png'))
            library.before_tasks.remove_task(0)
            library._reset_schedule()
            assert len(library.before_tasks.tasks) == 2
            assert not library.detail_dirty
            library.login_delay_unit.set_selected(0)
            library.login_delay_spin.set_value(15)
            assert library.detail_dirty
            library.close()
            assert library.schedule_prompt is not None
            def descendants(widget):
                yield widget
                child = widget.get_first_child()
                while child:
                    yield from descendants(child)
                    child = child.get_next_sibling()
            discard = next(w for w in descendants(library.schedule_prompt) if isinstance(w, Gtk.Button) and w.get_label() == 'Discard Changes')
            discard.emit('clicked')
            stage = 3
        elif stage == 3:
            if library in app.get_windows():
                assert waits < 50, 'Script window did not close after discarding settings'
                return True
            assert not library.controller.monitors
            assert library.controller.closed
            assert library.theme_handler is None
            # Reopening creates a fresh controller and leaves routine navigation usable.
            window.open_scripts()
            again = next(w for w in app.get_windows() if isinstance(w, ScriptWindow))
            assert again is not library
            again.close()
            window.navigate('routines')
            print('Verified Unity Scripts navigation, window actions, delay units, ordered tasks, save/reset, dirty close guard, cleanup, and reopening.', flush=True)
            stage = 4
            app.quit()
            return False
        return True
    except Exception as error:
        failures.append(error)
        traceback.print_exc()
        app.quit()
        return False

GLib.timeout_add(120, tick)
app.run([])
raise SystemExit(1 if failures or stage != 4 else 0)
