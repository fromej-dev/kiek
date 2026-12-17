#!/usr/bin/env bash
# Kiek over-the-air updater. Installed as /usr/local/sbin/kiek-update and
# run as root by kiek-update.service (from the remote's Update button, Claude,
# or the nightly timer). Pulls the git repo, deploys, checks that Kiek comes
# back up, and rolls back automatically if it doesn't.
set -uo pipefail

SRC=/opt/kiek-src
APP=/opt/kiek
STATE=/var/lib/kiek
STATUS=$STATE/update-status.json
[[ -f /etc/default/kiek ]] && . /etc/default/kiek
PORT="${KIEK_PORT:-8080}"
RUN_USER="${KIEK_USER:-pi}"
FORCE=0; [[ "${1:-}" == "--force" ]] && FORCE=1
# --check (or a fresh "check <time>" request from Kiek) only fetches and reports the newest version.
CHECK_ONLY=0; [[ "${1:-}" == "--check" ]] && CHECK_ONLY=1
REQ="$(head -c 64 "$STATE/update-request" 2>/dev/null || true)"
if [[ "$REQ" =~ ^check\ ([0-9]+) ]] && (( $(date +%s) - BASH_REMATCH[1] < 300 )); then CHECK_ONLY=1; fi
LATEST=""  # newest commit on the remote, same format as VERSION; set after fetching

status() {  # state, message
  local ver; ver="$(cat "$APP/VERSION" 2>/dev/null || echo unknown)"
  KIEK_LATEST="$LATEST" KIEK_MODE="$([[ $CHECK_ONLY -eq 1 ]] && echo check || echo update)" \
  python3 - "$1" "$2" "$ver" "$STATUS" >"$STATUS.tmp" <<'PY'
import json, os, sys, time
st = {"state": sys.argv[1], "message": sys.argv[2], "version": sys.argv[3], "time": int(time.time()),
      "mode": os.environ["KIEK_MODE"]}
try:  # keep what the last fetch found
    old = json.load(open(sys.argv[4]))
    st.update({k: old[k] for k in ("latest", "checked") if k in old})
except Exception:
    pass
if os.environ.get("KIEK_LATEST"):
    st.update(latest=os.environ["KIEK_LATEST"], checked=st["time"])
print(json.dumps(st))
PY
  chmod 644 "$STATUS.tmp"; mv "$STATUS.tmp" "$STATUS"
  echo "[$1] $2"
}

deploy() {
  rsync -a --delete --exclude __pycache__ "$SRC/kiek/" "$APP/"
  git -C "$SRC" log -1 --format='%h · %s · %cs' >"$APP/VERSION"
  install -m 755 "$SRC/update.sh" /usr/local/sbin/kiek-update.new
  install -m 755 "$SRC/overscan.sh" /usr/local/sbin/kiek-overscan 2>/dev/null || true
  systemctl restart kiek
}

healthy() {
  for _ in $(seq 1 45); do
    sleep 1
    curl -fsS -m 2 "http://127.0.0.1:$PORT/api/info" >/dev/null 2>&1 && return 0
  done
  return 1
}

main() {
mkdir -p "$STATE"
if [[ ! -d "$SRC/.git" ]]; then
  status not_configured "Updates aren't set up yet. Reinstall with KIEK_REPO=<your repo url> (see README)."
  exit 0
fi
cd "$SRC"
git config --global --add safe.directory "$SRC" 2>/dev/null || true

status checking "Checking for updates…"
if ! git fetch --quiet origin 2>/tmp/kiek-fetch.err; then
  status error "Couldn't reach the update server: $(tail -1 /tmp/kiek-fetch.err)"
  exit 1
fi
OLD="$(git rev-parse HEAD)"
NEW="$(git rev-parse '@{u}')"
LATEST="$(git log -1 --format='%h · %s · %cs' "$NEW")"
if [[ "$OLD" == "$NEW" && $FORCE -eq 0 ]]; then
  status up_to_date "Already up to date"
  exit 0
fi

if [[ "$NEW" == "$(cat "$STATE/bad-commit" 2>/dev/null)" && $FORCE -eq 0 ]]; then
  status rolled_back "Skipped $(git log -1 --format='%h: %s' "$NEW"): it failed to start before. Push a fix to try again."
  exit 0
fi
if [[ $CHECK_ONLY -eq 1 ]]; then
  status available "New version available: $(git log -1 --format='%h: %s' "$NEW")"
  exit 0
fi

CHANGED="$(git diff --name-only "$OLD" "$NEW")"
status updating "Installing $(git log -1 --format='%h: %s' "$NEW")…"
git reset --quiet --hard "$NEW"

if grep -qx "install.sh" <<<"$CHANGED"; then
  echo "install.sh changed: re-running the installer"
  SUDO_USER="$RUN_USER" KIEK_REPO_SKIP=1 bash "$SRC/install.sh" --from-update || true
fi
deploy

if healthy; then
  mv -f /usr/local/sbin/kiek-update.new /usr/local/sbin/kiek-update 2>/dev/null || true
  status updated "Updated to $(git log -1 --format='%h: %s')"
else
  echo "New version didn't start; rolling back to $OLD"
  journalctl -u kiek -n 40 --no-pager >"$STATE/failed-update.log" 2>&1 || true
  echo "$NEW" >"$STATE/bad-commit"
  git reset --quiet --hard "$OLD"
  rm -f /usr/local/sbin/kiek-update.new
  deploy
  if healthy; then
    status rolled_back "The new version didn't start, so the Pi went back to the previous one. Details: $STATE/failed-update.log"
  else
    status error "Kiek isn't starting even after rolling back. Check: journalctl -u kiek"
  fi
fi
}

# Wrapped in main so bash reads the whole script before running it (the file may be replaced during an update).
main "$@"
exit $?
