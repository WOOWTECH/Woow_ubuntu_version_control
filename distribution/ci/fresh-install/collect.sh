#!/usr/bin/env bash
# After a package run: mask every credential the run generated, collect diagnostics, scrub the
# logs, then print them. The logs are public (workflow logs and artifacts of a public repo):
#   - every podman secret value, the credential keys of the env files and the MCP admins'
#     /data/config.json credentials are registered with ::add-mask:: and replaced by *** in
#     the log files before anything is printed or uploaded;
#   - IPv4 addresses other than 127.0.0.1 become <ip> and the runner's host names become
#     <runner-host> in every log; journal and container logs also lose long mixed-case tokens
#     (replaced by ***);
#   - if any credential source cannot be read, no log is printed or kept (the step fails);
#   - the environment is never printed, podman inspect is never dumped (env-type secrets).
# CI only (throwaway runner).
set -uo pipefail
PKG=${1:?usage: collect.sh <package-id>}
OUT=${RUNNER_TEMP:?}/fresh-out
LOGS=$OUT/logs
VALUES=$RUNNER_TEMP/credential-values # outside the artifact directory; never printed
mkdir -p "$LOGS" "$VALUES"
chmod 700 "$VALUES"
uid=$(id -u)
unreadable=()

# ---- 1. credential values ------------------------------------------------------------------------
i=0
while read -r name; do
  [[ -n $name ]] || continue
  i=$((i + 1))
  if ! podman secret inspect --showsecret --format '{{.SecretData}}' "$name" >"$VALUES/secret-$i" 2>/dev/null; then
    unreadable+=("podman secret $name")
  fi
done < <(podman secret ls --format '{{.Name}}')
while read -r c; do
  [[ -n $c ]] || continue
  if ! podman exec "$c" cat /data/config.json >"$VALUES/config-$c.json" 2>/dev/null; then
    unreadable+=("/data/config.json of $c")
  fi
done < <(podman ps -a --format '{{.Names}}' | grep -- '-mcp-admin$')
python3 -I - "$VALUES" "$HOME/.config" <<'EOF' >"$VALUES/list"
import json, re, sys
from pathlib import Path
values = set()
def add(text):
    text = str(text)
    for v in [text.strip(), *text.splitlines()]:
        v = v.strip()
        if len(v) >= 8:
            values.add(v)
root = Path(sys.argv[1])
for f in root.glob('secret-*'):
    add(f.read_text(errors='replace'))
def walk(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                walk(v)
            elif v and re.search(r'pass|token|secret|key|jwt|cookie|salt', str(k), re.I):
                add(v)
    elif isinstance(obj, list):
        for v in obj:
            walk(v)
for f in root.glob('config-*.json'):
    try:
        walk(json.loads(f.read_text()))
    except ValueError:
        pass
for env in Path(sys.argv[2]).glob('*/*.env'):
    for line in env.read_text(errors='replace').splitlines():
        m = re.match(r'([A-Za-z_][A-Za-z0-9_]*)=(.*)$', line)
        if m and re.search(r'PASS|SECRET|TOKEN|_KEY|SALT|COOKIE', m[1]) and m[2].strip():
            add(m[2])
for v in sorted(values, key=len, reverse=True):
    print(json.dumps(v))
EOF
python3 -I -c '
import json, sys
for line in open(sys.argv[1]):
    print("::add-mask::" + json.loads(line))' "$VALUES/list"
echo "masked $(wc -l <"$VALUES/list") generated credential values"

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

# ---- 3. scrub, then print ----------------------------------------------------------------------
python3 -I - "$VALUES/list" "$LOGS" "$(hostname -f 2>/dev/null)" "$(hostname)" "$(hostname -s)" <<'EOF'
import json, re, sys
from pathlib import Path
values = [json.loads(line) for line in open(sys.argv[1])]
hosts = sorted({h for h in sys.argv[3:] if len(h) >= 4}, key=len, reverse=True)
IPV4 = re.compile(r'(?<![0-9.])(?!127\.0\.0\.1(?![0-9]))(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9.])')
TOKEN = re.compile(r'(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])')
for path in Path(sys.argv[2]).rglob('*'):
    if not path.is_file():
        continue
    data = path.read_bytes().decode('utf-8', errors='replace')
    clean = data
    for v in values:
        clean = clean.replace(v, '***')
    for h in hosts:
        clean = clean.replace(h, '<runner-host>')
    clean = IPV4.sub('<ip>', clean)
    if path.name.startswith(('journal-', 'container-')):
        clean = TOKEN.sub('***', clean)
    if clean != data:
        path.write_text(clean)
EOF
if ((${#unreadable[@]})); then
  # Something generated a credential this step could not read: its value might be in the logs
  # unmasked. Keep only result.json and the step list; print no log.
  mkdir -p "$RUNNER_TEMP/withheld-logs"
  mv "$LOGS" "$RUNNER_TEMP/withheld-logs/"
  printf 'cannot read %s: logs withheld (not printed, not kept)\n' "${unreadable[@]}" >&2
  exit 1
fi
for f in "$LOGS"/*.log; do
  [[ -e $f ]] || continue
  echo "::group::$(basename "$f") (last 250 lines)"
  tail -n 250 "$f"
  echo '::endgroup::'
done
echo "artifact for $PKG: $(find "$OUT" -type f | wc -l) files"
