#!/usr/bin/env bash
# CI only: prepare the throwaway GitHub-hosted runner for the VM end-to-end run.
# Frees disk space, enables KVM for the runner user, installs QEMU, OVMF, the
# cloud-init seed tool and the disk tools, and picks the work folders (written to
# GITHUB_ENV as WORK, WORK2 and RESULTS).
set -euo pipefail

echo '::group::Free disk space (preinstalled toolchains this job never uses)'
df -h / /mnt 2>/dev/null || df -h /
for path in /usr/share/dotnet /usr/local/lib/android /opt/ghc /usr/local/.ghcup /opt/hostedtoolcache/CodeQL \
            /usr/local/share/boost /usr/share/swift /usr/local/share/powershell /usr/local/share/chromium \
            /usr/local/lib/node_modules /opt/microsoft /opt/google /opt/az /usr/lib/jvm /usr/lib/mono \
            /opt/hostedtoolcache/go /opt/hostedtoolcache/PyPy /opt/hostedtoolcache/Ruby /usr/local/julia* \
            /usr/share/miniconda /usr/local/aws-cli /usr/local/aws-sam-cli; do
  if [ -e "$path" ]; then
    sudo rm -rf "$path"
  fi
done
if command -v docker >/dev/null; then
  sudo docker system prune --all --force >/dev/null 2>&1 || true
fi
sudo swapoff -a 2>/dev/null || true
sudo rm -f /mnt/swapfile /swapfile 2>/dev/null || true
df -h / /mnt 2>/dev/null || df -h /
echo '::endgroup::'

echo '::group::KVM for the runner user'
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm4all.rules >/dev/null
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
sleep 2
ls -l /dev/kvm
if [ ! -r /dev/kvm ] || [ ! -w /dev/kvm ]; then
  echo '::error::/dev/kvm is not usable on this runner'
  exit 1
fi
echo '::endgroup::'

echo '::group::Packages: QEMU, OVMF, cloud-init seed tool, disk tools'
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -qq
sudo apt-get install -y -qq --no-install-recommends qemu-system-x86 qemu-utils ovmf cloud-image-utils \
  e2fsprogs gdisk fdisk dosfstools zstd openssh-client util-linux parted btrfs-progs gpgv \
  ubuntu-cloudimage-keyring >/dev/null
qemu-system-x86_64 --version | head -n 1
ls -l /usr/share/OVMF/OVMF_CODE_4M.fd /usr/share/OVMF/OVMF_VARS_4M.fd
if ! sudo modprobe btrfs 2>/dev/null; then
  echo 'btrfs is not loadable; installing the extra kernel modules of the running kernel'
  sudo apt-get install -y -qq "linux-modules-extra-$(uname -r)" >/dev/null
  sudo modprobe btrfs
fi
grep -w btrfs /proc/filesystems
sudo modprobe loop 2>/dev/null || true
echo '::endgroup::'

# WORK: the file system with the most free space (build disk, captured image, device disks);
# WORK2: the other one (raw copy of the build disk, the verify work folder).
best=""
best_free=0
other=""
for candidate in /mnt "${RUNNER_TEMP:-/tmp}"; do
  if [ -d "$candidate" ]; then
    free=$(df --output=avail -B1G "$candidate" | tail -n 1 | tr -d ' ')
    if [ "$free" -gt "$best_free" ]; then
      other=$best
      best=$candidate
      best_free=$free
    else
      other=$candidate
    fi
  fi
done
[ -n "$other" ] || other=$best
work="$best/vme2e"
work2="$other/vme2e2"
if [ "$work2" = "$best/vme2e2" ]; then
  echo '::warning::only one file system is available for the work folders'
fi
sudo mkdir -p "$work" "$work2"
sudo chown "$(id -u):$(id -g)" "$work" "$work2"
results="${RUNNER_TEMP:-/tmp}/vme2e-results"
mkdir -p "$results/logs"
{
  echo "WORK=$work"
  echo "WORK2=$work2"
  echo "RESULTS=$results"
} >> "$GITHUB_ENV"
echo "work folder: $work (${best_free} GiB free); second work folder: $work2 ($(df --output=avail -B1G "$work2" | tail -n 1 | tr -d ' ') GiB free)"
nproc
free -g
