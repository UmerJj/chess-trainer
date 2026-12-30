#!/bin/sh
# Builds the online version and puts it on the gh-pages branch, which GitHub Pages serves.
# Your checked-out files and current branch stay as they are. Run from Git Bash: sh online/publish.sh
set -e
cd "$(dirname "$0")/.."
python online/build.py
export GIT_INDEX_FILE="$(git rev-parse --absolute-git-dir)/index-pages"
rm -f "$GIT_INDEX_FILE"
git --work-tree=dist add -A -f . 2>/dev/null
tree=$(git write-tree)
rm -f "$GIT_INDEX_FILE"
git fetch -q origin gh-pages 2>/dev/null && parent="-p FETCH_HEAD" || parent=""
commit=$(git commit-tree "$tree" $parent -m "Online version built from $(git rev-parse --short HEAD)")
git push origin "$commit:refs/heads/gh-pages"
