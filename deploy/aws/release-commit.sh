#!/usr/bin/env bash
# Print the full commit id of a ref, but only if that commit is in the history
# of the release branch on origin. Anything else is refused, including a
# commit GitHub would serve by id from a fork or an unmerged pull request.
set -euo pipefail

ref="${1:-}"
branch="${RELEASE_BRANCH:-main}"

case "$ref" in
  *[!A-Za-z0-9._/-]* | -* | *..* | "")
    echo "Refusing '$ref': not a plain git ref." >&2
    exit 1 ;;
esac

if [ "$(git rev-parse --is-shallow-repository)" = "true" ]; then
  git fetch --quiet --unshallow origin
fi
git fetch --quiet origin "+refs/heads/$branch:refs/remotes/origin/$branch"
git fetch --quiet origin "$ref"
sha=$(git rev-parse --verify "FETCH_HEAD^{commit}")

if [ "${#ref}" -eq 40 ] && [ "$ref" != "$sha" ]; then
  echo "Refusing '$ref': origin served $sha instead." >&2
  exit 1
fi

if ! git merge-base --is-ancestor "$sha" "refs/remotes/origin/$branch"; then
  echo "Refusing $sha: it is not in the history of '$branch'." >&2
  exit 1
fi

echo "$sha"
