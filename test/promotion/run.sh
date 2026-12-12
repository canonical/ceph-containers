#!/usr/bin/env bash
# Run the same release validation suites locally and on GitHub Actions.
set -euo pipefail
cd "$(dirname "$0")/../.."
if (( $# == 0 )); then
    set -- --outputdir "$(mktemp -d)"
fi
exec uvx --with pyyaml==6.0.3 --from robotframework==7.5.1 robot \
    "$@" test/promotion test/robot/tentacle_revision.robot \
    test/robot/rook_smoke_mock.robot
