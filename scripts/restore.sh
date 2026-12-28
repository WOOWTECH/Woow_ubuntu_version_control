#!/usr/bin/env bash
# restore — replay a host's state from its folder + a backup tar.
#
# Preconditions:
#   1. `ubuntu-skills/podman-host-bootstrap` has been run (podman, cockpit,
#      linger, subuid all present).
#   2. Backup tar exists at /tmp/backup-<host>.tar.zst (override with TAR=...).
#      Its sha256 will be verified against snapshot-manifest.md.
#   3. External secrets have been collected — run scripts/list-secrets.sh first.
#
# The host folder is a neutralized public copy (placeholders such as <redacted>, <user>, ~, 192.0.2.x,
# example.com): a file from it is never installed over a real one, and a unit that still has placeholders
# is not installed at all. The script then ends with exit status 4 and lists those units, to be copied
# from the private backup of the source host. The non-zero status is meant: it is the refusal that stops a
# caller from treating such a restore as complete. A folder without install-list.md clones nothing (a message
# says so) and the restore goes on.
#
# Usage:
#   restore.sh <host-folder>
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

host_dir_arg="${1:?usage: restore.sh <host-folder>}"
repo_root="$(dirname "$here")"
host_dir="$repo_root/$host_dir_arg"
[ -d "$host_dir" ] || { echo "Not found: $host_dir" >&2; exit 1; }

host_name="$(basename "$host_dir")"
default_tar="/tmp/backup-${host_name}.tar.zst"
TAR="${TAR:-$default_tar}"

echo "═══ restore ═══"
echo "host_dir : $host_dir"
echo "tar      : $TAR"
echo

# ── 1. Preflight — expect ubuntu-skills bootstrap already done
echo "[1/6] preflight"
for bin in podman podman-compose git curl zstd tar; do
  command -v "$bin" >/dev/null || { echo "  ! missing $bin — run ubuntu-skills/podman-host-bootstrap first" >&2; exit 1; }
done
echo "  ↳ ok"

# ── 2. Verify backup tar
mf="$host_dir/snapshot-manifest.md"
if [ ! -f "$TAR" ]; then
  echo "[2/6] tar missing: $TAR"
  echo "  Expected sha256:"
  grep -m1 '^| sha256 |' "$mf" 2>/dev/null || echo "  (no manifest)"
  echo "  Copy the tar there and re-run, or set TAR=/path/to/tar."
  exit 2
fi
echo "[2/6] verifying tar"
have=$(sha256sum "$TAR" | awk '{print $1}')
want=$(awk -F'|' '/^\| sha256 \|/{gsub(/ /,"",$3); print $3; exit}' "$mf" 2>/dev/null || echo "")
if [ -n "$want" ] && [ "$have" != "$want" ]; then
  echo "  ! sha256 mismatch"
  echo "    have $have"
  echo "    want $want"
  exit 3
fi
echo "  ↳ ok ($have)"

# ── 3. Re-clone the code repos listed in install-list.md, then extract the tar
# Clone first: step 3a restores .env and compose files into some of these folders, and git clone
# refuses a folder that already has files in it.
# Rows: | ~/<path> | <remote> | <branch> | <commit> |  (columns 1 and 2 once the pipes are blanked)
echo "[3/6] cloning the listed repositories, then extracting"
list="$host_dir/install-list.md"
if [ ! -f "$list" ] || [ ! -r "$list" ]; then
  # without this check awk failed quietly here and set -e with pipefail ended the restore with status 2
  echo "  ! $list is missing or unreadable: no repositories cloned; clone them by hand if the host needs them" >&2
else
  awk '/^\| ~\// {gsub(/\|/," "); print $1, $2}' "$list" \
    | while read -r rel remote; do
        [ -z "${rel:-}" ] && continue
        dir="${HOME}/${rel#\~/}"   # the escaped tilde is literal; an unescaped one would expand to $HOME
        if [ -d "$dir/.git" ] || [ "$remote" = "-" ] || [ -z "$remote" ]; then
          continue
        fi
        if [ -e "$dir" ] && [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
          echo "  ! $dir already has files but no .git: not cloned; clone $remote there by hand" >&2
        elif git clone "$remote" "$dir" 2>/dev/null; then
          echo "  ↳ cloned $remote → $dir"
        else
          echo "  ! git clone $remote → $dir failed" >&2
        fi
      done
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
tar --zstd -xf "$TAR" -C "$tmp"

# 3a. Restore user files by copying each entry back to its absolute source
# (the tar was made with absolute paths — tar preserves them).
# Only the pgdumps/podman-volumes subdirs are relative and need special handling.
for p in "$HOME/.config/systemd/user" "$HOME/.cloudflared" "$HOME/ha-config" \
         "$HOME/matter-server-data"; do
  src="${tmp}${p}"
  if [ -d "$src" ]; then
    mkdir -p "$p"
    cp -a "$src/." "$p/"
    echo "  ↳ restored $p"
  fi
done
# Individual .env files: same trick
find "$tmp" -name .env -o -name .claude-oauth.env -o -name docker-compose.yml -o -name run-host.sh 2>/dev/null | while read -r f; do
  rel="${f#$tmp}"
  mkdir -p "$(dirname "$rel")"
  cp -f "$f" "$rel"
  chmod 600 "$rel" 2>/dev/null || true
  echo "  ↳ restored $rel"
done

# ── 4. Restore podman volumes (from the exported tars)
echo "[4/6] restoring podman volumes"
if [ -d "$tmp/podman-volumes" ]; then
  for vt in "$tmp/podman-volumes/"*.tar; do
    [ -f "$vt" ] || continue
    vname="$(basename "$vt" .tar)"
    if ! podman volume exists "$vname" 2>/dev/null; then
      podman volume create "$vname" >/dev/null
    fi
    podman volume import "$vname" "$vt" 2>/dev/null && echo "  ↳ ${vname}"
  done
fi

# ── 5. Pull images and start each compose stack (the repositories were cloned in step 3)
echo "[5/6] deploying services"
# For every compose file discovered, run `podman-compose up -d`.
# Order matters: cf-tunnel & webgui first, then apps, then vibe-kanban.
run_compose() {
  local dir="$1"
  [ -f "$dir/docker-compose.yml" ] || return 0
  echo "  ↳ compose up in $dir"
  (cd "$dir" && podman-compose up -d 2>&1 | tail -3)
}
for d in Woow_cloudflare_tunnel_webgui Woow_immich_docker_compose_all \
         Woow_n8n_docker_compose_all Woow_ha_ai_mcp \
         hermes_deploy/hermes/podman vibe-kanban-stack; do
  full="$HOME/$d"
  [ -d "$full" ] && run_compose "$full"
done

# ── 6. Install systemd user units
# The repository copies are neutralized, so they never replace a unit that is already installed (restored
# from the backup tar in step 3a, or there before), and a copy that still has a placeholder is not
# installed: <word>, a documentation address (192.0.2.x, 198.51.100.x, 203.0.113.x, 2001:db8:),
# example.com/net/org, or a path that starts with ~.
echo "[6/6] enabling systemd user units"
placeholders='<[a-z][a-z-]*>|(^|[^0-9])(192[.]0[.]2|198[.]51[.]100|203[.]0[.]113)[.][0-9]|2001:[dD][bB]8:'
placeholders="$placeholders"'|example[.](com|net|org)|(^|[^[:alnum:]_.~-])~(/|$|[^[:alnum:]_.-])'
units="$HOME/.config/systemd/user"
mkdir -p "$units"
systemctl --user daemon-reload
not_installed=()
for f in "$host_dir/systemd-units/"*.service; do
  [ -f "$f" ] || continue
  unit="$(basename "$f")"
  if [ -e "$units/$unit" ] || [ -L "$units/$unit" ]; then
    echo "  ↳ ${unit}: keeping the installed copy (from the backup tar or already there)"
  elif grep -Eq "$placeholders" "$f"; then
    echo "  ! ${unit}: not installed, the repository copy still has placeholders" >&2
    not_installed+=("$unit")
    continue
  else
    cp "$f" "$units/$unit"
    echo "  ↳ ${unit}: installed from the repository copy"
  fi
  systemctl --user enable "$unit" 2>/dev/null || true
done
systemctl --user daemon-reload

echo
if [ "${#not_installed[@]}" -gt 0 ]; then
  {
    echo "═══ restore incomplete ═══"
    echo "Not installed: ${#not_installed[@]} unit(s) whose only copy here is the neutralized repository copy:"
    printf '  %s\n' "${not_installed[@]}"
    echo "Copy them from the private backup of the source host into $units/,"
    echo "then run systemctl --user daemon-reload and enable them, then scripts/verify.sh $host_dir_arg."
  } >&2
  exit 4
fi
echo "═══ restore done ═══"
echo "Next: bash scripts/verify.sh $host_dir_arg"
