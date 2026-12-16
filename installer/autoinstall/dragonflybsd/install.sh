#!/bin/sh
exec >/dev/ttyd0 2>&1
set -e
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
disk=vbd0
test -c /dev/$disk
test ! -e /dev/${disk}s1
fdisk -BI "$disk"
slice=${disk}s1
disklabel64 -B -r -w "$slice" auto
disklabel64 "$slice" > /tmp/label
cat >> /tmp/label <<'LABEL'
  a: 2G * 4.2BSD
  b: 8G * swap
  d: * * HAMMER2
LABEL
disklabel64 -R "$slice" /tmp/label
newfs /dev/${slice}a
newfs_hammer2 -L ROOT /dev/${slice}d
mkdir -p /tmp/target
mount_hammer2 /dev/${slice}d@ROOT /tmp/target
mkdir -p /tmp/target/boot
mount /dev/${slice}a /tmp/target/boot
cpdup -i0 / /tmp/target
cpdup -i0 /boot /tmp/target/boot
cpdup -i0 /etc.hdd /tmp/target/etc
cpdup -i0 /var /tmp/target/var
cat > /tmp/target/boot/loader.conf <<BOOT
vfs.root.mountfrom="hammer2:/dev/${slice}d@ROOT"
console="comconsole"
comconsole_speed="115200"
BOOT
cat > /tmp/target/etc/fstab <<FSTAB
/dev/${slice}d@ROOT / hammer2 rw 0 0
/dev/${slice}a /boot ufs rw 1 2
/dev/${slice}b none swap sw 0 0
tmpfs /tmp tmpfs rw,nosuid,nodev,mode=1777,size=2G 0 0
proc /proc procfs rw 0 0
FSTAB
nic=$(ifconfig -l | tr ' ' '\n' | grep -E '^emx?[0-9]+$')
cat >> /tmp/target/etc/rc.conf <<RC
hostname="@HOST@"
ifconfig_$nic="DHCP"
sshd_enable="YES"
RC
mkdir -p /tmp/target/root/.ssh
chmod 700 /tmp/target/root/.ssh
echo '@KEY@' > /tmp/target/root/.ssh/authorized_keys
echo 'PermitRootLogin prohibit-password' >> /tmp/target/etc/ssh/sshd_config
dhclient "$nic"
for _ in $(jot 30); do
    test -s /etc/resolv.conf && break
    sleep 1
done
cp /etc/resolv.conf /tmp/target/etc/
mount -t devfs devfs /tmp/target/dev
sed -i '' 's/^root::/root:*:/' /tmp/target/etc/master.passwd
chroot /tmp/target /usr/sbin/pwd_mkdb -p /etc/master.passwd
@IF_CACHE@
# The stock Avalon repository relies on HTTPS for authentication.
cat > /tmp/target/usr/local/etc/pkg/cache.pem <<'CERT'
@CACHE_CERT@
CERT
echo 'PKG_ENV: { SSL_CA_CERT_FILE: "/usr/local/etc/pkg/cache.pem" }' >> /tmp/target/usr/local/etc/pkg.conf
sed -i '' 's|https://mirror-master.dragonflybsd.org/dports/|@CACHE@/dragonflybsd/|' \
    /tmp/target/usr/local/etc/pkg/repos/df-latest.conf
@END_CACHE@
@RETRY@
retry_install 1800 chroot /tmp/target /usr/local/sbin/pkg install -y python314
# The copied image can have an older OpenSSL ABI than the package repository.
retry_install 1800 chroot /tmp/target /usr/local/sbin/pkg upgrade -y security/openssl
chroot /tmp/target /usr/local/bin/python3.14 -c 'import ssl'
ln -sf python3.14 /tmp/target/usr/local/bin/python3
umount /tmp/target/dev
umount /tmp/target/boot
umount /tmp/target
shutdown -p now
