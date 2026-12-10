#!/usr/bin/env bash
# Build and validate the release before creating/pushing a tag.
set -Eeuo pipefail

VERSION="${1:-}"
if [[ -z "$VERSION" ]]; then
    echo "Usage: ./publish.sh 0.4.1" >&2
    exit 2
fi

if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([a-zA-Z0-9.+-]*)?$ ]]; then
    echo "Invalid version: $VERSION" >&2
    exit 2
fi

if [[ "$(git branch --show-current)" != "main" ]]; then
    echo "Release must be prepared from the main branch." >&2
    exit 1
fi
if [[ -n "$(git status --porcelain)" ]]; then
    echo "Working tree must be clean before preparing a release." >&2
    exit 1
fi

# Keep this pin aligned with the minimum-core checkout in tests.yml.
CORE_COMMIT="d892a6c6d3f474e0dcf338211edfae65bd5f57a0"
TEMP_DIR="$(mktemp -d)"
RELEASE_COMMIT_CREATED=0

cleanup() {
    local status=$?
    if [[ "$RELEASE_COMMIT_CREATED" -eq 0 ]] && \
       ! git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null 2>&1; then
        git checkout -- fsresourcetree/__init__.py >/dev/null 2>&1 || true
    fi
    rm -rf "$TEMP_DIR"
    exit "$status"
}
trap cleanup EXIT

echo "Fetching origin state before release preparation"
git fetch origin main --tags
if [[ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]]; then
    echo "Local main must be exactly synchronized with origin/main." >&2
    exit 1
fi
if git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null 2>&1; then
    echo "Tag v$VERSION already exists locally." >&2
    exit 1
fi
REMOTE_TAGS="$(git ls-remote --tags origin "refs/tags/v$VERSION")"
if [[ -n "$REMOTE_TAGS" ]]; then
    echo "Tag v$VERSION already exists on origin." >&2
    exit 1
fi

echo "Preparing fsresource-tree $VERSION"

# pyproject.toml obtains its dynamic version from this single source.
python3 - "$VERSION" <<'PY'
from pathlib import Path
import re
import sys

path = Path("fsresourcetree/__init__.py")
source = path.read_text(encoding="utf-8")
pattern = re.compile(r'^__version__ = "[^"]+"if updated == source:
    raise SystemExit("Requested release version is already the current version.")
path.write_text(updated, encoding="utf-8")
PY

echo "[1/7] Build the pinned generic-core wheel"
mkdir -p "$TEMP_DIR/core-dist"
python3 -m pip wheel --no-deps --wheel-dir "$TEMP_DIR/core-dist" \
    "git+https://github.com/specter327/resourcetree.git@$CORE_COMMIT"
CORE_WHEELS=( "$TEMP_DIR"/core-dist/resourcetree-*.whl )
if [[ "${#CORE_WHEELS[@]}" -ne 1 ]]; then
    echo "Expected exactly one generic-core wheel, found: ${CORE_WHEELS[*]}" >&2
    exit 1
fi
python3 -m pip install --no-deps --force-reinstall "${CORE_WHEELS[0]}"

echo "[2/7] Refresh installed package metadata and run the complete test suite"
python3 -m pip install --no-deps --force-reinstall .
python3 -m pytest -q

echo "[3/7] Run the public end-to-end demonstration"
python3 examples/complete_demo.py

echo "[4/7] Build and inspect wheel and sdist"
git diff --check
rm -rf dist build
python3 -m build --sdist --wheel
python3 -m twine check dist/*

echo "[5/7] Install and verify both artifacts in isolated environments"
python3 scripts/verify_distribution.py --core-wheel "${CORE_WHEELS[0]}"

echo "[7/7] Commit and tag only after every validation succeeds"
git add fsresourcetree/__init__.py
git commit -m "Release $VERSION"
RELEASE_COMMIT_CREATED=1
git tag -a "v$VERSION" -m "fsresource-tree $VERSION"

git push origin main
git push origin "v$VERSION"
python3 -m twine upload dist/*

echo "Published fsresource-tree $VERSION"
, re.MULTILINE)
if len(pattern.findall(source)) != 1:
    raise SystemExit("Expected exactly one __version__ declaration.")
updated = pattern.sub(f'__version__ = "{sys.argv[1]}"', source, count=1)
if updated == source:
    raise SystemExit("Requested release version is already the current version.")
path.write_text(updated, encoding="utf-8")
PY

echo "[1/6] Refresh installed package metadata and run the complete test suite"
python3 -m pip install --no-deps --force-reinstall .
python3 -m pytest -q

echo "[2/6] Run the public end-to-end demonstration"
python3 examples/complete_demo.py

echo "[3/6] Build and inspect wheel and sdist"
git diff --check
rm -rf dist build
python3 -m build --sdist --wheel
python3 -m twine check dist/*

echo "[4/6] Build the pinned generic-core wheel"
mkdir -p "$TEMP_DIR/core-dist"
python3 -m pip wheel --no-deps --wheel-dir "$TEMP_DIR/core-dist" \
    "git+https://github.com/specter327/resourcetree.git@$CORE_COMMIT"
CORE_WHEELS=( "$TEMP_DIR"/core-dist/resourcetree-*.whl )
if [[ "${#CORE_WHEELS[@]}" -ne 1 ]]; then
    echo "Expected exactly one generic-core wheel, found: ${CORE_WHEELS[*]}" >&2
    exit 1
fi

echo "[5/6] Install and verify both artifacts in isolated environments"
python3 scripts/verify_distribution.py --core-wheel "${CORE_WHEELS[0]}"

echo "[6/6] Commit and tag only after every validation succeeds"
git add fsresourcetree/__init__.py
git commit -m "Release $VERSION"
RELEASE_COMMIT_CREATED=1
git tag -a "v$VERSION" -m "fsresource-tree $VERSION"

git push origin main
git push origin "v$VERSION"
python3 -m twine upload dist/*

echo "Published fsresource-tree $VERSION"
