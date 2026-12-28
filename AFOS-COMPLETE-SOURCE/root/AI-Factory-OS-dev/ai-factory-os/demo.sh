#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
umask 077
DEMO_STATE="$(mktemp -d "/tmp/ai-factory-demo.XXXXXX")"
printf 'Demo state: %s\n' "$DEMO_STATE"
./af --state "$DEMO_STATE" project calculator-demo --goal "Improve a small Python calculator with tests"
# No user-submitted task. The planner fixture creates the first one.
./af --state "$DEMO_STATE" run --once
./af --state "$DEMO_STATE" run --once
./af --state "$DEMO_STATE" status
printf '\nDemo files preserved in %s\n' "$DEMO_STATE"
