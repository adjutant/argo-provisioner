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
echo 'pkg_add -I python%3' >> /mnt/etc/rc.firsttime
reboot
