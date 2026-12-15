def prepare(vm):
    vm.linux("boot/x86_64/loader/linux", "boot/x86_64/loader/initrd",
             "plymouth.enable=0")
    vm.seed("OEMDRV", vm.render("autoinst.json"))
