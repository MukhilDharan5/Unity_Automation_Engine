"""Persistent routine definitions, scheduling, mode transitions, and execution."""

import ast
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from time import monotonic
from uuid import uuid4

from .script import Program, RuleError, ScriptResult, parse, truth


LOG = logging.getLogger(__name__)
MAX_RULES = 100
MAX_RUNS = 12
MAX_HISTORY = 100


class Blocked(RuleError):
    """An execution needs data, a connection, or user action to continue."""


def clean(value, limit=200):
    if not isinstance(value, str):
        return ""
    return "".join(char if char.isprintable() else " " for char in value).strip()[:limit]


class Store:
    def __init__(self, path):
        self.path = path
        self.data = {"version": 1, "rules": [], "history": [], "scheduled": {}, "modes": {}, "paused": False}
        if path is not None:
            try:
                if path.stat().st_size > 32 * 1024 * 1024:
                    raise RuleError("Automation data exceeds the size limit")
                data = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return
            if not isinstance(data, dict) or data.get("version") != 1:
                raise RuleError("Unsupported automation data format")
            self.data.update(data)
            if (not isinstance(self.data["rules"], list) or len(self.data["rules"]) > MAX_RULES
                    or not isinstance(self.data["history"], list)
                    or not isinstance(self.data["scheduled"], dict)
                    or not isinstance(self.data["modes"], dict)
                    or type(self.data["paused"]) is not bool):
                raise RuleError("Invalid automation data")

    @classmethod
    def default(cls):
        directory = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        return cls(directory / "unity-automation" / "automations.json")

    def commit(self, **changes):
        updated = {**self.data, **changes}
        if self.path is not None:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".automations-", dir=self.path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump(updated, output, ensure_ascii=True, indent=2)
                    output.write("\n")
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, self.path)
            finally:
                Path(temporary).unlink(missing_ok=True)
        self.data = updated


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    kind: str
    enabled: bool
    script: str
    program: Program

    @classmethod
    def from_record(cls, record):
        if not isinstance(record, dict):
            raise RuleError("Expected an automation record")
        name, identifier, kind = (record.get(key) for key in ("name", "id", "kind"))
        if not isinstance(name, str) or not name.strip() or name.strip() != clean(name, 72):
            raise RuleError("Use a name of 1–72 printable characters")
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", identifier):
            raise RuleError("Invalid automation ID")
        enabled, source = record.get("enabled", False), record.get("script")
        if kind not in ("routine", "mode") or type(enabled) is not bool:
            raise RuleError("Invalid automation kind or enabled state")
        program = parse(source, kind)
        return cls(identifier, name.strip(), kind, enabled and program.trigger != "manual", source, program)

    def record(self):
        return {"id": self.id, "name": self.name, "kind": self.kind,
                "enabled": self.enabled, "script": self.script}

    def trigger_key(self):
        program = self.program
        return self.enabled, program.trigger, program.schedule, ast.dump(program.test) if program.test else None


@dataclass
class Run:
    id: str
    rule: Rule
    reason: str
    started: str
    current: str = "Starting"
    notes: str = ""
    outputs: list = field(default_factory=list)
    task: asyncio.Task | None = None

    def record(self):
        return {"id": self.id, "rule": self.rule.id, "name": self.rule.name, "kind": self.rule.kind,
                "reason": self.reason, "started": self.started, "detail": self.current,
                "status": "running", "outputs": list(self.outputs)}


class Engine:
    def __init__(self, store, execute, changed=lambda: None, now=None):
        self.store, self.execute, self.changed = store, execute, changed
        self.now = now or (lambda: datetime.now().astimezone())
        rules = [Rule.from_record(record) for record in store.data["rules"]]
        self.rules = {rule.id: rule for rule in rules}
        if len(self.rules) != len(rules):
            raise RuleError("Duplicate automation ID")
        self.context = {}
        self.context_status = "Waiting for Unity Context Engine"
        self.devices = {}
        self.unity = {"status": "Looking for Unity", "scopes": [], "client": ""}
        self.modes = {rule.id: store.data["modes"].get(rule.id) is True for rule in rules if rule.kind == "mode"}
        self.matched = {}
        self.last_automatic_start = {}
        self.runs = {}
        self.by_rule = {}
        self.run_locks = {}
        self.history = list(store.data["history"][:MAX_HISTORY])
        self.wake = asyncio.Event()
        self.waiters = {}
        self.observing = False
        self.closing = False
        self.evaluating = False
        self.retry_at = None

    def update_context(self, snapshot, status):
        if self.context != snapshot or self.context_status != status:
            self.context, self.context_status = snapshot, status
            self.devices = snapshot.get("devices", {})
            self.wake_waiters()
            if self.observing and not self.evaluating:
                self.evaluate()
            self.wake.set()
            self.changed()

    def update_unity(self, access):
        if self.unity != access:
            self.unity = access
            self.wake.set()
            self.changed()

    def context_fields(self):
        from .context import CONTEXT_FIELDS
        fields = {"clock", "devices", "applications", "choices", "observer", "sources", "workload"}
        def step_tests(steps):
            for step in steps:
                if step.test is not None:
                    yield step.test
                if step.action and step.action.kind == "headphones":
                    fields.add("idle")
                yield from step_tests(step.then_steps)
                yield from step_tests(step.else_steps)
        for rule in self.rules.values():
            tests = [*step_tests(rule.program.steps), *step_tests(rule.program.leave)]
            if rule.program.test is not None:
                tests.append(rule.program.test)
            for test in tests:
                for node in ast.walk(test):
                    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "context":
                        fields.add(node.attr)
                    elif (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "context"
                          and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)):
                        fields.add(node.slice.value)
        return sorted(fields & CONTEXT_FIELDS)

    def facts(self):
        return {"context": self.context, "devices": self.devices, "modes": self.modes,
                "clock": self.context.get("clock", {})}

    def wake_waiters(self):
        facts = self.facts()
        for future, matches in list(self.waiters.items()):
            if not future.done() and matches(facts) is True:
                future.set_result(None)

    async def wait_until(self, matches, timeout=None):
        if matches(self.facts()) is True:
            return
        future = asyncio.get_running_loop().create_future()
        self.waiters[future] = matches
        try:
            await asyncio.wait_for(future, timeout)
        finally:
            self.waiters.pop(future, None)

    def state(self):
        # The UI needs summaries and capability reasons. Raw snapshots stay in the engine.
        focus = self.context.get("focus") or {}
        sources = self.context.get("sources", {})
        devices = []
        for device in self.devices.values():
            state = device.get("state", {})
            devices.append({key: device[key] for key in ("id", "name", "connected", "capabilities")} | {
                "battery": state.get("battery", {}), "transport": state.get("transport", {}).get("kind", ""),
            })
        return {
            "rules": [rule.record() | {"trigger": rule.program.trigger} for rule in self.rules.values()],
            "modes": dict(self.modes), "runs": [run.record() for run in self.runs.values()],
            "history": self.history, "paused": self.store.data["paused"],
            "context": {"status": self.context_status, "available": bool(self.context),
                        "activity": self.context.get("activity", []), "app": clean(focus.get("app")),
                        "workload": clean(self.context.get("workload")),
                        "sources": {name: source.get("status", "") for name, source in sources.items()}},
            "unity": self.unity, "devices": devices,
            "choices": self.context.get("choices", {}), "applications": self.context.get("applications", []),
            "observer": self.context.get("observer", {}),
        }

    def get(self, identifier, kind=None):
        rule = self.rules.get(identifier)
        if rule is None or (kind is not None and rule.kind != kind):
            raise RuleError("Automation was removed")
        return rule

    def save(self, record):
        if not isinstance(record, dict):
            raise RuleError("Expected an automation record")
        identifier = record.get("id")
        if not isinstance(identifier, str):
            raise RuleError("Invalid automation ID")
        if not identifier:
            if len(self.rules) >= MAX_RULES:
                raise RuleError("Up to 100 automations can be saved")
            name = record.get("name", "")
            base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] if isinstance(name, str) else ""
            identifier = base or "automation"
            while identifier in self.rules:
                identifier = f"{base or 'automation'}-{uuid4().hex[:8]}"
        else:
            old = self.get(identifier)
            if old.kind != record.get("kind"):
                raise RuleError("The automation type cannot be changed")
            if old.kind == "mode" and (self.modes[identifier] or identifier in self.by_rule):
                raise RuleError("Turn off the mode and let its actions finish before editing it")
        rule = Rule.from_record(record | {"id": identifier})
        self.replace(rule)
        if rule.kind == "mode":
            self.modes.setdefault(identifier, False)
        self.wake.set()
        self.changed()
        return identifier

    def replace(self, rule):
        previous = self.rules.get(rule.id)
        rules = self.rules | {rule.id: rule}
        self.store.commit(rules=[entry.record() for entry in rules.values()])
        self.rules = rules
        if previous and previous.trigger_key() != rule.trigger_key():
            self.matched.pop(rule.id, None)
            self.last_automatic_start.pop(rule.id, None)
        if previous and (previous.enabled and not rule.enabled or previous.script != rule.script):
            if run := self.by_rule.get(rule.id):
                self.cancel(run.id)

    def enable(self, identifier, enabled):
        rule = self.get(identifier, "routine")
        if enabled and rule.program.trigger == "manual":
            raise RuleError("Choose an automatic trigger in the editor first")
        if rule.enabled != enabled:
            self.replace(Rule(rule.id, rule.name, rule.kind, enabled, rule.script, rule.program))
            self.wake.set()
            self.changed()

    def delete(self, identifier):
        rule = self.get(identifier)
        if rule.kind == "mode" and (self.modes[identifier] or identifier in self.by_rule):
            raise RuleError("Turn off the mode and let its actions finish before removing it")
        self.store.commit(rules=[entry.record() for entry in self.rules.values() if entry.id != identifier],
                          modes={key: active for key, active in self.modes.items() if key != identifier},
                          scheduled={key: day for key, day in self.store.data["scheduled"].items() if key != identifier})
        del self.rules[identifier]
        self.modes.pop(identifier, None)
        self.matched.pop(identifier, None)
        self.last_automatic_start.pop(identifier, None)
        if run := self.by_rule.get(identifier):
            self.cancel(run.id)
        self.wake.set()
        self.changed()

    def pause(self, paused):
        if self.store.data["paused"] != paused:
            self.store.commit(paused=paused)
            self.wake_waiters()
            self.wake.set()
            self.changed()

    def run(self, identifier):
        rule = self.get(identifier, "routine")
        return self.start(rule, rule.program.steps, "Manual")

    def set_mode(self, identifier, active, reason="Manual"):
        rule = self.get(identifier, "mode")
        if self.modes[identifier] != active:
            steps = rule.program.steps if active else rule.program.leave
            modes = self.modes | {identifier: active}
            self.start(rule, steps, f"{reason} · {'Enter' if active else 'Leave'}", replacing=True,
                       changes={"modes": modes})
            self.modes = modes
            self.wake_waiters()
            self.wake.set()
            self.changed()

    def start(self, rule, steps, reason, *, replacing=False, changes=None):
        previous = self.by_rule.get(rule.id)
        if self.closing or (previous is None and len(self.runs) >= MAX_RUNS):
            raise RuleError("Wait for another automation to finish")
        if previous and not replacing:
            raise RuleError("This automation is already running")
        run = Run(uuid4().hex, rule, reason, self.now().isoformat(timespec="seconds"))
        if changes:
            self.store.commit(**changes)
        if previous and not previous.task.cancelling():
            previous.task.cancel()
        lock = self.run_locks.setdefault(rule.id, asyncio.Lock())
        run.task = asyncio.create_task(self.drive(run, steps, lock))
        self.runs[run.id] = self.by_rule[rule.id] = run
        run.task.add_done_callback(lambda task: self.finished(run, task))
        self.changed()
        return run.id

    def cancel(self, run_id):
        run = self.runs.get(run_id)
        if run is None:
            raise RuleError("This run has already finished")
        if not run.task.cancelling():
            run.task.cancel()
            run.current = "Stopping"
            self.changed()

    def finished(self, run, task):
        record = run.record()
        try:
            task.result()
            record.update(status="unconfirmed" if run.notes else "completed",
                          detail=run.notes or "Finished all steps")
        except asyncio.CancelledError:
            record.update(status="cancelled", detail="Stopped before the remaining steps")
        except Blocked as error:
            record.update(status="blocked", detail=clean(str(error)))
        except RuleError as error:
            record.update(status="failed", detail=clean(str(error)))
        except Exception:
            LOG.exception("Unexpected automation failure")
            record.update(status="failed", detail="Unexpected engine error")
        self.runs.pop(run.id, None)
        if self.by_rule.get(run.rule.id) is run:
            del self.by_rule[run.rule.id]
        if not any(active.rule.id == run.rule.id for active in self.runs.values()):
            self.run_locks.pop(run.rule.id, None)
        self.history = [record, *self.history[:MAX_HISTORY - 1]]
        try:
            self.store.commit(history=self.history)
        except OSError:
            LOG.exception("Could not save automation activity")
        self.wake.set()
        self.changed()

    async def drive(self, run, steps, lock):
        try:
            async with lock, asyncio.timeout(86_400):
                await self.steps(run, steps)
        except TimeoutError:
            raise RuleError("Run exceeded 24 hours") from None

    async def steps(self, run, steps):
        for step in steps:
            if step.kind == "if":
                match = truth(step.test, self.facts())
                if match is None:
                    raise Blocked(f"Line {step.line} · Condition data is unavailable")
                await self.steps(run, step.then_steps if match else step.else_steps)
                continue
            if step.kind == "do":
                run.current = f"Line {step.line} · {step.action.label}"
                self.changed()
                result = await self.execute(step.action)
                if isinstance(result, ScriptResult):
                    output = asdict(result) | {"line": step.line, "target": step.action.label}
                    for stream in ("stdout", "stderr"):
                        output[stream] = "".join(char for char in output[stream] if char.isprintable() or char in "\n\t")[:8192]
                    while len(json.dumps(output)) > 60_000:
                        output["stdout"], output["stderr"] = output["stdout"][:len(output["stdout"]) // 2], output["stderr"][:len(output["stderr"]) // 2]
                        output["truncated"] = True
                    # Bound saved output to the most recent four script steps.
                    run.outputs = [*run.outputs[-3:], output]
                    while len(json.dumps(run.outputs)) > 65_536:
                        run.outputs.pop(0)
                    if result.timed_out:
                        raise RuleError(f"Line {step.line} · Shell script timed out")
                    if result.exit_code != 0:
                        raise RuleError(f"Line {step.line} · Shell script exited with code {result.exit_code}")
                elif result:
                    run.notes = clean(result)
                continue
            run.current = f"Line {step.line} · {'Waiting for condition' if step.kind == 'until' else 'Waiting'}"
            self.changed()
            if step.kind == "wait":
                await asyncio.sleep(step.seconds)
            else:
                try:
                    await self.wait_until(lambda facts: truth(step.test, facts), step.seconds)
                except TimeoutError:
                    raise Blocked(f"Line {step.line} · Condition did not become true before the timeout") from None

    def evaluate(self):
        self.retry_at = None
        if self.store.data["paused"] or self.closing:
            return
        self.evaluating = True
        try:
            self.evaluate_rules()
        finally:
            self.evaluating = False

    def evaluate_rules(self):
        facts = self.facts()
        elapsed = monotonic()
        for rule in self.rules.values():
            if not rule.enabled:
                continue
            program = rule.program
            if program.trigger == "condition":
                current = truth(program.test, facts)
                if current is None or current is self.matched.get(rule.id):
                    continue
                retry = self.last_automatic_start.get(rule.id, -2) + 2
                if current and elapsed < retry:
                    self.retry_at = retry if self.retry_at is None else min(self.retry_at, retry)
                    continue
                try:
                    if rule.kind == "mode":
                        self.set_mode(rule.id, current, "Condition")
                    elif current and rule.id not in self.by_rule:
                        self.start(rule, program.steps, "Condition")
                except RuleError:
                    continue
                except OSError:
                    LOG.exception("Could not save mode %s", rule.id)
                    continue
                if current:
                    self.last_automatic_start[rule.id] = elapsed
                self.matched[rule.id] = current
            elif program.trigger == "schedule":
                clock = facts["clock"]
                if (clock.get("time") == program.schedule.time and clock.get("day") in program.schedule.days
                        and isinstance(clock.get("date"), str)
                        and self.store.data["scheduled"].get(rule.id) != clock["date"]
                        and rule.id not in self.by_rule):
                    try:
                        scheduled = self.store.data["scheduled"] | {rule.id: clock["date"]}
                        self.start(rule, program.steps, "Schedule", changes={"scheduled": scheduled})
                    except RuleError:
                        continue
                    except OSError:
                        LOG.exception("Could not record schedule for %s", rule.id)

    async def watch(self):
        self.observing = True
        try:
            while True:
                self.wake.clear()
                self.evaluate()
                if self.retry_at is None:
                    await self.wake.wait()
                else:
                    try:
                        await asyncio.wait_for(self.wake.wait(), max(.001, self.retry_at - monotonic()))
                    except TimeoutError:
                        pass
                # Bound feedback from modes that read each other's state.
                await asyncio.sleep(.15)
        finally:
            self.observing = False

    async def close(self):
        self.closing = True
        tasks = [run.task for run in self.runs.values()]
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
