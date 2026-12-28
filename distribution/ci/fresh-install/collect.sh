#!/usr/bin/env bash
# After a package run: mask every credential the run generated, collect diagnostics, scrub the
# logs, then print them. The logs are public (workflow logs and artifacts of a public repo):
#   - every podman secret value, the credential keys of the env files and the MCP admins'
#     /data/config.json credentials, and every password inside a URL under any key, are registered
#     with ::add-mask::, one command per line of each value (GitHub masks only the first line of a
#     multi-line value), and replaced by *** in the log files before anything is printed or
#     uploaded (credentials.py);
#   - the logs leave the artifact directory first and come back only when the file scrub has
#     exited 0: if the scrub fails, or the step stops before it has finished, no log is printed or
#     uploaded;
#   - until the masks are registered, the console shows nothing but the mask commands and the
#     line "masked N generated credential values (M single-line masks)": the guard
#     (credentials.py guard) withholds any other line and then fails the step, and no log is
#     printed or kept;
#   - IPv4 addresses other than 127.0.0.1 become <ip> and the runner's host names become
#     <runner-host> in every log; journal and container logs also lose long mixed-case tokens
#     (replaced by ***);
#   - if any credential source cannot be read, no log is printed or kept (the step fails);
#   - the environment is never printed, podman inspect is never dumped (env-type secrets).
# CI only (throwaway runner).
set -uo pipefail
PKG=${1:?usage: collect.sh <package-id>}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
OUT=${RUNNER_TEMP:?}/fresh-out
VALUES=$RUNNER_TEMP/credential-values # outside the artifact directory; never printed
mkdir -p "$OUT/logs" "$VALUES"
chmod 700 "$VALUES"
# Staged outside the artifact directory (never uploaded) until the scrub has passed.
if ! STAGE=$(mktemp -d "$RUNNER_TEMP/collect-stage.XXXXXX") || ! mv -T "$OUT/logs" "$STAGE/logs"; then
  rm -rf -- "$OUT/logs"
  echo 'collect.sh: the logs could not be staged for the scrub: none printed or kept' >&2
  exit 1
fi
LOGS=$STAGE/logs
uid=$(id -u)

withhold() { # no log is printed or kept: result.json and the step list stay
  mkdir -p "$RUNNER_TEMP/withheld-logs"
  mv "$LOGS" "$RUNNER_TEMP/withheld-logs/"
  exit 1
}

# ---- 1. credential values, then one mask command per line of each value -------------------------
read_credentials() { # prints mask commands and the summary only; the guard checks that
  local i=0 name c
  : >"$VALUES/unreadable"
  while read -r name; do
    [[ -n $name ]] || continue
    i=$((i + 1))
    if ! podman secret inspect --showsecret --format '{{.SecretData}}' "$name" >"$VALUES/secret-$i" 2>/dev/null; then
      printf 'podman secret %s\n' "$name" >>"$VALUES/unreadable"
    fi
  done < <(podman secret ls --format '{{.Name}}')
  while read -r c; do
    [[ -n $c ]] || continue
    if ! podman exec "$c" cat /data/config.json >"$VALUES/config-$c.json" 2>/dev/null; then
      printf '/data/config.json of %s\n' "$c" >>"$VALUES/unreadable"
    fi
  done < <(podman ps -a --format '{{.Names}}' | grep -- '-mcp-admin$')
  python3 -I "$HERE/credentials.py" values "$VALUES" "$HOME/.config" >"$VALUES/list" &&
    python3 -I "$HERE/credentials.py" masks "$VALUES/list"
}
if ! read_credentials 2>&1 | python3 -I "$HERE/credentials.py" guard; then
  withhold
fi
mapfile -t unreadable <"$VALUES/unreadable"

# ---- 2. diagnostics (no environment, no inspect dumps) ----------------------------------------
{
  echo '== podman ps -a'
  podman ps -a --format '{{.Names}}\t{{.ImageID}}\t{{.Image}}\t{{.Status}}'
  echo '== podman images'
  podman images --format '{{.Repository}}:{{.Tag}}\t{{.ID}}\t{{.Size}}'
  echo '== podman volumes / networks / secrets (names only)'
  podman volume ls --format '{{.Name}}'
  podman network ls --format '{{.Name}}'
  podman secret ls --format '{{.Name}}'
  echo '== Quadlet files'
  ls -l "$HOME/.config/containers/systemd"
  echo '== user units'
  ls -l "$HOME/.config/systemd/user"
  systemctl --user list-units --all --plain --no-legend --no-pager | grep -v -E '^(sys-|dev-|proc-)' | head -n 300
  echo '== disk'
  df -h / /mnt
  free -m
} >"$LOGS/diagnostics.log" 2>&1
units=()
for f in "$HOME"/.config/containers/systemd/*.container; do
  [[ -e $f ]] && units+=("$(basename "${f%.container}").service")
done
for f in "$HOME"/.config/systemd/user/*.service "$HOME"/.config/systemd/user/*.timer; do
  [[ -e $f ]] && units+=("$(basename "$f")")
done
# journalctl --user-unit run through sudo matches root's UID, not the runner user's: match the
# user manager's unit field and the user's UID explicitly (container output included: conmon
# runs in the unit's cgroup).
for u in "${units[@]}"; do
  sudo journalctl --no-pager -o short-iso -n 300 "_UID=$uid" "_SYSTEMD_USER_UNIT=$u" >"$LOGS/journal-$u.log" 2>&1
done
while read -r c; do
  [[ -n $c ]] || continue
  podman logs --tail 300 "$c" >"$LOGS/container-$c.log" 2>&1
done < <(podman ps -a --format '{{.Names}}')
# Container networking messages of this user (netavark, aardvark-dns).
sudo journalctl --no-pager -o short-iso "_UID=$uid" | grep -i -E 'aardvark|netavark' | tail -n 200 \
  >"$LOGS/journal-container-network.log"

# ---- 3. scrub (credentials.py scrub); a failed scrub prints and keeps no log ----------------------
if ! python3 -I "$HERE/credentials.py" scrub "$VALUES/list" "$LOGS" \
  "$(hostname -f 2>/dev/null)" "$(hostname)" "$(hostname -s)"; then
  echo 'collect.sh: the file scrub did not exit 0: logs withheld (not printed, not kept)' >&2
  withhold
fi
if ((${#unreadable[@]})); then
  # Something generated a credential this step could not read: its value might be in the logs
  # unmasked. Keep only result.json and the step list; print no log.
  printf 'cannot read %s: logs withheld (not printed, not kept)\n' "${unreadable[@]}" >&2
  withhold
fi

# ---- 4. the scrubbed logs back into the artifact directory, then print ---------------------------
if ! mv -T "$LOGS" "$OUT/logs"; then
  rm -rf -- "$OUT/logs" # anything there now was written after the staging, never scrubbed
  echo 'collect.sh: the scrubbed logs could not be put back: none printed or kept' >&2
  withhold
fi
LOGS=$OUT/logs
for f in "$LOGS"/*.log; do
  [[ -e $f ]] || continue
  echo "::group::$(basename "$f") (last 250 lines)"
  tail -n 250 "$f"
  echo '::endgroup::'
done
echo "artifact for $PKG: $(find "$OUT" -type f | wc -l) files"
