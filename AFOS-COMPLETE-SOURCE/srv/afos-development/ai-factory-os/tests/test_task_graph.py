import unittest

from ai_factory.task_graph import (
    GraphLimits,
    parse_decomposition
)


def child(key, dependencies=None):
    return {
        "key": key,
        "title": key,
        "objective": "Implement component " + key,
        "acceptance": "Independent component test passes",
        "depends_on": dependencies or []
    }


class TaskGraphTests(unittest.TestCase):

    def parse(self, children, **kwargs):
        return parse_decomposition(
            {"children": children},
            parent_objective="Implement complete application",
            **kwargs
        )

    def test_dependency_execution_order(self):
        graph = self.parse([
            child("integration", ["database", "api"]),
            child("api", ["database"]),
            child("database")
        ])

        self.assertEqual(
            graph.execution_order,
            ("database", "api", "integration")
        )

    def test_recursive_decomposition_depth(self):
        graph = self.parse([
            child("a"), child("b")
        ], parent_depth=3)

        self.assertEqual(graph.depth, 4)

    def test_cycle_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "dependency_cycle"
        ):
            self.parse([
                child("a", ["b"]),
                child("b", ["a"])
            ])

    def test_self_dependency_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "self_dependency"
        ):
            self.parse([
                child("a", ["a"]),
                child("b")
            ])

    def test_unknown_dependency_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "unknown_dependency"
        ):
            self.parse([
                child("a", ["unknown"]),
                child("b")
            ])

    def test_duplicate_key_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "duplicate_task_key"
        ):
            self.parse([
                child("a"), child("a")
            ])

    def test_duplicate_objective_rejected(self):
        a = child("a")
        b = child("b")

        b["objective"] = a["objective"]

        with self.assertRaisesRegex(
            ValueError, "duplicate_task_objective"
        ):
            self.parse([a, b])

    def test_parent_objective_rejected(self):
        a = child("a")
        a["objective"] = "Implement complete application"

        with self.assertRaisesRegex(
            ValueError, "duplicate_task_objective"
        ):
            self.parse([a, child("b")])

    def test_maximum_depth_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "maximum_task_depth"
        ):
            self.parse([
                child("a"), child("b")
            ], parent_depth=8)

    def test_maximum_nodes_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "maximum_task_nodes"
        ):
            self.parse(
                [child("a"), child("b")],
                existing_nodes=255
            )

    def test_missing_acceptance_rejected(self):
        a = child("a")
        a["acceptance"] = ""

        with self.assertRaisesRegex(
            ValueError, "invalid_task_text"
        ):
            self.parse([a, child("b")])

    def test_unknown_schema_field_rejected(self):
        a = child("a")
        a["execute_command"] = "unexpected"

        with self.assertRaisesRegex(
            ValueError, "invalid_child_schema"
        ):
            self.parse([a, child("b")])

    def test_single_child_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "invalid_child_count"
        ):
            self.parse([child("a")])

    def test_configurable_child_limit(self):
        with self.assertRaisesRegex(
            ValueError, "invalid_child_count"
        ):
            self.parse(
                [child("a"), child("b"), child("c")],
                limits=GraphLimits(max_children=2)
            )


if __name__ == "__main__":
    unittest.main()
