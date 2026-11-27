# Scripts in Unity Automation Engine

Open **Scripts → Open Library**. This workspace contains SimpleScheduler's complete library and editor inside the Unity application. It keeps its own navigation and unsaved-change protection. The main Unity window remains available for routines, modes, devices, and activity.

## Library and editor

- Discover readable shell, Python, JavaScript, Ruby, Perl, and extensionless shebang scripts. Configure discovery folders, filesystem watching, and the periodic fallback scan in Preferences. Dependency folders, virtual filesystems, and symlink loops are skipped. Discovery never executes or enables a file.
- Browse personal, system, kernel, OS, and application/project groups. Override a script's group or create a folder-backed application group.
- Create or edit with GtkSourceView syntax highlighting, templates, line numbers, find, save shortcuts, external-change detection, and unsaved draft protection. Imported files remain at their original paths. Duplication preserves interpreter-specific extensions.
- Import multiple files or drop them on the library. Search across names, paths, languages, and groups. Filter by status and sort by name, date, last run, or favorites. Discovered and missing scripts have separate visibility settings.
- Star Favorites, pin Quick Scripts, enable/disable, run/stop, reveal a file, or remove its library entry. Removal preserves the file and can be undone with its identity, settings, flags, and history.
- See live combined stdout/stderr, duration, exit status, and history. Copy or export output. Logs are capped at 2 MiB per run. A file lock prevents the same script from running concurrently across the UI, systemd, and routines.

The original shortcuts remain available in the script window, including Ctrl+N (new), Ctrl+O (import), Ctrl+E (edit), Ctrl+D (duplicate), Ctrl+Enter (run/stop), Ctrl+R (discover), and Ctrl+, (preferences). In the editor, Ctrl+S saves, Ctrl+F finds, and Ctrl+W closes with draft protection.

## Schedules and login delays

In **Script Details**, choose the schedule, configure its values, and press **Save Settings**. Enable the script to permit execution.

| Schedule | Behavior |
| --- | --- |
| Manual | Run from the library or a Unity routine. |
| When I log in | Run when `graphical-session.target` starts. Set **Delay after login** and choose **Seconds** or **Minutes**. Zero starts immediately; the maximum delay is seven days. |
| At system startup | Run with the user manager's `default.target`. Requires enabling background startup in Preferences. |
| Every hour | Start of each local hour. |
| Every day | Chosen local time. |
| Every week | Monday at the chosen local time. |
| At an interval | First run after the chosen interval, then repeat every 1–10080 minutes. |

A delayed login uses a session-owned timer. Saving or enabling the schedule arms it for the next login and does not run it immediately. The delay does not hold up desktop startup and resets for the next graphical session. Closing Unity does not remove schedules. Disabling a script removes future triggers; use Stop to cancel a current run.

Calendar timers catch up missed runs when the user manager next starts and do not wake a suspended machine. Background startup enables user lingering through an explicit Preferences action; scripts still run as the regular user. Scheduled scripts use systemd independently of Unity's pause control for routine/mode triggers.

## Before and after tasks

Script Details has **Before the script** and **After the script** sections. Use **+** to add any of these tasks, then use the arrows to reorder them or the trash button to remove one:

| Task | Options |
| --- | --- |
| Open app | Choose an installed desktop application. |
| Close app | Choose an application to quit. Unity uses a supported GTK quit action, a Flatpak stop, or SIGTERM to the selected app's user-owned process/scope. Apps may prompt to save work. Unsupported launchers report an error; they can use their own quit command. |
| Wait | Seconds, including fractional values, up to 24 hours. |
| Run command | Program plus arguments. Quote paths containing spaces. Commands run directly; shell operators such as `|` and `>` are literal unless you explicitly run a shell. |

Tasks run in order in the script's containing directory. A failed before-task skips the main script. After-tasks run after success or failure, including a failed before-task, and attempt the remaining cleanup tasks even if one fails. A failed script retains its exit code; a failed after-task makes an otherwise successful run fail. Stop cancels the current process group or wait and skips remaining tasks. All phases appear in the same output log. Each section supports up to 32 tasks.

For example: close a media app, wait two seconds, run a backup script, then reopen the app. These settings apply to manual, scheduled, and routine-triggered executions.

## Use scripts in visual routines

Add **Actions → Desktop → Run a library script**. Select a saved script and enable it in the library. Unity waits for the script and its tasks before starting the next routine block. Failures stop the routine and point to the script's output in Run History. Cancelling the routine stops the script runner and its active child process group. **Open an application** and **Close an application** are also available as standalone routine blocks; their app pickers work without Context Engine.

The stored action format is `do script {"id":"32_CHARACTER_LIBRARY_ID"}`. The ID identifies an existing library entry; it does not contain inline code.

## Import an existing SimpleScheduler library

Use **Scripts → Import Library** before adding personal scripts in Unity. Automatically discovered entries do not prevent import. Close the script library first and stop any scripts running in SimpleScheduler. The importer reads `$SIMPLESCHEDULER_DATA_DIR`, or `$XDG_DATA_HOME/simplescheduler` (normally `~/.local/share/simplescheduler`).

The import preserves script IDs, enabled state, schedules, favorites, quick pins, group assignments, preferences, ignored paths, and run history. Managed files and logs are copied into Unity; imported external files retain their paths. The original files and database are retained. Calendar timer timestamps retain missed-run catch-up behavior. Existing SimpleScheduler triggers are disabled before equivalent Unity schedules are installed, preventing duplicate scheduled runs. If installing a schedule fails, the target library and original enablement are restored. An already imported library or a target with personal scripts is left intact.

Unity stores the script library under `$XDG_DATA_HOME/unity-automation/scripts/`:

```text
library.db       Script settings, library, groups, and run history
scripts/         Managed scripts created in Unity
logs/            Per-run output and execution locks
```

`UNITY_AUTOMATION_SCRIPTS_DIR=/some/folder` selects an isolated library. Unity's routines remain in `unity-automation/automations.json`. Script services/timers use `unity-automation-script-<id>` under `$XDG_CONFIG_HOME/systemd/user`. The migrated library/editor originates from SimpleScheduler and is distributed under GPL-3.0-or-later; see `LICENSE`.
