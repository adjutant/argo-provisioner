def prepare(vm):
    vm.linux("install.amd/vmlinuz", "install.amd/initrd.gz",
             f"auto=true priority=critical hostname={vm.name} domain=local",
             {"preseed.cfg": "preseed.cfg"})
