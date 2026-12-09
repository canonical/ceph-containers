"""Replace release API calls and inject a registry write failure locally."""
import json
import os
from pathlib import Path
import sys


def main():
    tool, *args = sys.argv[1:]
    root = Path(os.environ["EDGE_FIXTURE_DIR"])
    if tool == "crane":
        assert args[0] in ("manifest", "tag")
        assert args[1].startswith("127.0.0.1:")
        if args[0] == "tag":
            with (root / "tag-writes").open("a") as log:
                print(args[-1], file=log)
            missing = root / "fail-tag"
            if missing.exists() and args[-1] == "tentacle-edge":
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
