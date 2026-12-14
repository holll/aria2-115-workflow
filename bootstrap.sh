#!/bin/bash
# Online installer for public GitHub releases. No credentials needed.
set -euo pipefail
umask 077
repo='holll/aria2-115-workflow'
version=latest
usage() {
  cat <<'EOF'
Usage: bash bootstrap.sh [--version latest|vX.Y.Z] [installer options...]
Examples:
  bash bootstrap.sh --dry-run
  bash bootstrap.sh --version v1.1.2 --restart-workflow
Requires root, Bash, curl, Python 3.11+ and SHA256 utilities.
Installer options are forwarded to install.sh.
EOF
}
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
if [[ ${1:-} == --version ]]; then
  [[ $# -ge 2 ]] || { echo 'Missing release version' >&2; exit 2; }
  version=$2
  shift 2
fi
[[ $version == latest || $version =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'Invalid release version' >&2; exit 2; }
[[ $(id -u) == 0 ]] || { echo 'Run as root (sudo bash bootstrap.sh)' >&2; exit 1; }
for cmd in curl python3 sha256sum mktemp; do command -v "$cmd" >/dev/null || { echo "Missing dependency: $cmd" >&2; exit 1; }; done
python3 -c 'import sys,tomllib; assert sys.version_info >= (3,11)'
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
asset=aria2-115-workflow.tar.gz
if [[ $version == latest ]]; then
  base="https://github.com/$repo/releases/latest/download"
else
  base="https://github.com/$repo/releases/download/$version"
fi
fetch() {
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --connect-timeout 15 --max-time 300 --retry 3 --retry-delay 2 \
    --output "$2" "$1"
}
echo "Downloading $repo ($version)..."
fetch "$base/$asset" "$tmp/$asset"
fetch "$base/$asset.sha256" "$tmp/$asset.sha256"
# Only accept a single valid checksum for the exact asset; do not trust manifest paths.
python3 - "$tmp" "$asset" <<'PY'
import hashlib, pathlib, re, sys
root=pathlib.Path(sys.argv[1]); asset=sys.argv[2]
lines=(root/(asset+".sha256")).read_text(encoding="ascii").splitlines()
if len(lines)!=1: raise SystemExit("Invalid checksum manifest")
match=re.fullmatch(r"([a-fA-F0-9]{64}) [ *]"+re.escape(asset),lines[0])
if not match: raise SystemExit("Invalid checksum manifest")
with (root/asset).open("rb") as f:
    digest=hashlib.file_digest(f,"sha256").hexdigest()
if digest!=match[1].lower(): raise SystemExit("Release checksum mismatch")
print("SHA256 checksum: OK")
PY
# Extract only ordinary files and directories inside a fresh private directory.
python3 - "$tmp" "$asset" <<'PY'
import pathlib, shutil, sys, tarfile
root=pathlib.Path(sys.argv[1]); destination=root/"extract"; destination.mkdir(mode=0o700)
with tarfile.open(root/sys.argv[2], "r:gz") as archive:
    seen=set(); total=0
    for i,m in enumerate(archive):
        parts=pathlib.PurePosixPath(m.name).parts
        if i>=5000 or not parts or parts[0]!="aria2-115-workflow" or ".." in parts or "\\" in m.name or not (m.isdir() or m.isfile()):
            raise SystemExit("Unsafe release archive member")
        path=destination.joinpath(*parts)
        if path in seen: raise SystemExit("Duplicate release archive member")
        seen.add(path); total+=m.size
        if total>64*1024*1024: raise SystemExit("Release archive is too large")
        if m.isdir(): path.mkdir(parents=True,exist_ok=True,mode=0o700)
        else:
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            with archive.extractfile(m) as src,path.open("xb") as dst: shutil.copyfileobj(src,dst)
            path.chmod(0o700 if m.mode&0o111 else 0o600)
    if not (destination/"aria2-115-workflow"/"install.sh").is_file():
        raise SystemExit("Missing installation entry point")
PY
echo "Running installer..."
# Existing settings and database remain untouched by the bootstrapper.
bash "$tmp/extract/aria2-115-workflow/install.sh" "$@"
