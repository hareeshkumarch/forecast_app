#!/usr/bin/env bash
# Builds the backend's Docker context from a working directory cluttered the way
# a workstation is, then lists what COPY . . would put in the image and fails if
# local configuration, credentials, environments, storage or caches got in, or
# if anything the image runs is missing.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp -R "$root/backend/." "$work/"
mkdir -p "$work/.venv/bin" "$work/venv" "$work/storage/uploads" "$work/storage/exports" \
  "$work/.pytest_cache" "$work/.mypy_cache" "$work/.ruff_cache" "$work/app/__pycache__" \
  "$work/migrations/__pycache__" "$work/tests" "$work/.idea"
echo "LLM_API_KEY=sk-local" > "$work/.env"
echo "SUPABASE_JWT_SECRET=local" > "$work/.env.production"
echo "SECRET=1" > "$work/secrets.env"
echo "SECRET=1" > "$work/app/.env"
echo "date,value" > "$work/storage/uploads/customer.csv"
touch "$work/.venv/bin/python" "$work/app/__pycache__/main.cpython-312.pyc" \
  "$work/storage/dev.db" "$work/dump.rdb" "$work/notes.txt"

if ! build="$(
  printf 'FROM busybox\nCOPY . /ctx\nRUN cd /ctx && find . -mindepth 1 | sort\n' \
    | DOCKER_BUILDKIT=1 docker build --no-cache --progress=plain -f - "$work" 2>&1
)"; then
  echo "!! the context build failed:" >&2
  echo "$build" | tail -20 >&2
  exit 1
fi
listing="$(sed -n 's/^#[0-9]* [0-9.]* \(\.\/.*\)$/\1/p' <<<"$build")"

status=0
for forbidden in ./.env ./.env.production ./secrets.env ./app/.env ./.venv ./venv ./storage \
  ./.pytest_cache ./.mypy_cache ./.ruff_cache ./app/__pycache__ ./migrations/__pycache__ \
  ./tests ./.idea ./dump.rdb ./notes.txt ./Dockerfile ./.dockerignore; do
  if grep -qx -- "$forbidden" <<<"$listing"; then
    echo "!! $forbidden reached the build context" >&2
    status=1
  fi
done
for required in ./app/main.py ./app/database/seed.py ./migrations/env.py ./alembic.ini \
  ./entrypoint.sh ./requirements.txt ./requirements-optional.txt; do
  if ! grep -qx -- "$required" <<<"$listing"; then
    echo "!! $required is missing from the build context" >&2
    status=1
  fi
done
if ! grep -q '^\./migrations/versions/.*\.py$' <<<"$listing"; then
  echo "!! no migration versions reached the build context" >&2
  status=1
fi

[ "$status" -eq 0 ] && echo "backend image context is clean ($(wc -l <<<"$listing") entries)"
exit "$status"
