"""Table-driven hand-computed scenario tests for blackoutpy.model."""

import unittest

from blackoutpy.enumerate import enumerate_crash_point
from blackoutpy.model import ABSENT, OpLogError, load_oplog
from blackoutpy.worlds import (
    World,
    acked_tokens,
    build_units,
    list_worlds,
    observe,
    observed_images,
    tear_points,
    world_count,
)


def _hex(data):
    """Encode bytes into the M3.2 JSON hex wrapper."""
    return {"hex": data.hex()}


def _base_setup(dirs=None, files=None):
    """Build a minimal M3.1 setup dictionary."""
    return {
        "dirs": list(dirs or []),
        "files": {path: _hex(content) for path, content in (files or {}).items()},
    }


def _scenarios():
    """Return 28 hand-computed scenarios grounded in docs/MODEL.md rules."""
    a512 = b"A" * 512
    b512 = b"B" * 512
    c512 = b"C" * 512
    x512 = b"X" * 512
    y512 = b"Y" * 512
    z512 = b"Z" * 512
    return [
        (
            "01_strict_prefix_no_forced_M5_1",
            _base_setup(files={"a": b"1"}),
            [
                {"call": "create", "path": "b", "inode": 2},
                {"call": "write", "inode": 2, "offset": 0, "data": _hex(b"2")},
            ],
            "strict",
            False,
            2,
            ["a", "b"],
            {(b"1", ABSENT), (b"1", b""), (b"1", b"2")},
        ),
        (
            "02_strict_prefix_with_forced_M5_1",
            _base_setup(files={"a": b"OLD"}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"MID")},
                {"call": "fsync", "inode": 1},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"NEW")},
            ],
            "strict",
            False,
            3,
            ["a"],
            {(b"MID",), (b"NEW",)},
        ),
        (
            "03_strict_forced_pulls_earlier_link_M5_1",
            _base_setup(files={"a": b"1"}),
            [
                {"call": "create", "path": "b", "inode": 2},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"2")},
                {"call": "fsync", "inode": 1},
            ],
            "strict",
            False,
            3,
            ["a", "b"],
            {(b"2", b"")},
        ),
        (
            "04_relaxed_subsets_M5_2",
            _base_setup(files={"a": b"1"}),
            [
                {"call": "create", "path": "b", "inode": 2},
                {"call": "write", "inode": 2, "offset": 0, "data": _hex(b"X")},
            ],
            "relaxed",
            False,
            2,
            ["a", "b"],
            {(b"1", ABSENT), (b"1", b""), (b"1", b"\x00"), (b"1", b"X")},
        ),
        (
            "05_rename_atomic_group_same_dir_M3_5",
            _base_setup(dirs=["d"], files={"d/a": b"1"}),
            [
                {"call": "rename", "src": "d/a", "dst": "d/b"},
            ],
            "relaxed",
            False,
            1,
            [{"list": "d"}],
            {(("a",),), (("b",),)},
        ),
        (
            "06_rename_cross_dir_fsyncdir_src_M4_5",
            _base_setup(dirs=["s", "t"], files={"s/f": b"HI"}),
            [
                {"call": "rename", "src": "s/f", "dst": "t/g"},
                {"call": "fsyncdir", "path": "s"},
            ],
            "relaxed",
            False,
            2,
            ["s/f", "t/g"],
            {(ABSENT, b"HI")},
        ),
        (
            "07_rename_cross_dir_fsyncdir_dst_M4_5",
            _base_setup(dirs=["s", "t"], files={"s/f": b"HI"}),
            [
                {"call": "rename", "src": "s/f", "dst": "t/g"},
                {"call": "fsyncdir", "path": "t"},
            ],
            "relaxed",
            False,
            2,
            ["s/f", "t/g"],
            {(ABSENT, b"HI")},
        ),
        (
            "08_rename_over_existing_file_M3_5",
            _base_setup(dirs=["d"], files={"d/old": b"O", "d/new": b"N"}),
            [
                {"call": "rename", "src": "d/new", "dst": "d/old"},
            ],
            "relaxed",
            False,
            1,
            ["d/old", "d/new"],
            {(b"O", b"N"), (b"N", ABSENT)},
        ),
        (
            "09_file_barrier_ignores_link_M4_3",
            _base_setup(dirs=["d"]),
            [
                {"call": "create", "path": "d/x", "inode": 1},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"AB")},
                {"call": "fsync", "inode": 1},
            ],
            "relaxed",
            False,
            3,
            ["d/x"],
            {(ABSENT,), (b"AB",)},
        ),
        (
            "10_dir_barrier_ignores_write_M4_3",
            _base_setup(dirs=["d"]),
            [
                {"call": "create", "path": "d/x", "inode": 1},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"AB")},
                {"call": "fsyncdir", "path": "d"},
            ],
            "relaxed",
            False,
            3,
            ["d/x"],
            {(b"",), (b"\x00\x00",), (b"AB",)},
        ),
        (
            "11_size_without_data_zero_tail_M5_2",
            _base_setup(files={"a": b"XY"}),
            [
                {"call": "write", "inode": 1, "offset": 2, "data": _hex(b"ZZ")},
            ],
            "relaxed",
            False,
            1,
            ["a"],
            {(b"XY",), (b"XY\x00\x00",), (b"XYZZ",)},
        ),
        (
            "12_data_without_size_invisible_M3_13",
            _base_setup(files={"a": b""}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"HELLO")},
            ],
            "strict",
            False,
            1,
            ["a"],
            {(b"",), (b"HELLO",)},
        ),
        (
            "13_truncate_shrink_then_regrow_zeros_M3_12",
            _base_setup(files={"a": b"ABCD"}),
            [
                {"call": "truncate", "inode": 1, "size": 2},
                {"call": "truncate", "inode": 1, "size": 4},
            ],
            "strict",
            False,
            2,
            ["a"],
            {(b"ABCD",), (b"AB",), (b"AB\x00\x00",)},
        ),
        (
            "14_write_extending_with_gap_M3_6_M3_11",
            _base_setup(files={"a": b"AB"}),
            [
                {"call": "write", "inode": 1, "offset": 4, "data": _hex(b"Z")},
            ],
            "relaxed",
            False,
            1,
            ["a"],
            {(b"AB",), (b"AB\x00\x00\x00",), (b"AB\x00\x00Z",)},
        ),
        (
            "15_zero_length_write_emits_nothing_M3_6",
            _base_setup(files={"a": b"AB"}),
            [
                {"call": "write", "inode": 1, "offset": 10, "data": _hex(b"")},
            ],
            "relaxed",
            True,
            1,
            ["a"],
            {(b"AB",)},
        ),
        (
            "16_write_to_unlinked_inode_M3_2",
            _base_setup(files={"a": b"AB"}),
            [
                {"call": "unlink", "path": "a"},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"Z")},
            ],
            "relaxed",
            False,
            2,
            ["a"],
            {(b"AB",), (b"ZB",), (ABSENT,)},
        ),
        (
            "17_mkdir_plus_file_in_new_dir_M3_4_M3_14",
            _base_setup(),
            [
                {"call": "mkdir", "path": "sub"},
                {"call": "create", "path": "sub/f", "inode": 1},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"K")},
            ],
            "relaxed",
            False,
            3,
            ["sub/f", {"list": ""}, {"list": "sub"}],
            {
                (ABSENT, (), ABSENT),
                (ABSENT, ("sub",), ()),
                (b"", ("sub",), ("f",)),
                (b"\x00", ("sub",), ("f",)),
                (b"K", ("sub",), ("f",)),
            },
        ),
        (
            "18_listing_observation_sorted_names_M3_15",
            _base_setup(dirs=["d"], files={"d/z": b"1", "d/a": b"2"}),
            [
                {"call": "mkdir", "path": "d/m"},
                {"call": "unlink", "path": "d/z"},
            ],
            "strict",
            False,
            2,
            [{"list": "d"}, {"list": "missing"}],
            {
                (("a", "z"), ABSENT),
                (("a", "m", "z"), ABSENT),
                (("a", "m"), ABSENT),
            },
        ),
        (
            "19_unresolved_path_is_absent_M3_14",
            _base_setup(files={"file": b"X"}),
            [],
            "strict",
            False,
            0,
            ["file/child", "no/such/file", {"list": "file"}],
            {(ABSENT, ABSENT, ABSENT)},
        ),
        (
            "20_failed_fsync_then_retry_strict_M6_1_M6_3",
            _base_setup(files={"a": b"O"}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"N")},
                {"call": "fsync", "inode": 1, "fail": True},
                {"call": "fsync", "inode": 1},
            ],
            "strict",
            False,
            3,
            ["a"],
            {(b"O",)},
        ),
        (
            "21_failed_fsync_then_retry_relaxed_M6_1_M6_3",
            _base_setup(files={"a": b"O"}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"N")},
                {"call": "fsync", "inode": 1, "fail": True},
                {"call": "fsync", "inode": 1},
            ],
            "relaxed",
            False,
            3,
            ["a"],
            {(b"O",)},
        ),
        (
            "22_later_fsync_forces_post_failure_write_M6_3",
            _base_setup(files={"a": b"XY"}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"A")},
                {"call": "fsync", "inode": 1, "fail": True},
                {"call": "write", "inode": 1, "offset": 1, "data": _hex(b"B")},
                {"call": "fsync", "inode": 1},
            ],
            "relaxed",
            False,
            4,
            ["a"],
            {(b"XB",)},
        ),
        (
            "23_failed_fsync_keeps_volatile_size_M6_2",
            _base_setup(files={"a": b""}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"ABC")},
                {"call": "fsync", "inode": 1, "fail": True},
                {"call": "write", "inode": 1, "offset": 3, "data": _hex(b"Z")},
                {"call": "fsync", "inode": 1},
            ],
            "relaxed",
            False,
            4,
            ["a"],
            {(b"\x00\x00\x00Z",)},
        ),
        (
            "24_failed_fsync_does_not_unforce_prior_fsync_M4_4",
            _base_setup(files={"a": b"O"}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"F")},
                {"call": "fsync", "inode": 1},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"L")},
                {"call": "fsync", "inode": 1, "fail": True},
            ],
            "strict",
            False,
            4,
            ["a"],
            {(b"F",)},
        ),
        (
            "25_torn_strict_boundary_only_M5_7",
            _base_setup(files={"a": x512 + x512}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(y512 + y512)},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(z512 + z512)},
            ],
            "strict",
            True,
            2,
            ["a"],
            {
                (x512 + x512,),
                (y512 + x512,),
                (y512 + y512,),
                (z512 + y512,),
                (z512 + z512,),
            },
        ),
        (
            "26_torn_forced_write_not_torn_M5_3",
            _base_setup(files={"a": x512 + x512}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(y512 + y512)},
                {"call": "fsync", "inode": 1},
            ],
            "relaxed",
            True,
            2,
            ["a"],
            {(y512 + y512,)},
        ),
        (
            "27_torn_keeps_previously_persisted_bytes_M5_5",
            _base_setup(files={"a": a512 + a512}),
            [
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(b512 + b512)},
                {"call": "write", "inode": 1, "offset": 0, "data": _hex(c512 + c512)},
            ],
            "relaxed",
            True,
            2,
            ["a"],
            {
                (a512 + a512,),
                (b512 + a512,),
                (b512 + b512,),
                (c512 + a512,),
                (c512 + b512,),
                (c512 + c512,),
            },
        ),
        (
            "28_worked_example_section_5_4_relaxed",
            _base_setup(dirs=["d"], files={"d/settings": b"OLD"}),
            [
                {"call": "create", "path": "d/tmp", "inode": 2},
                {"call": "write", "inode": 2, "offset": 0, "data": _hex(b"NEW")},
                {"call": "rename", "src": "d/tmp", "dst": "d/settings"},
                {"call": "ack", "token": "new"},
            ],
            "relaxed",
            False,
            3,
            ["d/settings"],
            {(b"OLD",), (b"",), (b"\x00\x00\x00",), (b"NEW",)},
        ),
        (
            "29_emission_order_later_forced_rename_M3_5_M4_5",
            _base_setup(dirs=["d1", "d2"], files={"d1/s1": b"AAAA", "d2/s2": b"BB"}),
            [
                {"call": "rename", "src": "d1/s1", "dst": "r0"},
                {"call": "mkdir", "path": "d2/m1"},
                {"call": "truncate", "inode": 1, "size": 6},
                {"call": "rename", "src": "r0", "dst": "d2/s2"},
                {"call": "fsyncdir", "path": "d2"},
            ],
            "relaxed",
            False,
            5,
            ["r0", "d2/s2", "d1/s1"],
            {
                (ABSENT, b"AAAA", ABSENT),
                (ABSENT, b"AAAA\x00\x00", ABSENT),
                (ABSENT, b"AAAA", b"AAAA"),
                (ABSENT, b"AAAA\x00\x00", b"AAAA\x00\x00"),
            },
        ),
    ]


class ModelScenarioTests(unittest.TestCase):
    """Run hand-computed scenarios and rule checks against blackoutpy.model."""

    def test_table_scenarios(self):
        """Verify all 28 hand-computed scenarios match observed_images exactly."""
        for name, setup, calls, model, torn, k, observes, expected in _scenarios():
            with self.subTest(scenario=name):
                log = load_oplog({"setup": setup, "calls": calls})
                actual = observed_images(log, k, model, observes, torn=torn)
                self.assertEqual(actual, expected)

    def test_worked_example_section_5_4_strict(self):
        """Verify docs/MODEL.md section 5.4 strict worlds leave only OLD or NEW."""
        log = load_oplog(
            {
                "setup": _base_setup(dirs=["d"], files={"d/settings": b"OLD"}),
                "calls": [
                    {"call": "create", "path": "d/tmp", "inode": 2},
                    {"call": "write", "inode": 2, "offset": 0, "data": _hex(b"NEW")},
                    {"call": "rename", "src": "d/tmp", "dst": "d/settings"},
                    {"call": "ack", "token": "new"},
                ],
            }
        )
        self.assertEqual(
            observed_images(log, 3, "strict", ["d/settings"], torn=False),
            {(b"OLD",), (b"NEW",)},
        )
        self.assertEqual(
            observed_images(log, 4, "strict", ["d/settings"], torn=False),
            {(b"OLD",), (b"NEW",)},
        )
        self.assertIn("new", acked_tokens(log, 4))
        self.assertNotIn("new", acked_tokens(log, 3))

    def test_tear_points_M5_4(self):
        """Verify tear points for 1, 2, 3, and 5 sector segments."""
        self.assertEqual(tear_points(0, 512), ())
        self.assertEqual(tear_points(100, 300), ())
        self.assertEqual(tear_points(100, 500), (1,))
        self.assertEqual(tear_points(0, 1536), (1, 2))
        self.assertEqual(tear_points(1028, 1028), (1, 2))
        self.assertEqual(tear_points(0, 2560), (1, 2, 4))

    def test_torn_never_applied_to_size_or_atomic_group_M5_3_M5_8(self):
        """Ensure S units and atomic rename groups report no tear points."""
        log = load_oplog(
            {
                "setup": _base_setup(dirs=["d"], files={"d/a": b"1" * 1024}),
                "calls": [
                    {"call": "truncate", "inode": 1, "size": 512},
                    {"call": "write", "inode": 1, "offset": 512, "data": _hex(b"2" * 1024)},
                    {"call": "rename", "src": "d/a", "dst": "d/b"},
                ],
            }
        )
        units = build_units(log, 3)
        self.assertEqual(len(units), 4)
        self.assertEqual(units[0].tear_points, ())
        self.assertEqual(units[1].tear_points, (1,))
        self.assertEqual(units[2].tear_points, ())
        self.assertEqual(units[3].tear_points, ())

    def test_ack_tokens_at_each_crash_point(self):
        """Verify acked(k) contains tokens only for ack calls with index below k."""
        log = load_oplog(
            {
                "setup": _base_setup(),
                "calls": [
                    {"call": "ack", "token": "t1"},
                    {"call": "mkdir", "path": "d"},
                    {"call": "ack", "token": "t2"},
                ],
            }
        )
        self.assertEqual(acked_tokens(log, 0), frozenset())
        self.assertEqual(acked_tokens(log, 1), frozenset({"t1"}))
        self.assertEqual(acked_tokens(log, 2), frozenset({"t1"}))
        self.assertEqual(acked_tokens(log, 3), frozenset({"t1", "t2"}))

    def test_world_count_matches_enumerated_worlds_M7_2(self):
        """Ensure world_count equals len(list_worlds) for strict/relaxed with/without torn."""
        log = load_oplog(
            {
                "setup": _base_setup(dirs=["d"], files={"d/a": b"X" * 1536}),
                "calls": [
                    {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"Y" * 1536)},
                    {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"Z" * 1024)},
                    {"call": "create", "path": "d/b", "inode": 2},
                    {"call": "rename", "src": "d/b", "dst": "d/c"},
                ],
            }
        )
        for model in ("strict", "relaxed"):
            for torn in (False, True):
                for k in range(len(log.calls) + 1):
                    with self.subTest(model=model, torn=torn, k=k):
                        expected_count = len(list_worlds(log, k, model, torn=torn))
                        self.assertEqual(world_count(log, k, model, torn=torn), expected_count)

    def test_emission_order_later_forced_rename_and_unsorted_world(self):
        """Ensure emission order holds via enumerate and direct unsorted World apply."""
        log = load_oplog(
            {
                "setup": _base_setup(dirs=["d1", "d2"], files={"d1/s1": b"AAAA", "d2/s2": b"BB"}),
                "calls": [
                    {"call": "rename", "src": "d1/s1", "dst": "r0"},
                    {"call": "mkdir", "path": "d2/m1"},
                    {"call": "truncate", "inode": 1, "size": 6},
                    {"call": "rename", "src": "r0", "dst": "d2/s2"},
                    {"call": "fsyncdir", "path": "d2"},
                ],
            }
        )
        expected = {
            (ABSENT, b"AAAA", ABSENT),
            (ABSENT, b"AAAA\x00\x00", ABSENT),
            (ABSENT, b"AAAA", b"AAAA"),
            (ABSENT, b"AAAA\x00\x00", b"AAAA\x00\x00"),
        }
        res = enumerate_crash_point(log, 5, "relaxed", ["r0", "d2/s2", "d1/s1"])
        self.assertEqual(res.images, expected)

        # Pass forced later ops (#4, #5) before free earlier ops (#0, #1) directly.
        ops = log.micro_ops
        unsorted = World(
            crash_point=5,
            choices=((ops[4], None), (ops[5], None), (ops[0], None), (ops[1], None)),
        )
        self.assertEqual(
            observe(log, unsorted, ["r0", "d2/s2", "d1/s1"]),
            (ABSENT, b"AAAA", ABSENT),
        )

    def test_input_validation_M3_17_to_M3_20_with_allowed_twins(self):
        """Ensure invalid logs are rejected with OpLogError while each allowed twin passes."""
        cases = [
            (
                "unknown_top_level_key",
                {"setup": _base_setup(), "calls": [], "extra": 1},
                None,
                {"setup": _base_setup(), "calls": []},
            ),
            (
                "unknown_setup_key",
                {"setup": {"dirs": [], "files": {}, "extra": 1}, "calls": []},
                None,
                {"setup": _base_setup(), "calls": []},
            ),
            (
                "unknown_call_key",
                {"setup": _base_setup(), "calls": [{"call": "mkdir", "path": "d", "extra": 1}]},
                "0",
                {"setup": _base_setup(), "calls": [{"call": "mkdir", "path": "d"}]},
            ),
            (
                "missing_setup",
                {"calls": []},
                None,
                {"setup": _base_setup(), "calls": []},
            ),
            (
                "missing_calls",
                {"setup": _base_setup()},
                None,
                {"setup": _base_setup(), "calls": []},
            ),
            (
                "root_in_setup_dirs",
                {"setup": {"dirs": [""], "files": {}}, "calls": []},
                None,
                {"setup": _base_setup(dirs=["d"]), "calls": [{"call": "fsyncdir", "path": ""}]},
            ),
            (
                "root_in_setup_files",
                {"setup": {"dirs": [], "files": {"": _hex(b"A")}}, "calls": []},
                None,
                {"setup": _base_setup(files={"a": b"A"}), "calls": []},
            ),
            (
                "root_in_create",
                {"setup": _base_setup(), "calls": [{"call": "create", "path": "", "inode": 1}]},
                "0",
                {"setup": _base_setup(), "calls": [{"call": "create", "path": "a", "inode": 1}]},
            ),
            (
                "root_in_mkdir",
                {"setup": _base_setup(), "calls": [{"call": "mkdir", "path": ""}]},
                "0",
                {"setup": _base_setup(), "calls": [{"call": "mkdir", "path": "d"}]},
            ),
            (
                "root_in_unlink",
                {"setup": _base_setup(files={"a": b"1"}), "calls": [{"call": "unlink", "path": ""}]},
                "0",
                {"setup": _base_setup(files={"a": b"1"}), "calls": [{"call": "unlink", "path": "a"}]},
            ),
            (
                "root_in_rmdir",
                {"setup": _base_setup(dirs=["d"]), "calls": [{"call": "rmdir", "path": ""}]},
                "0",
                {"setup": _base_setup(dirs=["d"]), "calls": [{"call": "rmdir", "path": "d"}]},
            ),
            (
                "root_in_rename_src",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "rename", "src": "", "dst": "a"}],
                },
                "0",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "rename", "src": "a", "dst": "a"}],
                },
            ),
            (
                "root_in_rename_dst",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "rename", "src": "a", "dst": ""}],
                },
                "0",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "rename", "src": "a", "dst": "b"}],
                },
            ),
            (
                "missing_parent_create",
                {"setup": _base_setup(), "calls": [{"call": "create", "path": "no/a", "inode": 1}]},
                "0",
                {
                    "setup": _base_setup(),
                    "calls": [
                        {"call": "mkdir", "path": "no"},
                        {"call": "create", "path": "no/a", "inode": 1},
                    ],
                },
            ),
            (
                "missing_parent_mkdir",
                {"setup": _base_setup(), "calls": [{"call": "mkdir", "path": "no/sub"}]},
                "0",
                {
                    "setup": _base_setup(),
                    "calls": [
                        {"call": "mkdir", "path": "no"},
                        {"call": "mkdir", "path": "no/sub"},
                    ],
                },
            ),
            (
                "missing_parent_rename_dst",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "rename", "src": "a", "dst": "no/a"}],
                },
                "0",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [
                        {"call": "mkdir", "path": "no"},
                        {"call": "rename", "src": "a", "dst": "no/a"},
                    ],
                },
            ),
            (
                "non_bool_fail",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "fsync", "inode": 1, "fail": 1}],
                },
                "0",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "fsync", "inode": 1, "fail": True}],
                },
            ),
            (
                "empty_ack_token",
                {"setup": _base_setup(), "calls": [{"call": "ack", "token": ""}]},
                "0",
                {"setup": _base_setup(), "calls": [{"call": "ack", "token": "new"}]},
            ),
        ]
        for label, bad_raw, idx_text, good_raw in cases:
            with self.subTest(case=label):
                with self.assertRaises(OpLogError) as ctx:
                    load_oplog(bad_raw)
                if idx_text is not None:
                    self.assertIn(idx_text, str(ctx.exception))
                load_oplog(good_raw)

        # M3.5 self-rename and M3.20 write+truncate on unlinked inode are accepted.
        self_rename = load_oplog(
            {
                "setup": _base_setup(files={"a": b"OK"}),
                "calls": [{"call": "rename", "src": "a", "dst": "a"}],
            }
        )
        self.assertEqual(observed_images(self_rename, 1, "relaxed", ["a"]), {(b"OK",)})

        unlinked = load_oplog(
            {
                "setup": _base_setup(files={"a": b"ABCD"}),
                "calls": [
                    {"call": "unlink", "path": "a"},
                    {"call": "write", "inode": 1, "offset": 0, "data": _hex(b"ZZ")},
                    {"call": "truncate", "inode": 1, "size": 2},
                ],
            }
        )
        self.assertEqual(observed_images(unlinked, 3, "strict", ["a"]), {(b"ABCD",), (ABSENT,)})

    def test_oplog_validation_errors_name_call_index(self):
        """Ensure ill-formed logs raise OpLogError naming the offending call index."""
        bad_logs = [
            (
                "unknown_call",
                {"setup": _base_setup(), "calls": [{"call": "chmod", "path": "a"}]},
                "0",
            ),
            (
                "bad_inode_on_create",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "create", "path": "b", "inode": 1}],
                },
                "0",
            ),
            (
                "bad_hex",
                {
                    "setup": _base_setup(files={"a": b"1"}),
                    "calls": [{"call": "write", "inode": 1, "offset": 0, "data": {"hex": "ZZ"}}],
                },
                "0",
            ),
            (
                "fail_on_fsyncdir",
                {
                    "setup": _base_setup(dirs=["d"]),
                    "calls": [
                        {"call": "mkdir", "path": "d/e"},
                        {"call": "fsyncdir", "path": "d", "fail": True},
                    ],
                },
                "1",
            ),
            (
                "leading_slash_path",
                {
                    "setup": _base_setup(),
                    "calls": [{"call": "mkdir", "path": "/bad"}],
                },
                "0",
            ),
            (
                "rmdir_non_empty",
                {
                    "setup": _base_setup(dirs=["d"], files={"d/a": b"1"}),
                    "calls": [{"call": "rmdir", "path": "d"}],
                },
                "0",
            ),
        ]
        for label, raw, idx_text in bad_logs:
            with self.subTest(case=label):
                with self.assertRaises(OpLogError) as ctx:
                    load_oplog(raw)
                self.assertIn(idx_text, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
