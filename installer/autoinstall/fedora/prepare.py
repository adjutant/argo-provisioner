import re


def prepare(vm):
    release = re.fullmatch(r"Fedora-E-dvd-x86_64-(\d+)", vm.label)
    if not release:
        raise ValueError("Expected Fedora Everything x86_64 netinstall media")
    base = f"{vm.cache}/fedora" if vm.cache else "https://download.fedoraproject.org/pub/fedora/linux"
    repo = f"{base}/releases/{release[1]}/Everything/x86_64/os/"
    vm.linux("images/pxeboot/vmlinuz", "images/pxeboot/initrd.img",
             f"inst.stage2=hd:LABEL={vm.label} inst.repo={repo} ip=dhcp "
             "inst.ks=file:/ks.cfg inst.cmdline", {"ks.cfg": "ks.cfg"})
