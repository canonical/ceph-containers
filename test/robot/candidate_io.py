"""Run inside the pinned Ceph client. Keep one scratch object at a time."""
import json
import os
import sys
import time


DURATION = 3 * 60 * 60
WINDOW = 30
CHECKPOINT = 300
CYCLES = 25
SIZE = 64 * 1024


def require_absent(pool, name, missing):
    try:
        pool.stat(name)
    except missing:
        return
    raise RuntimeError(f"Expected {name} to be absent")


def exercise(pool, prefix, missing, cluster):
    completed = 0
    next_write = time.monotonic()
    for i in range(CYCLES):
        time.sleep(max(0, next_write - time.monotonic()))
        next_write = time.monotonic() + 1
        name = f"{prefix}-{i % 8}"
        require_absent(pool, name, missing)
        for operation in ("create", "overwrite"):
            data = os.urandom(SIZE)
            pool.write_full(name, data)
            if pool.read(name, SIZE + 1) != data:
                raise RuntimeError(f"Bad {operation} readback for {name}")
        if i == CYCLES // 2:
            # Check under load, while the updated object still exists.
            rc, raw, error = cluster.mon_command(
                '{"prefix":"status","format":"json"}', b"")
            if rc:
                raise RuntimeError(f"Ceph status failed: {error}")
            status = json.loads(raw)
        pool.remove_object(name)
        require_absent(pool, name, missing)
        completed += 1
    return dict(cycles=completed, status=status)


if __name__ == "__main__":
    import rados

    pool_name, fsid, prefix = sys.argv[1:]
    limits = dict(client_mount_timeout="10", rados_mon_op_timeout="10",
                  rados_osd_op_timeout="10")
    with rados.Rados(conffile="/etc/ceph/ceph.conf", conf=limits) as cluster:
        if cluster.get_fsid() != fsid:
            raise RuntimeError("Workload connected to a different cluster")
        with cluster.open_ioctx(pool_name) as pool:
            print(json.dumps(exercise(pool, prefix, rados.ObjectNotFound,
                                      cluster)))
