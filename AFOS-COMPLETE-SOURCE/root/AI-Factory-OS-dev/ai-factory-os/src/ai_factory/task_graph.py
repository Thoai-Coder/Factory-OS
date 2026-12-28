"""Validated recursive task decomposition and dependency graphs."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class GraphLimits:
    max_depth: int = 8
    max_children: int = 8
    max_nodes: int = 256

    def __post_init__(self):
        for value in (
            self.max_depth,
            self.max_children,
            self.max_nodes
        ):
            if type(value) is not int or value < 1:
                raise ValueError("invalid_graph_limits")


@dataclass(frozen=True)
class TaskNode:
    key: str
    title: str
    objective: str
    acceptance: str
    depends_on: tuple[str, ...]


@dataclass(frozen=True)
class TaskGraph:
    nodes: tuple[TaskNode, ...]
    execution_order: tuple[str, ...]
    depth: int


def normalized(value):
    return " ".join(value.casefold().split())


def checked_text(value, maximum):
    if (
        type(value) is not str
        or not value.strip()
        or len(value.encode("utf-8")) > maximum
    ):
        raise ValueError("invalid_task_text")

    return value.strip()


def topological_order(nodes):
    """Return deterministic execution order or reject cycles."""

    dependencies = {
        node.key: set(node.depends_on)
        for node in nodes
    }

    pending = list(dependencies)
    completed = set()
    order = []

    while pending:
        ready = [
            key for key in pending
            if dependencies[key] <= completed
        ]

        if not ready:
            raise ValueError("dependency_cycle")

        for key in ready:
            pending.remove(key)
            completed.add(key)
            order.append(key)

    return tuple(order)


def parse_decomposition(
    payload,
    *,
    parent_objective,
    parent_depth=0,
    existing_nodes=1,
    limits=None
):
    """Validate an untrusted AI-generated decomposition.

    This function does not execute commands, create tasks,
    change state or call external APIs.
    """

    limits = limits or GraphLimits()

    if (
        type(parent_depth) is not int
        or parent_depth < 0
        or parent_depth >= limits.max_depth
    ):
        raise ValueError("maximum_task_depth")

    if type(existing_nodes) is not int or existing_nodes < 1:
        raise ValueError("invalid_node_count")

    parent_objective = checked_text(
        parent_objective, 8192
    )

    if (
        type(payload) is not dict
        or set(payload) != {"children"}
    ):
        raise ValueError("invalid_decomposition")

    children = payload["children"]

    if (
        type(children) is not list
        or not 2 <= len(children) <= limits.max_children
    ):
        raise ValueError("invalid_child_count")

    if existing_nodes + len(children) > limits.max_nodes:
        raise ValueError("maximum_task_nodes")

    nodes = []
    known_keys = set()
    known_objectives = {
        normalized(parent_objective)
    }

    for child in children:
        if (
            type(child) is not dict
            or set(child) != {
                "key",
                "title",
                "objective",
                "acceptance",
                "depends_on"
            }
        ):
            raise ValueError("invalid_child_schema")

        key = child["key"]

        if (
            type(key) is not str
            or not re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_-]{0,31}",
                key
            )
        ):
            raise ValueError("invalid_task_key")

        if key in known_keys:
            raise ValueError("duplicate_task_key")

        title = checked_text(child["title"], 120)
        objective = checked_text(child["objective"], 4000)
        acceptance = checked_text(child["acceptance"], 2000)

        signature = normalized(objective)

        if signature in known_objectives:
            raise ValueError("duplicate_task_objective")

        dependencies = child["depends_on"]

        if (
            type(dependencies) is not list
            or any(
                type(item) is not str
                for item in dependencies
            )
            or len(dependencies) != len(set(dependencies))
        ):
            raise ValueError("invalid_dependencies")

        if key in dependencies:
            raise ValueError("self_dependency")

        known_keys.add(key)
        known_objectives.add(signature)

        nodes.append(TaskNode(
            key=key,
            title=title,
            objective=objective,
            acceptance=acceptance,
            depends_on=tuple(dependencies)
        ))

    for node in nodes:
        if not set(node.depends_on) <= known_keys:
            raise ValueError("unknown_dependency")

    return TaskGraph(
        nodes=tuple(nodes),
        execution_order=topological_order(nodes),
        depth=parent_depth + 1
    )
