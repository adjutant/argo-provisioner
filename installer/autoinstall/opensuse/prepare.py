import json


def prepare(vm):
    vm.linux("boot/x86_64/loader/linux", "boot/x86_64/loader/initrd",
             "plymouth.enable=0")
    path = vm.render("autoinst.json")
    if vm.cache:
        config = json.loads(path.read_text())
        config["scripts"]["post"].append({
            "name": "cache.sh", "chroot": True,
            "content": vm.render("cache.sh").read_text(),
        })
        path.write_text(json.dumps(config))
    vm.seed("OEMDRV", path)
