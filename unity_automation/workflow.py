"""Editable workflow blocks compiled through the existing routine language."""

import ast
from copy import deepcopy
import json
import re
from uuid import uuid4

from .catalog import ACTIONS, ACTION_BY_ID, TRIGGER_BY_ID
from .script import Action, DAYS, DEVICE_ID, RuleError, condition, parse, validate_shell


OPERATORS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
             ast.In: "in", ast.NotIn: "not in", ast.Is: "is unknown", ast.IsNot: "is not unknown"}
COMPARISONS = {value: key for key, value in OPERATORS.items()}


def identifier():
    return uuid4().hex


def get_value(data, key, default=None):
    value = data
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    return value


def set_value(data, key, value):
    parts = key.split(".")
    node = data
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    if value is None:
        node.pop(parts[-1], None)
        # Empty optional envelopes must be omitted together.
        for index in range(len(parts) - 1, 0, -1):
            parent = data
            for part in parts[:index - 1]:
                parent = parent[part]
            child = parent.get(parts[index - 1])
            if child == {} and parts[index - 1] != "args":
                del parent[parts[index - 1]]
    else:
        node[parts[-1]] = value


def path_expression(path, target=""):
    parts = path.split(".")
    node = ast.Name(id=parts[0], ctx=ast.Load())
    if parts[0] in ("devices", "modes"):
        node = ast.Subscript(value=node, slice=ast.Constant(value=target), ctx=ast.Load())
    for part in parts[1:]:
        node = ast.Attribute(value=node, attr=part, ctx=ast.Load())
    return node


def read_path(node):
    if isinstance(node, ast.Name) and node.id in {"context", "devices", "clock", "modes"}:
        return node.id, ""
    if isinstance(node, ast.Attribute):
        parent = read_path(node.value)
        if parent:
            return parent[0] + "." + node.attr, parent[1]
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
        if isinstance(node.value, ast.Name) and node.value.id in ("devices", "modes"):
            return node.value.id, node.slice.value
        parent = read_path(node.value)
        if parent and node.slice.value.isidentifier() and not node.slice.value.startswith("_"):
            return parent[0] + "." + node.slice.value, parent[1]
    return None


def literal(node):
    if isinstance(node, ast.Name) and node.id in ("true", "false", "unknown"):
        return {"true": True, "false": False, "unknown": None}[node.id]
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        raise RuleError("This condition uses a compound value") from None


def from_expression(node):
    if isinstance(node, ast.BoolOp):
        return {"id": identifier(), "kind": "all" if isinstance(node.op, ast.And) else "any",
                "items": [from_expression(item) for item in node.values]}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return {"id": identifier(), "kind": "not", "items": [from_expression(node.operand)]}
    path = read_path(node)
    if path:
        return {"id": identifier(), "kind": "predicate", "path": path[0], "target": path[1], "operator": "==", "value": True}
    if isinstance(node, ast.Compare):
        left, op, right = node.left, node.ops[0], node.comparators[0]
        path = read_path(left)
        if path:
            try:
                value = literal(right)
                return {"id": identifier(), "kind": "predicate", "path": path[0], "target": path[1], "operator": OPERATORS[type(op)], "value": value}
            except RuleError:
                pass
        path = read_path(right)
        if path and isinstance(op, (ast.In, ast.NotIn)):
            try:
                return {"id": identifier(), "kind": "predicate", "path": path[0], "target": path[1],
                        "operator": "contains" if isinstance(op, ast.In) else "not contains", "value": literal(left)}
            except RuleError:
                pass
    # Keep every previously supported condition executable while editing other blocks.
    return {"id": identifier(), "kind": "expression", "expression": deepcopy(node)}


def value_expression(value):
    if value is None or type(value) is bool:
        return ast.Name(id="unknown" if value is None else str(value).lower(), ctx=ast.Load())
    if isinstance(value, (list, tuple)):
        container = ast.Tuple if isinstance(value, tuple) else ast.List
        return container(elts=[ast.Constant(value=item) for item in value], ctx=ast.Load())
    return ast.Constant(value=value)


def expression(block):
    kind = block["kind"]
    if kind in ("all", "any"):
        values = [expression(item) for item in block["items"]]
        if not values:
            raise RuleError("Add at least one condition")
        return values[0] if len(values) == 1 else ast.BoolOp(op=ast.And() if kind == "all" else ast.Or(), values=values)
    if kind == "not":
        return ast.UnaryOp(op=ast.Not(), operand=expression(block["items"][0]))
    if kind == "expression":
        return deepcopy(block["expression"])
    if kind == "schedule":
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", block["time"]):
            raise RuleError("Choose a valid time")
        if not block["days"] or set(block["days"]) - set(DAYS):
            raise RuleError("Choose at least one day")
        return condition(f'clock.time == {json.dumps(block["time"])} and clock.day in {json.dumps(block["days"])}')
    target, path, operator = block.get("target", ""), block["path"], block["operator"]
    if path.startswith("devices") and not target:
        raise RuleError("Choose a paired device for the condition")
    if path == "modes" and not target:
        raise RuleError("Choose a mode for the condition")
    left, right = path_expression(path, target), value_expression(block["value"])
    if operator in ("contains", "not contains"):
        return ast.Compare(left=right, ops=[ast.In() if operator == "contains" else ast.NotIn()], comparators=[left])
    if operator in ("is unknown", "is not unknown"):
        right = ast.Name(id="unknown", ctx=ast.Load())
    return ast.Compare(left=left, ops=[COMPARISONS[operator]()], comparators=[right])


def expression_source(block):
    return ast.unparse(ast.fix_missing_locations(expression(block)))


def new_trigger(key, target="", mode=""):
    if key == "schedule":
        return {"id": identifier(), "kind": "schedule", "time": "09:00", "days": list(DAYS)}
    spec = TRIGGER_BY_ID[key]
    return {"id": identifier(), "kind": "predicate", "path": spec.path,
            "target": mode if spec.path == "modes" else target if spec.targeted else "",
            "operator": spec.operator, "value": deepcopy(spec.value.default)}


def action_matches(spec, action):
    if (spec.kind, spec.feature, spec.command) != (action.kind, action.feature, action.command):
        return False
    return all(isinstance(value, dict) and isinstance(action.payload.get(key), dict) or action.payload.get(key) == value
               for key, value in spec.fixed.items())


def action_spec(action):
    return next((spec for spec in ACTIONS if action_matches(spec, action)), None)


def new_step(key, target=""):
    if key == "wait":
        return {"id": identifier(), "kind": "wait", "seconds": 5.0}
    if key in ("if", "until"):
        block = {"id": identifier(), "kind": key, "test": new_trigger("compiling", target)}
        if key == "if":
            block.update(then=[], otherwise=[])
        else:
            block["seconds"] = 30.0
        return block
    spec = ACTION_BY_ID[key]
    payload = deepcopy(spec.fixed)
    for item in spec.fields:
        if item.optional:
            continue
        value = "auto" if item.kind == "request-id" else deepcopy(item.default)
        set_value(payload, item.key, value)
    return {"id": identifier(), "kind": "action", "action": Action(spec.kind, payload, target if spec.kind in ("unity", "headphones") else "", spec.feature, spec.command)}


def from_steps(steps):
    result = []
    for step in steps:
        block = {"id": identifier(), "kind": "action" if step.kind == "do" else step.kind}
        if step.kind == "do":
            block["action"] = deepcopy(step.action)
        elif step.kind == "if":
            block.update(test=from_expression(step.test), then=from_steps(step.then_steps), otherwise=from_steps(step.else_steps))
        elif step.kind == "until":
            block.update(test=from_expression(step.test), seconds=step.seconds)
        else:
            block["seconds"] = step.seconds
        result.append(block)
    return result


def condition_signature(block):
    if block["kind"] == "expression":
        return "expression", ast.dump(block["expression"])
    if "items" in block:
        return block["kind"], tuple(condition_signature(item) for item in block["items"])
    return tuple((key, value) for key, value in block.items() if key != "id")


def from_source(source, kind):
    program = parse(source, kind)
    if program.trigger == "schedule":
        triggers = {"id": identifier(), "kind": "all", "items": [{"id": identifier(), "kind": "schedule", "time": program.schedule.time, "days": list(program.schedule.days)}]}
    elif program.trigger == "condition":
        test = from_expression(program.test)
        triggers = test if test["kind"] in ("all", "any") else {"id": identifier(), "kind": "all", "items": [test]}
    else:
        triggers = {"id": identifier(), "kind": "all", "items": []}
    header = next(line.strip() for line in source.splitlines() if line.strip().startswith("when "))
    return {"triggers": triggers, "steps": from_steps(program.steps), "leave": from_steps(program.leave),
            "original_header": header, "original_triggers": deepcopy(condition_signature(triggers))}


def validate_action(action):
    if action.kind == "shell" or action.feature == "shell":
        validate_shell(action.payload, android=action.feature == "shell")
    spec = action_spec(action)
    if action.targeted and not DEVICE_ID.fullmatch(action.device):
        raise RuleError("Choose a paired device for the action")
    if action.kind == "headphones" and any(not isinstance(value, str) or not DEVICE_ID.fullmatch(value)
                                           for value in action.payload.values()):
        raise RuleError("Choose the phone headphones and enter the laptop headset ID from Unity")
    if spec:
        for item in spec.fields:
            value = get_value(action.payload, item.key)
            if value is None and item.optional:
                continue
            empty_root = action.feature == "browsing" and action.command == "list" and item.key == "id"
            if value is None or isinstance(value, str) and not value.strip() and not item.optional and not empty_root:
                raise RuleError(f"{spec.title} · Choose {item.label.lower()}")
        if spec.feature == "screen" and spec.command == "start":
            if action.payload.get("blank_display") and action.payload.get("extend_display"):
                raise RuleError("Choose one display arrangement")
            if action.payload.get("blank_display") and not action.payload.get("control", True):
                raise RuleError("Phone as primary display needs remote control enabled")


def step_lines(steps, indent=""):
    lines = []
    for block in steps:
        kind = block["kind"]
        if kind == "action":
            action = block["action"]
            validate_action(action)
            prefix = f'unity "{action.device}" {action.feature} {action.command}' if action.kind == "unity" else f"peripherals {action.command}" if action.kind == "peripherals" else action.kind
            payload = action.payload | {"phone": action.device} if action.kind == "headphones" else action.payload
            lines.append(indent + "do " + prefix + " " + json.dumps(payload, ensure_ascii=False))
        elif kind == "if":
            if not block["then"]:
                raise RuleError("Add a step to the If branch")
            lines.append(indent + "if " + expression_source(block["test"]) + " then")
            lines.extend(step_lines(block["then"], indent + "  "))
            if block["otherwise"]:
                lines.append(indent + "else")
                lines.extend(step_lines(block["otherwise"], indent + "  "))
            lines.append(indent + "end")
        elif kind == "until":
            lines.append(indent + "wait until " + expression_source(block["test"]) + f' within {block["seconds"]:g}s')
        else:
            lines.append(indent + f'wait {block["seconds"]:g}s')
    return lines


def to_source(workflow, kind):
    triggers = workflow["triggers"]
    if condition_signature(triggers) == workflow.get("original_triggers"):
        header = workflow["original_header"]
    elif not triggers["items"]:
        header = "when manual"
    elif len(triggers["items"]) == 1 and triggers["items"][0]["kind"] == "schedule" and kind == "routine":
        schedule = triggers["items"][0]
        expression(schedule)
        header = f'when at {schedule["time"]} on ' + ",".join(schedule["days"])
    else:
        header = "when " + expression_source(triggers)
    lines = [header]
    if kind == "mode":
        lines.append("enter")
        lines.extend(step_lines(workflow["steps"], "  "))
        lines.append("leave")
        lines.extend(step_lines(workflow["leave"], "  "))
    else:
        lines.extend(step_lines(workflow["steps"]))
    source = "\n".join(lines) + "\n"
    parse(source, kind)
    return source


def walk_steps(workflow):
    def visit(sequence):
        for block in sequence:
            yield sequence, block
            if block["kind"] == "if":
                yield from visit(block["then"])
                yield from visit(block["otherwise"])
    yield from visit(workflow["steps"])
    yield from visit(workflow["leave"])


def move_blocks(workflow, selected, destination, position):
    located = [(sequence, block) for sequence, block in walk_steps(workflow) if block["id"] in selected]
    if len(located) != len(selected):
        raise RuleError("The dragged steps are no longer available")
    def inside(block):
        return block["kind"] == "if" and (destination is block["then"] or destination is block["otherwise"]
                 or any(inside(child) for child in block["then"] + block["otherwise"]))
    if any(inside(block) for _, block in located):
        raise RuleError("Move a branch outside its own contents")
    # A selected branch already carries its selected children with it.
    top_level = [(sequence, block) for sequence, block in located if not any(
        parent is not block and inside_parent(parent, block["id"]) for _, parent in located)]
    moving = [block for _, block in top_level]
    position -= sum(1 for block in destination[:position] if block in moving)
    for sequence, block in top_level:
        sequence.remove(block)
    destination[position:position] = moving


def inside_parent(parent, identifier_to_find):
    if parent["kind"] != "if":
        return False
    return any(block["id"] == identifier_to_find for _, block in walk_steps({"steps": parent["then"] + parent["otherwise"], "leave": []}))
