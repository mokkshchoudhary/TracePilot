#!/usr/bin/env bash
set -u

if (($# < 2)); then
  echo "usage: expect-exit.sh EXPECTED_STATUS COMMAND [ARG ...]" >&2
  exit 2
fi
expected=$1
shift
set +e
"$@"
actual=$?
set -e
if [[ "$actual" -ne "$expected" ]]; then
  echo "expected exit $expected, got $actual" >&2
  exit 1
fi
echo "Observed expected exit code $expected."
