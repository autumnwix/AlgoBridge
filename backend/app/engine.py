"""AlgoBridge's deterministic EX001 task validators.

The authoring JSON is trusted, but every learner response is untrusted.
No Python code or free-form expressions submitted by a learner are executed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class InvalidResponse(ValueError):
    """Learner JSON is malformed or uses an option not in the stage's public config."""


@dataclass(frozen=True)
class Grade:
    outcome: str
    feedback: str
    misconceptions: tuple[str, ...] = ()

    @property
    def accepted(self) -> bool:
        return self.outcome in ("correct", "valid_alternative", "acknowledged", "completed_with_support")

    @property
    def is_correct(self) -> bool | None:
        if self.outcome == "acknowledged":
            return None
        return self.outcome in ("correct", "valid_alternative")


def _must(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidResponse(message)


def _ids(items: list[dict]) -> set[str]:
    return {item["id"] for item in items}


def _exact_keys(obj: Any, keys: set[str]) -> None:
    _must(isinstance(obj, dict) and set(obj) == keys,
          f"Expected fields: {', '.join(sorted(keys))}")


def _unique_ids(value: Any, allowed: set[str], *, exact_length: int | None = None) -> list[str]:
    _must(isinstance(value, list) and all(isinstance(x, str) for x in value),
          "Expected a list of option IDs")
    _must(len(value) == len(set(value)) and set(value) <= allowed, "Unknown or duplicate option IDs")
    if exact_length is not None:
        _must(len(value) == exact_length, f"Select exactly {exact_length} items")
    return value


def dp_table(case: dict) -> list[list[int]]:
    weights, values, cap = case["weights"], case["values"], case["capacity"]
    table = [[0] * (cap + 1) for _ in range(len(weights) + 1)]
    for i, (weight, value) in enumerate(zip(weights, values), 1):
        for c in range(cap + 1):
            table[i][c] = table[i - 1][c]
            if weight <= c:
                table[i][c] = max(table[i][c], value + table[i - 1][c - weight])
    return table


def subset_stats(case: dict, ids: list[str]) -> tuple[int, int]:
    index = {item_id: i for i, item_id in enumerate(case["item_ids"])}
    return (sum(case["weights"][index[x]] for x in ids),
            sum(case["values"][index[x]] for x in ids))


def _wrong_codes(task: dict, private: dict, response: dict, variant: str = "") -> tuple[str, ...]:
    diagnostics = private.get("diagnostics", {})
    expected = private["expected"]
    result: list[str] = []
    if variant and variant in diagnostics:
        result.append(diagnostics[variant])
    elif task["type"] == "single_choice":
        code = diagnostics.get(response["option_id"])
        if code:
            result.append(code)
    elif task["type"] in ("classification", "matching", "formula_slots", "code_fill", "algorithm_comparison"):
        for key, answer in response["assignments"].items():
            if answer != expected[key] and key in diagnostics:
                result.append(diagnostics[key])
    elif task["type"] == "strategy_decision":
        code = diagnostics.get(response["strategy_id"])
        if code:
            result.append(code)
    return tuple(dict.fromkeys(result))


def validate_task(task: dict, private: dict, response: Any, cases: dict) -> Grade:
    """Return a graded result or raise InvalidResponse (HTTP 422 at API boundary)."""
    _must(isinstance(response, dict), "Response must be an object")
    task_type = task["type"]
    _must(response.get("type") == task_type, f"Response type must be {task_type}")
    config = task["config"]
    expected = private["expected"]
    validator = private["validator"]
    outcome = "incorrect"
    specific = ""

    if task_type == "single_choice":
        _exact_keys(response, {"type", "option_id"})
        _must(response["option_id"] in _ids(config["options"]), "Unknown option")
        outcome = "correct" if response["option_id"] == expected else "incorrect"

    elif task_type == "multiple_choice":
        _exact_keys(response, {"type", "option_ids"})
        choices = _unique_ids(response["option_ids"], _ids(config["options"]))
        outcome = "correct" if set(choices) == set(expected) else "incorrect"

    elif task_type in ("classification", "matching", "algorithm_comparison", "formula_slots", "code_fill"):
        _exact_keys(response, {"type", "assignments"})
        if task_type in ("formula_slots", "code_fill"):
            allowed = {s["id"]: _ids(s["choices"]) for s in config["slots"]}
        else:
            sources = config["candidates"] if task_type == "algorithm_comparison" else config["items"]
            targets = config["targets"] if task_type == "matching" else config["categories"]
            allowed = {s["id"]: _ids(targets) for s in sources}
        assignments = response["assignments"]
        _must(isinstance(assignments, dict) and set(assignments) == set(allowed),
              "Please complete every required mapping")
        _must(all(assignments[k] in opts for k, opts in allowed.items()), "Unknown mapping target")
        outcome = "correct" if assignments == expected else "incorrect"

    elif task_type in ("numeric", "state_prediction"):
        _exact_keys(response, {"type", "value"})
        value = response["value"]
        _must(type(value) in (int, float) and abs(value) <= 1_000_000_000,
              "A finite numeric answer is required")
        if task_type == "numeric" and config.get("integer", False):
            _must(type(value) is int, "An integer answer is required")
        if task_type == "state_prediction":
            case = cases[expected["case_ref"]]
            correct_value = dp_table(case)[expected["row"]][expected["capacity"]]
        else:
            correct_value = expected
        outcome = "correct" if value == correct_value else "incorrect"

    elif task_type == "sequence_order":
        _exact_keys(response, {"type", "block_ids"})
        block_ids = _unique_ids(response["block_ids"], _ids(config["blocks"]), exact_length=len(config["blocks"]))
        if validator == "greedy_ratio_order":
            case = cases[expected["case_ref"]]
            order = sorted(range(len(case["weights"])),
                           key=lambda i: (-case["values"][i] / case["weights"][i], i))
            expected_order = [case["item_ids"][i] for i in order]
        else:
            expected_order = expected
        outcome = "correct" if block_ids == expected_order else "incorrect"

    elif task_type == "subset_selection":
        _exact_keys(response, {"type", "selected_item_ids"})
        case = cases[expected["case_ref"]]
        ids = _unique_ids(response["selected_item_ids"], set(case["item_ids"]))
        weight, value = subset_stats(case, ids)
        best_value = dp_table(case)[-1][-1]
        outcome = "correct" if weight <= case["capacity"] and value == best_value else "incorrect"
        if outcome == "incorrect":
            specific = "infeasible" if weight > case["capacity"] else "feasible_suboptimal"

    elif task_type == "path_pair":
        _exact_keys(response, {"type", "path_ids"})
        choices = _unique_ids(response["path_ids"], _ids(config["paths"]), exact_length=2)
        paths = {p["id"]: p["decisions"] for p in config["paths"]}
        states = []
        for path_id in choices:
            choices_here = paths[path_id]
            remaining = config["capacity"] - sum(
                weight for decision, weight in zip(choices_here, config["weights"])
                if decision == "take"
            )
            states.append((len(choices_here), remaining))
        outcome = "correct" if states[0] == states[1] and states[0][1] == expected["required_remaining_capacity"] else "incorrect"
        if outcome == "incorrect":
            specific = "mismatch"

    elif task_type == "strategy_decision":
        _exact_keys(response, {"type", "strategy_id", "reason_ids"})
        _must(response["strategy_id"] in _ids(config["strategies"]), "Unknown strategy")
        reasons = _unique_ids(response["reason_ids"], _ids(config["reasons"]))
        chosen = expected["accepted"].get(response["strategy_id"])
        if chosen and set(reasons) == set(chosen["required_reasons"]):
            outcome = chosen["outcome"]

    elif task_type == "reflection":
        _exact_keys(response, {"type", "selected_skill_code", "acknowledged"})
        _must(response["selected_skill_code"] in _ids(config["skills"]), "Unknown skill")
        _must(type(response["acknowledged"]) is bool, "Acknowledgement must be true or false")
        outcome = "acknowledged" if response["acknowledged"] else "incorrect"
    else:
        raise InvalidResponse(f"Unsupported task type: {task_type}")

    correct = outcome != "incorrect"
    if outcome == "valid_alternative":
        message = "This is a valid exact alternative. The guided solution now continues with Dynamic Programming."
    else:
        message = private["correct_feedback"] if correct else private["incorrect_feedback"]
    # Diagnostic feedback is shown only when a wrong answer supports that diagnosis.
    # Other errors receive a safe, general hint instead of a guessed cause.
    codes = () if correct else _wrong_codes(task, private, response, specific)
    if codes:
        explanations = private.get("diagnostic_feedback", {})
        message = explanations.get(codes[0], message)
    return Grade(outcome, message, codes)


def worked_solution(task: dict, private: dict, cases: dict) -> str:
    """Provide a safe worked hint only after the learner explicitly chooses support."""
    expected = private["expected"]
    ty = task["type"]
    c = task["config"]
    if ty == "single_choice":
        return next(x["label"] for x in c["options"] if x["id"] == expected)
    if ty == "multiple_choice":
        return ", ".join(x["label"] for x in c["options"] if x["id"] in expected)
    if ty in ("classification", "matching", "algorithm_comparison"):
        src = c["candidates"] if ty == "algorithm_comparison" else c["items"]
        tar = c["targets"] if ty == "matching" else c["categories"]
        lookup = {x["id"]: x["label"] for x in tar}
        return "; ".join(f"{i['label']}: {lookup[expected[i['id']]]}" for i in src)
    if ty in ("formula_slots", "code_fill"):
        return "; ".join(
            f"{slot['label']}: {next(x['label'] for x in slot['choices'] if x['id'] == expected[slot['id']])}"
            for slot in c["slots"])
    if ty == "numeric":
        return str(expected)
    if ty == "state_prediction":
        case = cases[expected["case_ref"]]
        return str(dp_table(case)[expected["row"]][expected["capacity"]])
    if ty == "subset_selection":
        case = cases[expected["case_ref"]]
        best = dp_table(case)[-1][-1]
        from itertools import combinations
        for count in range(len(case["item_ids"]) + 1):
            for subset in combinations(case["item_ids"], count):
                w, v = subset_stats(case, list(subset))
                if w <= case["capacity"] and v == best:
                    return f"Items {', '.join(subset)}: weight {w}, value {v}"
    if ty == "sequence_order":
        if isinstance(expected, list):
            return " → ".join(expected)
        case = cases[expected["case_ref"]]
        ordered = sorted(range(len(case["weights"])), key=lambda i: (-case["values"][i] / case["weights"][i], i))
        return " → ".join(case["item_ids"][i] for i in ordered)
    if ty == "path_pair":
        return "take_skip and skip_take both leave a remaining capacity of 3."
    if ty == "strategy_decision":
        return "Choose DP with 'exact' and 'reuse'; exhaustive search with 'exact' and 'exponential' is also valid."
    return private.get("correct_feedback", "Review the previous reasoning steps.")
