"""Tri-state and single-model verdict records (docs/MODEL.md M8.2, M8.3, M8.7)."""

from dataclasses import dataclass
import re

from blackoutpy.enumerate import PropertyVerdict


@dataclass(frozen=True)
class VerdictRecord:
    """Immutable verdict summary for one property."""

    text: str
    status: str
    exhaustive: bool
    failing_model: str | None = None
    failing_verdict: PropertyVerdict | None = None
    sampled_crash_points: tuple[tuple[str, int, int, int], ...] = ()
    total_worlds_checked: int = 0
    total_world_count: int = 0
    shrink_hit_cap: bool = False
    shrink_cap: int | None = None

    def __post_init__(self):
        if self.status not in ("SAFE", "DEPENDS ON FILESYSTEM", "UNSAFE", "NO FAILURE FOUND"):
            raise ValueError(f"invalid VerdictRecord status {self.status!r}")
        if not self.exhaustive and re.search(r"\bSAFE\b", self.text):
            raise ValueError("sampled search can never produce a SAFE verdict")


def _tag_sampled(model, sampled_cps):
    return tuple((model, k, checked, total) for k, checked, total in sampled_cps)


def single(model_verdict):
    """Build a VerdictRecord for a single-model PropertyVerdict (M8.2, M8.3, M8.7)."""
    sampled = _tag_sampled(model_verdict.model, model_verdict.sampled_crash_points)
    if model_verdict.status == "FAIL":
        text = f"UNSAFE under {model_verdict.model}"
        if not model_verdict.exhaustive:
            text += " (found by sampling)"
        return VerdictRecord(
            text=text,
            status="UNSAFE",
            exhaustive=model_verdict.exhaustive,
            failing_model=model_verdict.model,
            failing_verdict=model_verdict,
            sampled_crash_points=sampled,
            total_worlds_checked=model_verdict.total_worlds_checked,
            total_world_count=model_verdict.total_world_count,
        )
    if model_verdict.status == "PASS-exhaustive":
        return VerdictRecord(
            text=f"SAFE under {model_verdict.model}",
            status="SAFE",
            exhaustive=True,
            sampled_crash_points=(),
            total_worlds_checked=model_verdict.total_worlds_checked,
            total_world_count=model_verdict.total_world_count,
        )
    return VerdictRecord(
        text=f"NO FAILURE FOUND in {model_verdict.total_worlds_checked} sampled worlds (not a proof)",
        status="NO FAILURE FOUND",
        exhaustive=False,
        sampled_crash_points=sampled,
        total_worlds_checked=model_verdict.total_worlds_checked,
        total_world_count=model_verdict.total_world_count,
    )


def combine(strict, relaxed):
    """Combine strict and relaxed PropertyVerdicts per M8.2, M8.3, and M8.7."""
    if strict.model != "strict" or relaxed.model != "relaxed":
        raise ValueError("combine() expects a 'strict' verdict followed by a 'relaxed' verdict")
    all_exhaustive = strict.exhaustive and relaxed.exhaustive
    sampled = _tag_sampled("strict", strict.sampled_crash_points) + _tag_sampled(
        "relaxed", relaxed.sampled_crash_points
    )
    total_checked = strict.total_worlds_checked + relaxed.total_worlds_checked
    total_count = strict.total_world_count + relaxed.total_world_count

    if strict.status == "FAIL":
        text = "UNSAFE" if strict.exhaustive else "UNSAFE (found by sampling)"
        return VerdictRecord(
            text=text,
            status="UNSAFE",
            exhaustive=all_exhaustive,
            failing_model="strict",
            failing_verdict=strict,
            sampled_crash_points=sampled,
            total_worlds_checked=total_checked,
            total_world_count=total_count,
        )
    if relaxed.status == "FAIL":
        if strict.status == "PASS-sampled":
            text = (
                "fails under relaxed; no failure found under strict in "
                f"{strict.total_worlds_checked} sampled worlds (not a proof)"
            )
        elif relaxed.exhaustive:
            text = "DEPENDS ON FILESYSTEM"
        else:
            text = "DEPENDS ON FILESYSTEM (found by sampling)"
        return VerdictRecord(
            text=text,
            status="DEPENDS ON FILESYSTEM",
            exhaustive=all_exhaustive,
            failing_model="relaxed",
            failing_verdict=relaxed,
            sampled_crash_points=sampled,
            total_worlds_checked=total_checked,
            total_world_count=total_count,
        )
    if all_exhaustive:
        return VerdictRecord(
            text="SAFE",
            status="SAFE",
            exhaustive=True,
            sampled_crash_points=(),
            total_worlds_checked=total_checked,
            total_world_count=total_count,
        )
    return VerdictRecord(
        text=f"NO FAILURE FOUND in {total_checked} sampled worlds (not a proof)",
        status="NO FAILURE FOUND",
        exhaustive=False,
        sampled_crash_points=sampled,
        total_worlds_checked=total_checked,
        total_world_count=total_count,
    )


def exit_code_for_verdicts(verdicts):
    """Return 1 on any failure, 3 on any sampled/non-exhaustive non-failure, else 0."""
    if any(rec.failing_verdict is not None for rec in verdicts.values()):
        return 1
    if any(not rec.exhaustive or rec.status == "NO FAILURE FOUND" for rec in verdicts.values()):
        return 3
    return 0
