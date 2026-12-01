#!/bin/bash

# Release script for Tar1090 Aircraft Tracker
# Usage: ./scripts/release.sh <version> [summary]
#
# Moves everything under "## [Unreleased]" in both CHANGELOG.md files into a
# new "## [<version>] - <date>" section (add categorised entries under
# Unreleased before releasing), bumps tar1090/config.yaml, commits, tags and
# pushes main and the tag. The optional summary becomes the first line of the
# new section and of the commit message.

set -euo pipefail

if [ $# -lt 1 ]; then
    echo "Usage: $0 <version> [summary]"
    echo "Example: $0 1.0.4 'Added new feature X'"
    exit 1
fi

VERSION=$1
SUMMARY=${2:-}
CHANGELOGS=(CHANGELOG.md tar1090/CHANGELOG.md)
FILES=(tar1090/config.yaml "${CHANGELOGS[@]}")

cd "$(git rev-parse --show-toplevel)"

# Version parsing and comparison live in one place, used by this script, the
# CI workflow and the push-time check.
CHECK_VERSION="$PWD/.github/scripts/check_version.py"
if [ ! -f "$CHECK_VERSION" ]; then
    echo "❌ Missing $CHECK_VERSION; run this from a full checkout."
    exit 1
fi

if ! python3 "$CHECK_VERSION" --is-semver "$VERSION"; then
    echo "❌ Version must look like 1.2.3, got: $VERSION"
    exit 1
fi

if [ "$(git rev-parse --abbrev-ref HEAD)" != "main" ]; then
    echo "❌ Releases are made from main; check it out first."
    exit 1
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "❌ Working tree has uncommitted changes; commit or stash them first."
    exit 1
fi
if git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null; then
    echo "❌ Tag v$VERSION already exists."
    exit 1
fi

CURRENT_VERSION=$(sed -n 's/^version: "\([^"]*\)".*/\1/p' tar1090/config.yaml | head -n1)
if [ -z "$CURRENT_VERSION" ]; then
    echo "❌ tar1090/config.yaml has no version line."
    exit 1
fi
if ! python3 "$CHECK_VERSION" --is-semver "$CURRENT_VERSION"; then
    echo "❌ tar1090/config.yaml version $CURRENT_VERSION is not x.y.z."
    exit 1
fi
if ! python3 "$CHECK_VERSION" --semver-gt "$VERSION" "$CURRENT_VERSION"; then
    echo "❌ Version $VERSION must be newer than config.yaml's $CURRENT_VERSION."
    exit 1
fi

NEWEST_TAG=$(python3 "$CHECK_VERSION" --newest-tag)
if [ -n "$NEWEST_TAG" ] && ! python3 "$CHECK_VERSION" --semver-gt "$VERSION" "$NEWEST_TAG"; then
    echo "❌ Version $VERSION must be newer than the newest tag v$NEWEST_TAG."
    exit 1
fi

for f in "${CHANGELOGS[@]}"; do
    if grep -Fq "## [$VERSION]" "$f"; then
        echo "❌ $f already has a '## [$VERSION]' section."
        exit 1
    fi
done

for f in "${CHANGELOGS[@]}"; do
    if ! grep -q '^## \[Unreleased\]' "$f"; then
        echo "❌ $f has no '## [Unreleased]' heading."
        exit 1
    fi
done

echo "🚀 Preparing release $VERSION..."

# Update version in config.yaml via a temp file (portable, no .bak)
echo "📝 Updating version in config.yaml..."
tmp=$(mktemp)
sed "s/^version: \".*\"/version: \"$VERSION\"/" tar1090/config.yaml > "$tmp"
cat "$tmp" > tar1090/config.yaml
rm -f "$tmp"

# Turn the Unreleased section into the new release section
DATE=$(date +%Y-%m-%d)
for f in "${CHANGELOGS[@]}"; do
    echo "📋 Updating $f..."
    tmp=$(mktemp)
    # ENVIRON, not -v: -v mangles backslash escapes in the summary
    HEADING="## [$VERSION] - $DATE" SUMMARY="$SUMMARY" awk '
        !done && /^## \[Unreleased\]/ {
            print; print ""; print ENVIRON["HEADING"]
            if (ENVIRON["SUMMARY"] != "") { print ""; print ENVIRON["SUMMARY"] }
            done = 1; next
        }
        { print }
    ' "$f" > "$tmp"
    cat "$tmp" > "$f"
    rm -f "$tmp"
done

# Git operations: stage only the files this script changed
echo "📦 Committing changes..."
git add -- "${FILES[@]}"
git commit -m "🔖 Release version $VERSION

${SUMMARY:-Version $VERSION release}"

echo "🏷️  Creating git tag..."
git tag -a "v$VERSION" -m "Release version $VERSION"

echo "⬆️  Pushing to remote..."
git push origin HEAD:main
git push origin "v$VERSION"

echo "✅ Release $VERSION completed!"
REPO_URL=$(git remote get-url origin | sed -e 's#^git@github.com:#https://github.com/#' -e 's#\.git$##')
echo "🌐 Check: $REPO_URL/releases"
