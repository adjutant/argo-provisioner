#!/bin/bash
set -euo pipefail
exec >/dev/ttyS0 2>&1
systemctl is-system-running --wait || systemctl is-active pacman-init.service
systemctl start network-online.target
disk=/dev/vda
test -b "$disk" && test ! -e "${disk}1" || exit 1
printf ',2GiB,L,*\n,8GiB,S\n,,L\n' | sfdisk "$disk"
udevadm settle
mkfs.ext4 "${disk}1"
mkswap "${disk}2"
swapon "${disk}2"
mkfs.ext4 "${disk}3"
mount "${disk}3" /mnt
mkdir -p /mnt/boot
mount "${disk}1" /mnt/boot
@IF_CACHE@
# pacstrap uses the live mirrorlist and copies it into the installed system.
sed -i '1i CacheServer = @CACHE@/$repo/os/$arch' /etc/pacman.d/mirrorlist
@END_CACHE@
@RETRY@
retry_install 3600 pacstrap -K /mnt base linux grub openssh python
genfstab -U /mnt > /mnt/etc/fstab
grep -Eq '^[^#]+[[:space:]]swap[[:space:]]' /mnt/etc/fstab
echo 'tmpfs /tmp tmpfs rw,nosuid,nodev,mode=1777,size=2G 0 0' >> /mnt/etc/fstab
echo '@HOST@' > /mnt/etc/hostname
echo 'en_US.UTF-8 UTF-8' > /mnt/etc/locale.gen
echo 'LANG=en_US.UTF-8' > /mnt/etc/locale.conf
arch-chroot /mnt locale-gen
cat > /mnt/etc/systemd/network/20-wired.network <<'NETWORK'
[Match]
Name=en* eth*
[Network]
DHCP=yes
NETWORK
systemctl --root=/mnt enable systemd-networkd systemd-resolved sshd
install -dm700 /mnt/root/.ssh
echo '@KEY@' > /mnt/root/.ssh/authorized_keys
echo 'PermitRootLogin prohibit-password' >> /mnt/etc/ssh/sshd_config
arch-chroot /mnt grub-install --target=i386-pc "$disk"
echo 'GRUB_CMDLINE_LINUX="console=tty0 console=ttyS0,115200n8"' >> /mnt/etc/default/grub
arch-chroot /mnt grub-mkconfig -o /boot/grub/grub.cfg
ln -sf /run/systemd/resolve/stub-resolv.conf /mnt/etc/resolv.conf
umount -R /mnt
systemctl poweroff
