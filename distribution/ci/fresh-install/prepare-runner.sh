#!/usr/bin/env bash
# Turn a fresh GitHub-hosted Ubuntu 24.04 runner into a clean rootless Podman host, the way a
# delivered device is prepared: rootless Podman 4.9 + Quadlet under systemd --user, linger on.
# CI only: it uses sudo on the throwaway runner. Never run it on a real machine.
#
#   prepare-runner.sh [normal|large]
#
# large: also make room for multi-GB local image builds.
set -euo pipefail
disk_mode=${1:-normal}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
LOCK=$ROOT/distribution/releases/2026.12.30-rc1/lock.json
OUT=${RUNNER_TEMP:?}/fresh-out
mkdir -p "$OUT/logs"
user=$(id -un)
uid=$(id -u)
facts=$OUT/runner-facts.txt
: >"$facts"
fact() { printf '%s=%s\n' "$1" "$2" | tee -a "$facts"; }

. /etc/os-release
fact os "$PRETTY_NAME"
fact kernel "$(uname -r)"
fact arch "$(uname -m)"
[[ $ID == ubuntu && $VERSION_ID == 24.04 && $(uname -m) == x86_64 ]] || { echo 'not Ubuntu 24.04 x86_64' >&2; exit 1; }

# ---- packages: what the rootless Podman packages need on a delivered device ----------------
sudo apt-get update -qq >"$OUT/logs/prepare-apt.log" 2>&1
lock_podman=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["platform_packages"]["podman"])' "$LOCK")
# netavark + aardvark-dns: containers of one package reach each other by name (Ubuntu 24.04 only
# recommends aardvark-dns; a delivered device has both). Their versions decide the platform finding
# of the acceptance record, so they are pinned too: the lock's platform_packages when it records
# them, else packages.json "runner_packages" (the versions the reference machine runs).
read -r want_netavark want_aardvark < <(python3 -I -c '
import json, sys
lock = json.load(open(sys.argv[1])).get("platform_packages", {})
runner = json.load(open(sys.argv[2]))["runner_packages"]
print(lock.get("netavark", runner["netavark"]), lock.get("aardvark-dns", runner["aardvark-dns"]))' "$LOCK" "$HERE/packages.json")
[[ -n ${want_netavark:-} && -n ${want_aardvark:-} ]] || { echo 'no expected netavark or aardvark-dns version' >&2; exit 1; }
# Exactly these package versions (apt fails when one is not available).
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades \
  "podman=$lock_podman" "netavark=$want_netavark" "aardvark-dns=$want_aardvark" uidmap slirp4netns \
  fuse-overlayfs dbus-user-session git curl jq openssl python3 iproute2 >>"$OUT/logs/prepare-apt.log" 2>&1
have_podman=$(dpkg-query -W -f='${Version}' podman)
fact podman_package "$have_podman"
fact podman_lock "$lock_podman"
[[ $have_podman == "$lock_podman" ]] || { echo "podman $have_podman is installed, the lock records $lock_podman" >&2; exit 1; }
fact podman_matches_lock yes
fact podman_version "$(podman --version)"
have_netavark=$(dpkg-query -W -f='${Version}' netavark)
have_aardvark=$(dpkg-query -W -f='${Version}' aardvark-dns)
fact netavark_package "$have_netavark"
fact netavark_expected "$want_netavark"
fact aardvark_dns_package "$have_aardvark"
fact aardvark_dns_expected "$want_aardvark"
[[ $have_netavark == "$want_netavark" && $have_aardvark == "$want_aardvark" ]] || {
  echo "netavark $have_netavark and aardvark-dns $have_aardvark are installed, expected $want_netavark and $want_aardvark" >&2
  exit 1
}
fact network_packages_match yes
fact systemd_version "$(systemctl --version | head -n1)"
fact cgroup_fs "$(stat -fc %T /sys/fs/cgroup)"

# ---- rootless prerequisites --------------------------------------------------------------------
if ! grep -q "^$user:" /etc/subuid || ! grep -q "^$user:" /etc/subgid; then
  sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 "$user"
  fact subids added
else
  fact subids present
fi

# ---- container storage: the runner's big scratch disk, at the default path ----------------------
store=$HOME/.local/share/containers
mnt_free=0
if mountpoint -q /mnt; then mnt_free=$(df -BG --output=avail /mnt | tail -n1 | tr -dc 0-9); fi
root_free=$(df -BG --output=avail / | tail -n1 | tr -dc 0-9)
fact root_free_gb "$root_free"
fact mnt_free_gb "$mnt_free"
if ((mnt_free > 40)) && [[ ! -e $store || -z $(ls -A "$store" 2>/dev/null) ]]; then
  sudo mkdir -p /mnt/fresh-containers
  sudo chown "$user:$user" /mnt/fresh-containers
  mkdir -p "$store"
  sudo mount --bind /mnt/fresh-containers "$store"
  fact container_storage "scratch disk bind-mounted at the default path"
else
  fact container_storage "root disk (default)"
fi
if [[ $disk_mode == large ]] && ((mnt_free <= 40)); then
  # Preinstalled toolchains this job never uses (about 20-30 GB).
  sudo rm -rf /usr/share/dotnet /usr/local/lib/android /opt/ghc /usr/local/.ghcup /opt/hostedtoolcache/CodeQL
  fact root_free_gb_after_cleanup "$(df -BG --output=avail / | tail -n1 | tr -dc 0-9)"
fi

# Pulls of docker.io images try Google's public Docker Hub mirror first: digest pulls and, since
# Podman 4.9 uses a mirror for every pull unless pull-from-mirror says otherwise, tag pulls too
# (the FROM lines of local builds that name a tag). A digest pull gets exactly the recorded content
# from either source; a tag pull through the mirror gets what the mirror's copy of the tag names.
mkdir -p "$HOME/.config/containers/registries.conf.d"
cat >"$HOME/.config/containers/registries.conf.d/50-fresh-install-mirror.conf" <<'EOF'
[[registry]]
prefix = "docker.io"
location = "docker.io"

[[registry.mirror]]
location = "mirror.gcr.io"
EOF

# ---- systemd --user with linger -------------------------------------------------------------
sudo loginctl enable-linger "$user"
for _ in $(seq 1 60); do
  [[ -S /run/user/$uid/systemd/private ]] && break
  sleep 1
done
[[ -S /run/user/$uid/systemd/private ]] || { echo 'the user manager did not start' >&2; exit 1; }
export XDG_RUNTIME_DIR=/run/user/$uid
export DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus
{
  echo "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
  echo "DBUS_SESSION_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS"
} >>"$GITHUB_ENV"
# The user manager must settle within 30 s. "degraded" (a unit of the runner image failed) is let
# through here; checks.py fails the job for any failed user unit afterwards.
manager=''
for _ in $(seq 1 30); do
  if manager=$(systemctl --user is-system-running 2>/dev/null); then break; fi
  [[ $manager == degraded ]] && break
  sleep 1
done
fact user_manager "$manager"
[[ $manager == running || $manager == degraded ]] || { echo "the user manager is '$manager', not running" >&2; exit 1; }
systemctl --user start dbus.socket
fact linger "$(loginctl show-user "$user" -p Linger --value)"

# ---- rootless user namespaces (Ubuntu 24.04 AppArmor restriction) ----------------------------
if podman unshare true >"$OUT/logs/prepare-userns.log" 2>&1; then
  fact userns default
else
  sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0 >/dev/null
  podman unshare true
  fact userns "apparmor_restrict_unprivileged_userns=0"
fi
systemctl --user enable --now podman.socket >/dev/null
info=$(podman info --format '{{.Store.GraphRoot}} {{.Host.CgroupManager}} {{.Host.CgroupsVersion}} {{.Host.NetworkBackend}}')
read -r graph cgmanager cgv net <<<"$info"
[[ $graph == "$store/storage" ]] || { echo "container storage is not at the default path" >&2; exit 1; }
fact graphroot_default yes
fact cgroup_manager "$cgmanager"
fact cgroups "$cgv"
fact network_backend "$net"
[[ $cgmanager == systemd && $cgv == v2 ]] || { echo "cgroups: manager '$cgmanager', version '$cgv'; expected systemd, v2" >&2; exit 1; }
[[ $net == netavark ]] || { echo "network backend is '$net', not netavark" >&2; exit 1; }
[[ -e /usr/lib/systemd/user-generators/podman-user-generator ]] || { echo 'Quadlet generator missing' >&2; exit 1; }
fact quadlet present
containers=$(podman ps -aq)
fact containers_before "$(grep -c . <<<"$containers")"
[[ -z $containers ]] || { echo 'the runner already has containers; not a clean host' >&2; exit 1; }
[[ ! -d $HOME/.config/containers/systemd || -z $(ls -A "$HOME/.config/containers/systemd") ]] \
  || { echo 'the runner already has Quadlet units; not a clean host' >&2; exit 1; }
fact quadlets_before 0
echo 'runner prepared'
