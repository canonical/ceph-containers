"""Read directory metadata as the collector without opening a crash report."""

import json
import os
import pwd
import stat
import subprocess


def directory(path):
    access = {
        "read": os.access(path, os.R_OK),
        "write": os.access(path, os.W_OK),
        "search": os.access(path, os.X_OK),
    }
    try:
        meta = os.stat(path)
    except OSError as error:
        return dict(access, error=error.strerror, directory=False)
    return dict(access, directory=stat.S_ISDIR(meta.st_mode),
                uid=meta.st_uid, gid=meta.st_gid,
                mode=f"{stat.S_IMODE(meta.st_mode):04o}")


if __name__ == "__main__":
    ceph = pwd.getpwnam("ceph")
    print(json.dumps({
        "uid": os.getuid(), "gid": os.getgid(),
        "ceph_uid": ceph.pw_uid, "ceph_gid": ceph.pw_gid,
        "crash_files": len(subprocess.check_output(
            ["find", "/var/lib/ceph/crash", "-type", "f", "-name", "meta",
             "-printf", "."])),
        "spool": directory("/var/lib/ceph/crash"),
        "posted": directory("/var/lib/ceph/crash/posted"),
    }))
