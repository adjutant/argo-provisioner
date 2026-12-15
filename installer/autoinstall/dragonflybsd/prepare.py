def prepare(vm):
    vm.nic = "e1000"
    script = vm.render("install.sh")
    script.chmod(0o755)
    vm.seed("PFI", vm.render("pfi.conf"), script)
