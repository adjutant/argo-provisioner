from urllib.request import urlretrieve
import os
import pty
import select
import subprocess
import time
import tty


def console(virsh, name):
    # Use the local answer file without changing DHCP boot options for other VMs.
    master, slave = pty.openpty()
    tty.setraw(slave)
    try:
        with subprocess.Popen([*virsh, "console", name], stdin=slave, stdout=slave,
                              stderr=slave) as child:
            try:
                respond(master)
            finally:
                child.terminate()
    finally:
        os.close(master)
        os.close(slave)


def respond(fd):
    deadline = time.monotonic() + 180
    for prompt, answer in [
        (b"(S)hell?", b"s"),
        (b"# ", b"mount -t cd9660 /dev/cd0a /mnt && cp /mnt/install.conf /mnt/disklabel / && "
                 b"chmod 644 /disklabel && "
                 b"umount /mnt && /install -af /install.conf && "
                 b"hostname -s > /mnt/etc/myname && "
                 b"echo 'pkg_add -I python%3' >> /mnt/etc/rc.firsttime && reboot"),
    ]:
        buf = b""
        while prompt not in buf:
            if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
                raise ValueError(f"OpenBSD console timed out waiting for {prompt!r}")
            buf = (buf + os.read(fd, 4096))[-8192:]
        os.write(fd, answer + b"\r")
    time.sleep(1)  # Allow virsh to forward the line before detaching.


def prepare(vm):
    signature = vm.work / "SHA256.sig"
    urlretrieve("https://cdn.openbsd.org/pub/OpenBSD/8.0/amd64/SHA256.sig", signature)
    vm.remaster({"/etc/boot.conf": vm.render("boot.conf"),
                 "/disklabel": vm.render("disklabel"),
                 "/8.0/amd64/SHA256.sig": signature,
                 "/install.conf": vm.render("install.conf")},
                "-compliance", "7bit_ascii:omit_version:no_force_dots")
    vm.console = console
