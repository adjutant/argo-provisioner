def prepare(vm):
    vm.remaster({"/boot.cfg": vm.render("boot.cfg"), "/etc/rc": vm.render("rc")})
