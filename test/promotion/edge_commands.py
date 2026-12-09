"""Replace release API calls and inject a registry write failure locally."""
import json
import os
from pathlib import Path
import sys


def fake_docker(root, args):
    with (root / "docker-calls").open("a") as log:
        print(json.dumps(args), file=log)
    action = args[0]
    if action == "image":
        action = "inspect"
    elif action == "run":
        action = args[3]
    fault = os.environ["EDGE_TEST_SMOKE_FAULT"]
    if action == "inspect":
        print("False" if fault == "label" else "True")
    elif action == "dpkg-query":
        print("19.2.4" if fault == "package" else "19.2.3-0ubuntu0.24.04.3")
    elif action == "ceph":
        version = "19.2.4" if fault == "version" else "19.2.3"
        print(f"ceph version {version} (fixture)")
    elif action != "pull":
        sys.exit(f"unexpected Docker operation: {action}")
    # Even plausible output must not be accepted from a failed command.
    if action == fault:
        sys.exit(f"injected {action} failure")


def main():
    tool, *args = sys.argv[1:]
    root = Path(os.environ["EDGE_FIXTURE_DIR"])
    if tool == "docker":
        fake_docker(root, args)
        return
    if tool == "crane":
        assert args[0] in ("manifest", "tag")
        assert args[1].startswith("127.0.0.1:")
        if args[0] == "tag":
            with (root / "tag-writes").open("a") as log:
                print(args[-1], file=log)
            missing = root / "fail-tag"
            if missing.exists() and args[-1] == "squid-edge":
                missing.unlink()
                sys.exit("injected edge tag write failure")
        crane = os.environ["EDGE_REAL_CRANE"]
        os.execv(crane, [crane, *args])

    verb = args[1]
    with (root / "gh-calls").open("a") as log:
        print(verb, file=log)
    assert tool == "gh" and args[0] == "release" and args[2]
    state = root / "draft.json"
    if verb == "view":
        if not state.exists():
            sys.exit("release not found")
        print(state.read_text())
    elif verb == "create":
        assert not state.exists()
        assert {"--draft", "--prerelease", "--latest=false"} <= set(args)
        commit = args[args.index("--target") + 1]
        notes = Path(args[args.index("--notes-file") + 1]).read_text()
        (root / "receipt.md").write_text(notes)
        state.write_text(json.dumps({"isDraft": True,
                                     "targetCommitish": commit}))
    elif verb == "upload":
        assert state.exists()
        assert all(Path(file).stat().st_size for file in args[3:-1])
        if (root / "fail-upload").exists():
            sys.exit("injected inventory upload failure")
    else:
        sys.exit(f"unexpected release operation: {verb}")


if __name__ == "__main__":
    main()
