"""Cross-device routines for the Unity desktop session."""

import os
from pathlib import Path

APP_ID = "io.github.MukhilDharan5.UnityAutomationEngine"
ENGINE_PATH = "/" + APP_ID.replace(".", "/") + "/Engine"
ENGINE_INTERFACE = APP_ID + ".Engine1"
APP_NAME = "Unity Automation Engine"
DISPLAY_NAME = "Automation Engine"


def engine_name(demo=False):
    return APP_ID + (".DemoEngine" if demo else ".Engine")


def token_path(demo=False):
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    return runtime / "unity-automation" / ("demo.token" if demo else "engine.token")
