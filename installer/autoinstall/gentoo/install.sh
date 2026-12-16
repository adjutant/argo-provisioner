#!/bin/bash
set -euo pipefail
exec >/dev/ttyS0 2>&1
[[ -n $(ip route show default) ]] || dhcpcd -4 -w
disk=/dev/vda
test -b "$disk" && test ! -e "${disk}1" || exit 1
printf ',8GiB,S\n,,L,*\n' | sfdisk "$disk"
udevadm settle
mkswap "${disk}1"
swapon "${disk}1"
mkfs.ext4 "${disk}2"
mkdir -p /mnt/gentoo
mount "${disk}2" /mnt/gentoo
cd /mnt/gentoo
base=https://distfiles.gentoo.org/releases/amd64/autobuilds
curl -fsSL "$base/latest-stage3-amd64-openrc.txt" -o latest
stage=$(awk '/^[0-9]+T[0-9]+Z\/stage3-amd64-openrc-.*tar.xz / {print $1; exit}' latest)
test -n "$stage"
curl -fsSL "$base/$stage" -o stage.tar.xz
curl -fsSL "$base/$stage.asc" -o stage.asc
gpg --batch --import /usr/share/openpgp-keys/gentoo-release.asc
gpg --batch --verify stage.asc stage.tar.xz
tar xpf stage.tar.xz --xattrs-include='*.*' --numeric-owner
rm latest stage.tar.xz stage.asc
cp -L /etc/resolv.conf etc/resolv.conf
cat > etc/fstab <<FSTAB
${disk}2 / ext4 defaults 0 1
${disk}1 none swap sw 0 0
FSTAB
echo '@HOST@' > etc/hostname
echo 'hostname="@HOST@"' > etc/conf.d/hostname
install -dm700 root/.ssh
echo '@KEY@' > root/.ssh/authorized_keys
for dir in proc sys dev run; do
    mount --rbind "/$dir" "$dir"
    mount --make-rslave "$dir"
done
cat > tmp/bootstrap.sh <<'CHROOT'
source /etc/profile
emerge-webrsync
echo "en_US.UTF-8 UTF-8" > /etc/locale.gen
mkdir -p /etc/portage/package.use
echo "sys-kernel/installkernel dracut" > /etc/portage/package.use/installkernel
emerge --getbinpkg --noreplace sys-kernel/gentoo-kernel-bin sys-kernel/dracut \
    sys-boot/grub net-misc/dhcpcd net-misc/openssh dev-lang/python
dracut --regenerate-all --force
rc-update add dhcpcd default
rc-update add swap boot
rc-update add sshd default
echo 'PermitRootLogin prohibit-password' >> /etc/ssh/sshd_config
echo 'GRUB_CMDLINE_LINUX="console=tty0 console=ttyS0,115200n8"' >> /etc/default/grub
grub-install --target=i386-pc /dev/vda
grub-mkconfig -o /boot/grub/grub.cfg
CHROOT
script -qec "chroot . /usr/bin/env -i HOME=/root TERM=linux PATH=/usr/sbin:/usr/bin:/sbin:/bin /bin/bash -e /tmp/bootstrap.sh" /dev/null </dev/ttyS0
rm tmp/bootstrap.sh
cd /
umount -R /mnt/gentoo
poweroff
