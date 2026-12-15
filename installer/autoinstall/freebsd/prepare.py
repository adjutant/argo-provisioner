def prepare(vm):
    vm.remaster({
        "/boot/loader.conf": vm.render("loader.conf"),
        "/etc/installerconfig": vm.render("installerconfig"),
        "/etc/rc.local": vm.render("rc.local"),
    })
