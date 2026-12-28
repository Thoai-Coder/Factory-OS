import unittest

from ai_factory.graph_execution import unverified_split_count


A = "a"*64
B = "b"*64
C = "c"*64


def split():
    return {
        "kind":"task_decomposed",
        "status":"queued"
    }


def success(digest,evidence):
    return {
        "kind":"succeeded",
        "status":"succeeded",
        "verified_digest":digest,
        "verified_evidence":evidence
    }


class GraphProgressV4Tests(unittest.TestCase):

    def test_same_checkpoint_does_not_reset(self):

        rows = [
            split(),
            split(),
            success(A,"unittest_passed=223"),
            split()
        ]

        self.assertEqual(
            unverified_split_count(rows,A),3
        )

    def test_source_evidence_does_not_reset(self):

        rows = [
            split(),
            success(
                B,
                "source_reference_verified=2;semantic_review_pending"
            ),
            split()
        ]

        self.assertEqual(
            unverified_split_count(rows,A),2
        )

    def test_new_tested_checkpoint_resets(self):

        rows = [
            split(),
            split(),
            success(B,"unittest_passed=224"),
            split()
        ]

        self.assertEqual(
            unverified_split_count(rows,A),1
        )

    def test_previously_seen_checkpoint_does_not_reset(self):

        rows = [
            success(B,"unittest_passed=224"),
            split(),
            split(),
            success(A,"unittest_passed=223"),
            split(),
            success(B,"unittest_passed=224")
        ]

        self.assertEqual(
            unverified_split_count(rows,A),3
        )

    def test_missing_baseline_is_conservative(self):

        rows = [
            split(),
            success(A,"unittest_passed=223"),
            split()
        ]

        self.assertEqual(
            unverified_split_count(rows,""),2
        )

    def test_second_distinct_tested_state_resets(self):

        rows = [
            split(),
            success(B,"unittest_passed=224"),
            split(),
            split(),
            success(C,"unittest_passed=225"),
            split()
        ]

        self.assertEqual(
            unverified_split_count(rows,A),1
        )


if __name__ == "__main__":
    unittest.main()
