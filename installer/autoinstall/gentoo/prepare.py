def prepare(vm):
    vm.linux("boot/gentoo", "boot/gentoo.igz",
             f"root=live:CDLABEL={vm.label} rd.live.dir=/ "
             "rd.live.squashimg=image.squashfs cdroot",
             {"var/lib/dracut/hooks/pre-pivot/99-install.sh": "pre-pivot.sh",
              "install.sh": "install.sh"})
