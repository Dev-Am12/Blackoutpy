"""Direct tests for blackoutpy.worlds.classify_barriers on rename groups and failed fsync."""

import unittest
from unittest import mock

from blackoutpy.model import load_oplog
import blackoutpy.worlds as worlds_mod


def _rename_group_log():
    raw = {
        "setup": {
            "dirs": ["d1", "d2"],
            "files": {
                "d1/src": {"hex": "4f4c44"},
                "d2/other": {"hex": "4142"},
            },
        },
        "calls": [
            # op 0: W(1, 0, "NEW"), op 1: S(1, 3) -- stays unforced (fsyncdir never covers W/S)
            {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "4e4557"}},
            # op 2: U(d1, src), op 3: L(d2, dst, 1) -- one atomic rename group
            {"call": "rename", "src": "d1/src", "dst": "d2/dst"},
            # call 2: fsyncdir d2 forces L(d2, dst, 1) AND therefore U(d1, src) (M4.5)
            {"call": "fsyncdir", "path": "d2"},
            # op 4: W(2, 0, "XYZ"), op 5: S(2, 3)
            {"call": "write", "inode": 2, "offset": 0, "data": {"hex": "58595a"}},
            # call 4: failed fsync marks ops 4 and 5 lost (M6.1)
            {"call": "fsync", "inode": 2, "fail": True},
            # call 5: successful retry fsync must NOT force lost ops 4 and 5 (M6.3)
            {"call": "fsync", "inode": 2},
        ],
    }
    return load_oplog(raw)


class WorldsClassifyBarriersTests(unittest.TestCase):
    """Verify exact (forced, lost) sets returned by classify_barriers."""

    def test_rename_group_forced_atomically_and_failed_fsync_lost(self):
        """fsyncdir on dst forces both U and L of rename group; failed fsync keeps ops lost."""
        log = _rename_group_log()
        # Sanity-check exact micro-op layout before asserting op_id sets.
        self.assertEqual(
            [(op.op_id, op.kind, op.group_id) for op in log.micro_ops],
            [
                (0, "W", None),
                (1, "U", 0),
                (2, "L", 0),
                (3, "W", None),
                (4, "S", None),
            ],
        )

        # Before fsyncdir (k=2): nothing forced, nothing lost.
        self.assertEqual(worlds_mod.classify_barriers(log, 2), (frozenset(), frozenset()))
        # After fsyncdir("d2") (k=3): BOTH rename group members (1=U, 2=L) forced; write 0 NOT forced.
        self.assertEqual(
            worlds_mod.classify_barriers(log, 3),
            (frozenset({1, 2}), frozenset()),
        )
        # After failed fsync(inode 2) (k=5): ops 3, 4 are lost; rename group 1, 2 stays forced.
        self.assertEqual(
            worlds_mod.classify_barriers(log, 5),
            (frozenset({1, 2}), frozenset({3, 4})),
        )
        # After retried successful fsync(inode 2) (k=6): lost ops 3, 4 MUST stay lost (M6.3).
        self.assertEqual(
            worlds_mod.classify_barriers(log, 6),
            (frozenset({1, 2}), frozenset({3, 4})),
        )

    def test_control_mutated_classify_barriers_fails_exact_check(self):
        """Control: dropping the U member of the rename group fails the exact assertion."""
        log = _rename_group_log()
        orig = worlds_mod.classify_barriers

        def _drop_u(l, k):
            forced, lost = orig(l, k)
            return forced - {1}, lost

        with mock.patch.object(worlds_mod, "classify_barriers", side_effect=_drop_u):
            actual = worlds_mod.classify_barriers(log, 3)
        self.assertNotEqual(actual, (frozenset({1, 2}), frozenset()))
        self.assertEqual(actual, (frozenset({2}), frozenset()))


if __name__ == "__main__":
    unittest.main()
