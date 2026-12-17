"""Diff-based sync planning (run: python3 -m unittest discover scripts)."""
import random
import unittest

from sync_ops import apply_to_list, plan_sync_ops


def items(vids):
    return [{"item_id": f"it{i}", "videoId": v} for i, v in enumerate(vids)]


class PlanSyncOpsTest(unittest.TestCase):
    def check(self, current, target):
        cur = items(current)
        ops = plan_sync_ops(cur, target)
        self.assertEqual(apply_to_list(current, ops, cur), target, ops)
        return [op["op"] for op in ops]

    def test_identical_needs_nothing(self):
        self.assertEqual(self.check(list("ABCD"), list("ABCD")), [])

    def test_one_swap_is_a_delete_and_an_insert(self):
        self.assertEqual(self.check(list("ABCD"), list("ABXD")), ["delete", "insert"])

    def test_reorder_only_moves(self):
        self.assertEqual(self.check(list("ABCD"), list("BCDA")), ["move"])
        self.assertEqual(self.check(list("ABCD"), list("DABC")), ["move"])
        ops = self.check(list("ABCDE"), list("EDCBA"))
        self.assertEqual(set(ops), {"move"})
        self.assertLessEqual(len(ops), 4)

    def test_adjacent_swap_is_one_move(self):
        self.assertEqual(self.check(list("ABCD"), list("BACD")), ["move"])

    def test_duplicates(self):
        self.assertEqual(self.check(list("AABC"), list("ABC")), ["delete"])
        self.assertEqual(self.check(list("ABC"), list("ABCA")), ["insert"])
        self.check(list("ABAB"), list("BABA"))

    def test_empty_current_is_all_inserts(self):
        ops = plan_sync_ops([], list("ABC"))
        self.assertEqual([(o["op"], o["videoId"], o["position"]) for o in ops],
                         [("insert", "A", 0), ("insert", "B", 1), ("insert", "C", 2)])

    def test_empty_target_is_all_deletes(self):
        self.assertEqual(self.check(list("ABC"), []), ["delete"] * 3)

    def test_random_cases_reach_the_target(self):
        rng = random.Random(1234)
        for _ in range(500):
            current = [rng.choice("ABCDEFGH") for _ in range(rng.randint(0, 12))]
            target = [rng.choice("ABCDEFGHIJ") for _ in range(rng.randint(0, 12))]
            ops = self.check(current, target)
            # Never worse than emptying and refilling.
            self.assertLessEqual(len(ops), len(current) + len(target))


if __name__ == "__main__":
    unittest.main()
