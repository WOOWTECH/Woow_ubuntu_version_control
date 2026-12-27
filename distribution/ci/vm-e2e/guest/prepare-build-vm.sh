#!/usr/bin/env bash
# CI only, inside the build VM, as root: turn the Ubuntu 24.04 cloud image into what a
# fresh Ubuntu 24.04 Desktop install looks like to the golden-image tools.
#
#   layout         the cloud image has a separate /boot partition; a desktop install has one
#                  EFI system partition and one ext4 root. Copy /boot into the root file system,
#                  reinstall GRUB for it, delete the /boot partition (reboot afterwards).
#   check-layout   print the layout after the reboot
#   desktop        ubuntu-desktop-minimal, NetworkManager managing every device (netplan default of the
#                  desktop installer), graphical target (reboot afterwards)
#   check-desktop  print the desktop and network state after the reboot
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
[ "$(id -u)" = 0 ] || { echo 'run as root' >&2; exit 1; }

layout() {
  local bootsrc disk part
  if ! bootsrc=$(findmnt -n -o SOURCE /boot); then
    echo '/boot is already on the root file system'
    return 0
  fi
  part=$(basename "$bootsrc")
  disk=/dev/$(lsblk -no PKNAME "$bootsrc")
  local number
  number=$(cat "/sys/class/block/$part/partition")
  echo "moving /boot from $bootsrc (partition $number of $disk) into the root file system"
  umount /boot/efi
  umount /boot
  mkdir -p /run/oldboot
  mount -o ro "$bootsrc" /run/oldboot
  cp -a /run/oldboot/. /boot/
  umount /run/oldboot
  # drop the /boot line from fstab (the ESP line for /boot/efi stays)
  sed -i -E '/^[^#[:space:]]+[[:space:]]+\/boot[[:space:]]/d' /etc/fstab
  mount /boot/efi
  # Cloud images try to boot without an initramfs first (root=PARTUUID); a desktop install always
  # uses one, which also carries the NVMe driver of the device VM.
  rm -f /etc/default/grub.d/40-force-partuuid.cfg
  grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=ubuntu --uefi-secure-boot --no-nvram
  update-grub
  # The signed GRUB reads EFI/ubuntu/grub.cfg first: it must find /boot/grub on the root file system.
  local uuid stub=/boot/efi/EFI/ubuntu/grub.cfg
  uuid=$(findmnt -n -o UUID /)
  if ! grep -q "$uuid" "$stub" || ! grep -q "/boot/grub" "$stub"; then
    printf "search.fs_uuid %s root\nset prefix=(\$root)'/boot/grub'\nconfigfile \$prefix/grub.cfg\n" "$uuid" > "$stub"
  fi
  sgdisk --delete="$number" "$disk"
  partx -d --nr "$number" "$disk" || true
  echo '--- ESP grub.cfg stub'
  cat /boot/efi/EFI/ubuntu/grub.cfg
  echo '--- fstab'
  cat /etc/fstab
}

check_layout() {
  findmnt -n -o SOURCE,FSTYPE /
  if findmnt -n /boot >/dev/null; then
    echo 'ERROR: /boot is still a separate mount' >&2
    exit 1
  fi
  ls /sys/firmware/efi >/dev/null && echo 'UEFI boot'
  lsblk -o NAME,SIZE,FSTYPE,PARTTYPE,MOUNTPOINTS
  grep -o 'root=[^ ]*' /proc/cmdline
  echo "initramfs NVMe modules: $(lsinitramfs "/boot/initrd.img-$(uname -r)" | grep -c 'nvme')"
}

desktop() {
  apt-get update -q
  apt-get install -y -q --no-install-recommends -o DPkg::Lock::Timeout=600 \
    ubuntu-desktop-minimal network-manager dconf-cli ssl-cert
  # The desktop installer lets NetworkManager manage every device with this netplan file
  # (the same text seal.py keeps); cloud-init no longer writes network settings.
  rm -f /etc/netplan/*.yaml
  install -m 0600 /dev/null /etc/netplan/01-network-manager-all.yaml
  printf '# Let NetworkManager manage all devices on this system\nnetwork:\n  version: 2\n  renderer: NetworkManager\n' \
    > /etc/netplan/01-network-manager-all.yaml
  printf 'network: {config: disabled}\n' > /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg
  netplan generate
  systemctl disable systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service 2>/dev/null || true
  systemctl enable NetworkManager.service NetworkManager-wait-online.service
  systemctl set-default graphical.target
}

check_desktop() {
  dpkg-query -W -f='${Package} ${Version} ${Status}\n' ubuntu-desktop-minimal network-manager gdm3 openssh-server
  systemctl is-active NetworkManager.service
  nmcli -t -f DEVICE,TYPE,STATE device
  ls -l /etc/netplan
  systemctl get-default
  df -h /
}

case "${1:-}" in
  layout) layout ;;
  check-layout) check_layout ;;
  desktop) desktop ;;
  check-desktop) check_desktop ;;
  *) echo "usage: $0 layout|check-layout|desktop|check-desktop" >&2; exit 2 ;;
esac
