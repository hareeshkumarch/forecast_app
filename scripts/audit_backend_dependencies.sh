#!/usr/bin/env bash
# With no argument: checks that backend/requirements.lock still satisfies
# requirements.txt, then audits every locked package for known advisories.
# With an image name: audits the Python packages installed in that image,
# optional models included, which is what production actually runs.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$root/backend"

if [ "$#" -gt 0 ]; then
  docker run --rm --entrypoint python "$1" -m pip freeze --all > "$tmp/image.txt"
  pip-audit -r "$tmp/image.txt" --no-deps --disable-pip --progress-spinner off
  exit 0
fi

cp requirements.lock "$tmp/fresh.lock"
uv pip compile -q --universal --python-version 3.12 --generate-hashes --no-header \
  requirements.txt -o "$tmp/fresh.lock"
if ! diff -u requirements.lock "$tmp/fresh.lock"; then
  echo "requirements.lock no longer matches requirements.txt. Regenerate it with:" >&2
  echo "  cd backend && uv pip compile --universal --python-version 3.12 --generate-hashes --no-header requirements.txt -o requirements.lock" >&2
  exit 1
fi

pip-audit -r requirements.lock --require-hashes --disable-pip --progress-spinner off
