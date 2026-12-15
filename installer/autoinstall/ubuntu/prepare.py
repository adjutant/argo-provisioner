def prepare(vm):
    vm.linux("casper/vmlinuz", "casper/initrd", "autoinstall")
    meta = vm.work / "meta-data"
    meta.write_text(f"instance-id: {vm.name}\nlocal-hostname: {vm.name}\n")
    vm.seed("CIDATA", vm.render("user-data"), meta)
