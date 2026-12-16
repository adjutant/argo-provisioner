#!/usr/bin/env python3
"""Prepare, install or configure an inventory guest's SPICE display."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import time
import tomllib
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def output(*args):
    return run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


def cache_url(settings):
    url = settings.get("package_cache_url", "").rstrip("/")
    if url:
        if not re.fullmatch(r"http://[A-Za-z0-9][A-Za-z0-9.-]*(?::[0-9]+)?", url):
            raise ValueError("Expected an HTTP origin without a path for package_cache_url")
        if urlsplit(url).port == 0:
            raise ValueError("Invalid package cache port")
    return url


class Media:
    def __init__(self, args, inventory):
        self.name = args.host
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", self.name):
            raise ValueError("Expected a short inventory hostname")
        groups = [g for g, v in inventory.items() if self.name in v.get("hosts", {})]
        if len(groups) != 1 or not re.fullmatch("[a-z]+", groups[0]):
            raise ValueError("Expected exactly one OS group for this host")
        self.group = groups[0]
        self.cache = ""
        if self.group in ("archlinux", "gentoo"):
            self.cache = cache_url(inventory["all"]["vars"])
        self.ip = str(ipaddress.IPv4Address(inventory[self.group]["hosts"][self.name]["ansible_host"]))
        self.work = args.directory.resolve() / self.name
        self.volume = f"{self.name}.qcow2"
        self.recipe = HERE / "autoinstall" / self.group
        self.prepare = runpy.run_path(str(self.recipe / "prepare.py"))["prepare"]
        keys = args.key.read_text().strip().splitlines()
        if len(keys) != 1 or not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+( .*)?", keys[0]):
            raise ValueError("Expected a single Ed25519 public key")
        output("ssh-keygen", "-lf", args.key)
        self.key = " ".join(keys[0].split()[:2])

    def select_iso(self, directory):
        images = list((directory / self.group).glob("*.iso"))
        if len(images) != 1 or not images[0].is_file():
            raise ValueError(f"Expected one ISO in {directory / self.group}")
        self.iso = images[0].resolve()
        self.label = output("blkid", "-p", "-s", "LABEL", "-o", "value", self.iso)
        self.cds = [self.iso]
        self.cmdline = None
        self.console = None
        self.nic = "virtio"

    def render(self, filename):
        path = self.work / filename
        text = (self.recipe / filename).read_text()

        def select(match):
            cached, _, direct = match[1].partition("@ELSE@\n")
            return cached if self.cache else direct

        text = re.sub(r"(?ms)^@IF_CACHE@\n(.*?)^@END_CACHE@\n", select, text)
        values = dict(HOST=self.name, KEY=self.key, CACHE=self.cache)
        if "@RETRY@" in text:
            values["RETRY"] = (HERE / "retry.sh").read_text().rstrip()
        if "@MAKE_CONF@" in text:
            values["MAKE_CONF"] = (self.recipe / "make.conf").read_text().rstrip()
        for key, value in values.items():
            text = text.replace(f"@{key}@", value)
        if re.search(r"@[A-Z_]+@", text):
            raise ValueError(f"Unresolved template value in {filename}")
        path.write_text(text)
        return path

    def linux(self, kernel, initrd, cmdline, extra=None):
        for member, dest in [(kernel, "kernel"), (initrd, "initrd")]:
            with (self.work / dest).open("wb") as stream:
                run("bsdtar", "-xOf", self.iso, member, stdout=stream)
        if extra:
            for path, source in extra.items():
                target = self.work / path
                target.parent.mkdir(parents=True, exist_ok=True)
                self.render(source).replace(target)
                target.chmod(0o755)
            with (self.work / "initrd").open("ab") as stream:
                # Each uncompressed newc archive must start on a four-byte boundary.
                stream.write(bytes(-stream.tell() % 4))
                stream.flush()
                run("cpio", "--quiet", "-o", "-H", "newc", "--owner=0:0",
                    cwd=self.work, input=("\n".join(extra) + "\n").encode(), stdout=stream)
        self.cmdline = cmdline + " console=tty0 console=ttyS0,115200n8"

    def seed(self, label, *files):
        seed = self.work / "seed.iso"
        run("xorriso", "-as", "mkisofs", "-quiet", "-R", "-V", label,
            "-o", seed, *files)
        self.cds.append(seed)

    def remaster(self, files, *options):
        image = self.work / "boot.iso"
        maps = []
        for dest, source in files.items():
            maps.extend(["-map", source, dest, "-chown", "0", dest, "--"])
        run("xorriso", "-report_about", "WARNING", "-indev", self.iso,
            "-outdev", image, *options, *maps, "-boot_image", "any", "replay", "-end")
        self.cds = [image]


def require_spice(virsh, machine="pc"):
    caps = ET.fromstring(output(*virsh, "domcapabilities", "--virttype", "kvm",
                                "--arch", "x86_64", "--machine", machine))
    types = caps.findall("devices/graphics[@supported='yes']/enum[@name='type']/value")
    if not any(item.text == "spice" for item in types):
        raise ValueError(f"KVM does not advertise SPICE support for {machine}")


# virt-manager forwards this endpoint through its qemu+ssh connection.
SPICE_LISTEN = {"type": "address", "address": "127.0.0.1"}


def add_spice(devices):
    graphics = ET.SubElement(devices, "graphics", type="spice", autoport="yes", port="-1")
    ET.SubElement(graphics, "listen", SPICE_LISTEN)


def loopback_spice(root):
    graphics = root.findall("devices/graphics")
    if not graphics:
        return False
    device = graphics[0]
    listeners = [node.attrib for node in device.findall("listen")]
    if len(graphics) == 1 and device.get("type") == "spice" and not device.get("socket"):
        # Libvirt can omit port=-1 or duplicate the address on the parent.
        if (listeners == [SPICE_LISTEN] and device.get("autoport") == "yes"
                and device.get("listen", "127.0.0.1") == "127.0.0.1"
                and device.get("port", "-1") == "-1"):
            return True
        # Only migrate the old Argo file-descriptor-only console.
        if (listeners == [{"type": "none"}] and len(device) == 1
                and set(device.attrib) <= {"type", "autoport", "port", "tlsPort"}
                and device.get("autoport", "no") == "no"
                and all(device.get(k, "0") in ("0", "-1") for k in ("port", "tlsPort"))):
            return False
    raise ValueError("Refusing to replace an existing graphics configuration")


def configure_display(virsh, name, saved, mode):
    if loopback_spice(saved):
        print("Loopback SPICE already configured")
        return
    if saved.find("devices/video/model[@type='vga']") is None:
        raise ValueError("Expected the existing VGA console")
    require_spice(virsh, saved.find("os/type").attrib["machine"])
    devices = saved.find("devices")
    previous = devices.find("graphics")
    if previous is not None:
        devices.remove(previous)
    add_spice(devices)
    with tempfile.NamedTemporaryFile(suffix=".xml") as xml:
        ET.ElementTree(saved).write(xml, encoding="utf-8")
        xml.flush()
        run("virt-xml-validate", xml.name, "domain")
        if mode == "check":
            print("Would configure loopback SPICE")
            return
        # Redefine only the persistent XML. Never change guest power here.
        run(*virsh, "define", xml.name, "--validate")
    result = ET.fromstring(output(*virsh, "dumpxml", name, "--inactive"))
    if result.findtext("uuid") != saved.findtext("uuid") or not loopback_spice(result):
        raise ValueError("Could not verify the saved SPICE display")
    print("Configured loopback SPICE")


def domain(vm, args):
    root = ET.Element("domain", type="kvm")
    add = ET.SubElement
    add(root, "name").text = vm.name
    add(root, "memory", unit="MiB").text = str(args.memory)
    add(root, "vcpu").text = str(args.cpus)
    add(root, "cpu", mode="host-passthrough")
    boot = add(root, "os")
    add(boot, "type", arch="x86_64", machine="pc").text = "hvm"
    if vm.cmdline:
        add(boot, "kernel").text = str(vm.work / "kernel")
        add(boot, "initrd").text = str(vm.work / "initrd")
        add(boot, "cmdline").text = vm.cmdline
    else:
        add(boot, "boot", dev="cdrom")
    add(add(root, "features"), "acpi")
    add(root, "on_reboot").text = "destroy"
    devices = add(root, "devices")
    disk = add(devices, "disk", type="volume", device="disk")
    add(disk, "driver", name="qemu", type="qcow2")
    add(disk, "source", pool=args.pool, volume=vm.volume)
    add(disk, "target", dev="vda", bus="virtio")
    for path, dev in zip(vm.cds, ["hdc", "hdd"]):
        cd = add(devices, "disk", type="file", device="cdrom")
        add(cd, "driver", name="qemu", type="raw")
        add(cd, "source", file=str(path))
        add(cd, "target", dev=dev, bus="ide")
        add(cd, "readonly")
    nic = add(devices, "interface", type="network")
    add(nic, "source", network=args.network)
    add(nic, "model", type=vm.nic)
    # Keep a local text console for live media (Arch starts its script on tty1).
    add(add(devices, "video"), "model", type="vga")
    add_spice(devices)
    add(add(devices, "console", type="pty"), "target", type="serial", port="0")
    return root


def disk_boot(root):
    # Preserve the UUID, NIC and addresses assigned by libvirt.
    for node in list(root.find("os")):
        if node.tag in ("boot", "kernel", "initrd", "cmdline"):
            root.find("os").remove(node)
    ET.SubElement(root.find("os"), "boot", dev="hd")
    for cd in root.findall("./devices/disk[@device='cdrom']"):
        root.find("devices").remove(cd)
    root.find("on_reboot").text = "restart"
    return root


def reservation(xml, vm):
    entries = ET.fromstring(xml).findall("./ip/dhcp/host")
    matches = [h for h in entries if h.get("name") == vm.name or h.get("ip") == vm.ip]
    if len(matches) != 1 or matches[0].get("name") != vm.name or matches[0].get("ip") != vm.ip:
        raise ValueError(f"Expected one matching DHCP reservation for {vm.name} at {vm.ip}")
    return matches[0]


def pool_directory(virsh, name):
    if name not in output(*virsh, "pool-list", "--name").splitlines():
        raise ValueError(f"Storage pool {name} is not active")
    pool = ET.fromstring(output(*virsh, "pool-dumpxml", name))
    target = pool.findtext("target/path")
    if pool.get("type") != "dir" or not target or not Path(target).is_absolute():
        raise ValueError(f"Expected a directory pool for {name}")
    return Path(target).resolve(strict=True)


def reuse(virsh, vm, args, mac):
    # Check the persistent definition and any running installer before touching a guest.
    state = output(*virsh, "domstate", vm.name)
    if state not in ("shut off", "running"):
        raise ValueError(f"Unexpected state for {vm.name}: {state}")
    for flags in ([["--inactive"], []] if state == "running" else [["--inactive"]]):
        xml = ET.fromstring(output(*virsh, "dumpxml", vm.name, *flags))
        if flags:
            saved = xml
        disks = xml.findall("devices/disk")
        source = xml.find("devices/disk/source")
        nic = xml.find("devices/interface/source")
        address = xml.find("devices/interface/mac")
        if (len(disks) != 1 or disks[0].get("device") != "disk"
                or source is None or source.get("pool") != args.pool
                or source.get("volume") != vm.volume or xml.find("os/kernel") is not None
                or nic is None or nic.get("network") != args.network
                or address is None or address.get("address") != mac):
            raise ValueError(f"Refusing to reuse mismatched or installing domain {vm.name}")
    if args.display:
        return configure_display(virsh, vm.name, saved, args.display)
    if state == "shut off":
        run(*virsh, "start", vm.name)
    else:
        print("Already running")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("--inventory", type=Path, default=HERE / "inventory.toml")
    parser.add_argument("--key", type=Path, default=HERE / "inventory/id_ed25519.pub")
    parser.add_argument("--iso-dir", type=Path, help="local ISO directory for offline preparation")
    parser.add_argument("--iso-pool")
    parser.add_argument("--pool", help="libvirt disk pool")
    parser.add_argument("--directory", type=Path, help="parent for installer files only")
    parser.add_argument("--network")
    parser.add_argument("--uri", choices=["qemu:///system", "qemu:///session"])
    parser.add_argument("--cpus", type=int, default=4)
    parser.add_argument("--memory", type=int, default=8192, help="MiB")
    parser.add_argument("--size", type=int, default=74, help="Total disk size in GiB")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--create", action="store_true", help="install a new VM only")
    mode.add_argument("--ensure", action="store_true", help="install or start a matching VM")
    mode.add_argument("--display", choices=["check", "apply"], help="configure loopback SPICE on a saved VM")
    args = parser.parse_args()
    inventory = tomllib.loads(args.inventory.read_text())
    settings = inventory["all"]["vars"]
    args.pool = args.pool or settings["kvm_disk_pool"]
    args.iso_pool = args.iso_pool or settings["kvm_iso_pool"]
    args.network = args.network or settings["kvm_network"]
    args.directory = args.directory or Path(settings["kvm_work_dir"])
    if min(args.cpus, args.memory, args.size) <= 0 or not args.network or not args.pool:
        parser.error("Invalid resources or network")
    vm = Media(args, inventory)
    live = args.create or args.ensure or args.display
    if live:
        if not args.uri or not os.access("/dev/kvm", os.R_OK | os.W_OK):
            parser.error("Installation requires --uri and local KVM access")
        virsh = ["virsh", "-c", args.uri]
        disk_dir = pool_directory(virsh, args.pool)
        old = reservation(output(*virsh, "net-dumpxml", args.network), vm)
        saved = reservation(output(*virsh, "net-dumpxml", args.network, "--inactive"), vm)
        if old.attrib != saved.attrib or args.network not in output(*virsh, "net-list", "--name").splitlines():
            parser.error("Need an active network with matching persistent DHCP settings")
        if vm.name in output(*virsh, "list", "--all", "--name").splitlines():
            if args.create:
                parser.error("Domain already exists")
            return reuse(virsh, vm, args, old.attrib["mac"])
        if args.display:
            parser.error("Display configuration requires an existing guest")
        if os.path.lexists(disk_dir / vm.volume):
            parser.error(f"Refusing to overwrite {disk_dir / vm.volume}")
        require_spice(virsh)
        if not args.iso_dir:
            args.iso_dir = pool_directory(virsh, args.iso_pool)
        if disk_dir in (args.iso_dir.resolve(), vm.work.parent):
            parser.error("Keep the disk pool separate from ISOs and temporary media")
    elif not args.iso_dir:
        parser.error("Offline preparation requires --iso-dir")

    vm.select_iso(args.iso_dir)
    vm.work.mkdir()
    vm.work.chmod(0o755)
    vm.prepare(vm)
    xml = vm.work / "install.xml"
    ET.ElementTree(domain(vm, args)).write(xml)
    run("virt-xml-validate", xml, "domain")
    if not live:
        print(f"Prepared {xml} only")
        return

    run(*virsh, "vol-create-as", args.pool, vm.volume, f"{args.size}GiB",
        "--allocation", "0", "--format", "qcow2")
    run(*virsh, "define", xml, "--validate")
    assigned = ET.fromstring(output(*virsh, "dumpxml", vm.name, "--inactive"))
    mac = assigned.find("./devices/interface/mac").attrib["address"]
    old.set("mac", mac)
    run(*virsh, "net-update", args.network, "modify", "ip-dhcp-host",
        ET.tostring(old, encoding="unicode").strip(), "--live", "--config")
    for flags in [[], ["--inactive"]]:
        if reservation(output(*virsh, "net-dumpxml", args.network, *flags), vm).get("mac") != mac:
            raise ValueError("DHCP update failed")
    final = vm.work / "domain.xml"
    ET.ElementTree(disk_boot(assigned)).write(final)
    run("virt-xml-validate", final, "domain")
    # Remove all installation media from the next boot before guest code runs.
    run(*virsh, "start", vm.name, "--paused")
    run(*virsh, "define", final, "--validate")
    run(*virsh, "resume", vm.name)
    if vm.console:
        vm.console(virsh, vm.name)
    print(f"Installing {vm.name} at {vm.ip}. Waiting for installer shutdown.", flush=True)
    deadline = time.monotonic() + 4 * 3600
    while output(*virsh, "domstate", vm.name) != "shut off":
        if time.monotonic() >= deadline:
            raise ValueError(f"Installation timed out for {vm.name}. Preserved {vm.work}")
        time.sleep(5)
    run(*virsh, "start", vm.name)
    print(f"Created {vm.name}")


if __name__ == "__main__":
    os.environ["LC_ALL"] = "C"
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
