"""Run the Libadwaita application or the background service."""

import argparse
import os

from . import APP_NAME


def main():
    parser = argparse.ArgumentParser(description="Create and run Unity cross-device automations")
    parser.add_argument("command", nargs="?", choices=("app", "daemon"), default="app")
    parser.add_argument("--demo", action="store_true", help="use simulated devices and discard demo changes on exit")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error(f"Run {APP_NAME} in your regular desktop user session")
    if args.command == "daemon":
        from .service import run_daemon
        return run_daemon(args.demo)
    try:
        from .app import run_app
    except (ImportError, ValueError) as error:
        parser.error(f"The app requires Python GI, GTK 4, and Libadwaita 1.5 or newer. {error}")
    return run_app(args.demo)


if __name__ == "__main__":
    raise SystemExit(main())
