#!/bin/bash
set -euo pipefail
exec >/dev/ttyS0 2>&1
[[ -n $(ip route show default) ]] || dhcpcd -4 -w
disk=/dev/vda
test -b "$disk" && test ! -e "${disk}1" || exit 1
printf ',2GiB,L,*\n,8GiB,S\n,,L\n' | sfdisk "$disk"
udevadm settle
mkfs.ext4 "${disk}1"
mkswap "${disk}2"
swapon "${disk}2"
mkfs.ext4 "${disk}3"
mkdir -p /mnt/gentoo
mount "${disk}3" /mnt/gentoo
cd /mnt/gentoo
mkdir -p boot
mount "${disk}1" boot
base=https://distfiles.gentoo.org/releases/amd64/autobuilds
fetch=(curl -fsSL --connect-timeout 30 --max-time 600 --retry-all-errors --retry-delay 5)
"${fetch[@]}" --retry 2 "$base/latest-stage3-amd64-openrc.txt" -o latest
stage=$(awk '/^[0-9]+T[0-9]+Z\/stage3-amd64-openrc-.*tar.xz / {print $1; exit}' latest)
test -n "$stage"
@IF_CACHE@
# Count the cache request as attempt one, then try upstream twice.
"${fetch[@]}" --connect-timeout 5 "@CACHE@/gentoo/releases/amd64/autobuilds/$stage" -o stage.tar.xz ||
    "${fetch[@]}" --retry 1 "$base/$stage" -o stage.tar.xz
@ELSE@
"${fetch[@]}" --retry 2 "$base/$stage" -o stage.tar.xz
@END_CACHE@
"${fetch[@]}" --retry 2 "$base/$stage.asc" -o stage.asc
gpg --batch --import /usr/share/openpgp-keys/gentoo-release.asc
gpg --batch --verify stage.asc stage.tar.xz
tar xpf stage.tar.xz --xattrs-include='*.*' --numeric-owner
rm latest stage.tar.xz stage.asc
cp -L /etc/resolv.conf etc/resolv.conf
cat > etc/fstab <<FSTAB
${disk}3 / ext4 defaults 0 1
${disk}1 /boot ext4 defaults 0 2
${disk}2 none swap sw 0 0
tmpfs /tmp tmpfs rw,nosuid,nodev,mode=1777,size=2G 0 0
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
cat >> /etc/portage/make.conf <<'PORTAGE'
# BEGIN Argo build jobs
@MAKE_CONF@
# END Argo build jobs
PORTAGE
@IF_CACHE@
echo 'GENTOO_MIRRORS="@CACHE@/gentoo https://distfiles.gentoo.org"' >> /etc/portage/make.conf
# Keep the stage's profile, architecture and signature policy.
mkdir -p /etc/portage/binrepos.conf
for conf in /usr/share/portage/config/binrepos.conf/*.conf /etc/portage/binrepos.conf/*.conf; do
    [[ -f $conf ]] || continue
    sed 's|https://distfiles.gentoo.org/releases/|@CACHE@/gentoo/releases/|g' "$conf" > /tmp/binrepo
    cp /tmp/binrepo "/etc/portage/binrepos.conf/${conf##*/}"
done
@END_CACHE@
@RETRY@
retry_install 600 emerge-webrsync
echo "en_US.UTF-8 UTF-8" > /etc/locale.gen
mkdir -p /etc/portage/package.use
echo "sys-kernel/installkernel dracut" > /etc/portage/package.use/installkernel
retry_install 3600 emerge --getbinpkg --noreplace sys-kernel/gentoo-kernel-bin sys-kernel/dracut \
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
