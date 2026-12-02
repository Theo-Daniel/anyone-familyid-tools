#!/usr/bin/env bash
set -euo pipefail
umask 077
fail() { echo "ERROR: $*" >&2; exit 1; }
[[ $# -eq 8 ]] || fail 'Internal helper: expected eight arguments.'
[[ $EUID -eq 0 ]] || fail 'Must run as root.'
SECRET_KEY=$1 PUBLIC_ID=$2 CFG=$3 KEYDIR=$4 OWNER=$5 GROUP=$6 BIN=$7 DEFAULTS=$8
FAMILY_ID=$(cat -- "$PUBLIC_ID")
TARGET_KEY="$KEYDIR/$(basename -- "$SECRET_KEY")"
[[ "$FAMILY_ID" =~ ^[A-Za-z0-9+/]{43}$ && "$SECRET_KEY" == *.secret_family_key ]] || fail 'Invalid family key or ID format.'
[[ -f "$SECRET_KEY" && -f "$CFG" && ! -L "$CFG" && -d "$KEYDIR" && ! -L "$KEYDIR" ]] || fail 'Invalid configuration or key directory.'
[[ "$OWNER" != root && "$GROUP" != root ]] || fail 'Expected unprivileged relay account.'
EXISTING_IDS=$(awk 'tolower($1)=="familyid" {print $2}' "$CFG")
[[ -z "$EXISTING_IDS" ]] || fail 'Existing FamilyId requires manual review.'
[[ ! -e "$TARGET_KEY" && ! -L "$TARGET_KEY" ]] || fail 'Target key already exists.'
CANDIDATE=$(mktemp "${CFG}.candidate.XXXXXX")
STAGED_KEY=''
KEY_CREATED=0
COMMITTED=0
cleanup() {
    rm -f -- "$CANDIDATE"
    if [[ -n "$STAGED_KEY" ]]; then rm -f -- "$STAGED_KEY"; fi
    if (( KEY_CREATED && ! COMMITTED )); then rm -f -- "$TARGET_KEY"; fi
}
trap cleanup EXIT
cp -a -- "$CFG" "$CANDIDATE"
printf '\nFamilyId %s\n' "$FAMILY_ID" >> "$CANDIDATE"
# Validate syntax before installing the key; this is not runtime certificate validation.
"$BIN" --defaults-anonrc "$DEFAULTS" -f "$CANDIDATE" --verify-config
STAGED_KEY=$(mktemp "$KEYDIR/.family-key-stage.XXXXXX")
install -o "$OWNER" -g "$GROUP" -m 600 -- "$SECRET_KEY" "$STAGED_KEY"
# Do not overwrite any key, even if the target appeared after the initial check.
ln -- "$STAGED_KEY" "$TARGET_KEY"
KEY_CREATED=1
rm -f -- "$STAGED_KEY"
STAGED_KEY=''
runuser -u "$OWNER" -- test -r "$TARGET_KEY"
mv -fT -- "$CANDIDATE" "$CFG"
COMMITTED=1
echo 'PASS: Family configuration installed'
