#!/bin/sh
#
# Rebuild the dataset and publish it to the web directory.
#
# Two directories are involved and they must stay separate:
#
#   SOURCE  this repository, wherever you unpacked it. Holds the code and the
#           raw Bureau CSVs. The build writes its output into ./site/data/.
#   DEST    the directory Apache serves. Receives a copy of ./site/ and
#           nothing else.
#
# Building straight into DEST would mean a failed build leaves a half-written
# seasons.json being served, so the build happens here and is copied only once
# it has succeeded.
#
# The script finds SOURCE from its own location, so it works wherever the
# repository lives and needs no editing when you move it.
#
# DEST defaults to <home>/public_html/WEATHER with symlinks resolved, because
# rsync on mysteron will not traverse the public_html symlink. Override it:
#
#     WEATHER_DEST=/some/other/dir ./deploy.sh
#
# Usage:  ./deploy.sh [--no-silo]
#
set -e

REPO="$(cd "$(dirname "$0")" && pwd -P)"

# readlink -f resolves public_html to its real path on the fileserver and keeps
# working if that volume is ever migrated. It prints nothing for a broken link,
# which the directory check below then catches.
if [ -n "$WEATHER_DEST" ]; then
    DEST="$WEATHER_DEST"
else
    WEB="$(readlink -f "$HOME/public_html" || true)"
    if [ -z "$WEB" ] || [ ! -d "$WEB" ]; then
        echo "deploy: $HOME/public_html does not resolve to a directory." >&2
        echo "deploy: set WEATHER_DEST to the directory Apache serves." >&2
        exit 1
    fi
    DEST="$WEB/WEATHER"
fi

echo "deploy: source $REPO"
echo "deploy: dest   $DEST"

mkdir -p "$DEST"

cd "$REPO"
python3 -m pipeline.build "$@"

# Guard against publishing an empty directory if the build ever succeeds
# without writing anything.
if [ ! -s site/data/seasons.json ]; then
    echo "deploy: site/data/seasons.json is missing or empty; not publishing." >&2
    exit 1
fi

rsync -a --delete site/ "$DEST"/
echo "deploy: published $(date -u '+%Y-%m-%d %H:%M:%SZ')"
