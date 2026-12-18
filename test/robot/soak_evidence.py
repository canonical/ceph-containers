"""Check the pinned identity, timing and I/O of one release test phase."""
import math

from candidate_io import CHECKPOINT, CYCLES, DURATION, WINDOW


def verify_samples(rows, expected, last, *, upgrade=False, reserved=()):
    """Require an upgrade observation or a full soak with fresh probes."""
    client = expected["client"]
    phase = "upgrade" if upgrade else client
    times = [0] if upgrade else range(0, DURATION + 1, CHECKPOINT)
    if len(rows) != len(times):
        raise ValueError(f"Incomplete {phase} evidence: "
                         f"expected {len(times)} samples, got {len(rows)}")
    objects = set(reserved)
    expected = expected.copy()
    for due, row in zip(times, rows):
        stamp = row.get("time")
        label = "upgraded" if upgrade else f"sample-{due}"
        where = f"{phase} evidence at {label}"
        if not (type(stamp) in (int, float) and math.isfinite(stamp)
                and stamp > last):
            raise ValueError(f"Invalid or unordered timestamp in {where}")
        elapsed = row.get("elapsed")
        if not (type(elapsed) in (int, float) and math.isfinite(elapsed)
                and elapsed >= due
                and (upgrade or elapsed < due + CHECKPOINT)):
            raise ValueError(f"Invalid elapsed time {elapsed!r} in {where}")
        if not upgrade:
            expected["cycles"] = due // WINDOW * CYCLES
        expected["phase"] = label
        for field, value in expected.items():
            if row.get(field) != value:
                raise ValueError(f"Unexpected {field} in {where}")
        if not row.get("object") or row["object"] in objects:
            raise ValueError(f"Missing or repeated object in {where}")
        if client == "rook":
            acting = row.get("acting", [])
            if (not isinstance(acting, list) or len(acting) != 3
                    or not all(type(i) is int and i >= 0 for i in acting)
                    or len(set(acting)) != 3):
                raise ValueError(f"Invalid Rook replica placement in {where}")
        objects.add(row["object"])
        last = stamp
    evidence = dict(fsid=expected["fsid"], first=rows[0]["time"], last=last,
                    samples=len(rows), elapsed=rows[-1]["elapsed"],
                    digest=expected["digest"])
    if upgrade:
        evidence["object"] = rows[0]["object"]
    else:
        evidence["cycles"] = rows[-1]["cycles"]
    return evidence
