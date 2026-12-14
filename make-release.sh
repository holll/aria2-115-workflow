#!/bin/bash
# Run in a clean, committed repository. Package only committed files.
set -euo pipefail
cd -- "$(dirname -- "$0")"
git rev-parse --is-inside-work-tree >/dev/null
[[ -z $(git status --porcelain --untracked-files=normal) ]] || { echo 'Commit changes before packaging' >&2; exit 1; }
mkdir -p dist
git archive --format=tar.gz --prefix=aria2-115-workflow/ -o dist/aria2-115-workflow.tar.gz HEAD
(cd dist && sha256sum aria2-115-workflow.tar.gz > aria2-115-workflow.tar.gz.sha256)
echo "Release assets created in dist/"
