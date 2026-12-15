def prepare(vm):
    vm.linux("arch/boot/x86_64/vmlinuz-linux", "arch/boot/x86_64/initramfs-linux.img",
             f"archisobasedir=arch archisolabel={vm.label} "
             "script=/run/archiso/bootmnt/install.sh")
    vm.remaster({"/install.sh": vm.render("install.sh")})
