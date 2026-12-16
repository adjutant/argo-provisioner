#!/bin/sh
set -e
# The installer reads the disklabel template as an unprivileged user.
chmod 644 /disklabel
/install -af /install.conf
hostname -s > /mnt/etc/myname
chmod 1777 /mnt/tmp
echo 'swap /tmp mfs rw,nosuid,nodev,-s=2G 0 0' >> /mnt/etc/fstab
@IF_CACHE@
echo '@CACHE@/openbsd' > /mnt/etc/installurl
@END_CACHE@
cat >> /mnt/etc/rc.firsttime <<'FIRSTBOOT'
@RETRY@
export FETCH_CMD="/usr/bin/timeout -k 10 600 /usr/bin/ftp"
# Keep pkg_add from changing the boot console's terminal settings under timeout.
retry_install 1800 pkg_add -I python%3 </dev/null || exit $?
FIRSTBOOT
reboot
