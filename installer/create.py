#!/usr/bin/env python3
"""Prepare or install one fresh x86_64 KVM guest from inventory."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import runpy
import subprocess
import time
import tomllib
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def output(*args):
    return run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


class Media:
    def __init__(self, args):
        inventory = tomllib.loads(args.inventory.read_text())
        self.name = args.host
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", self.name):
            raise ValueError("Expected a short inventory hostname")
        groups = [g for g, v in inventory.items() if self.name in v.get("hosts", {})]
        if len(groups) != 1 or not re.fullmatch("[a-z]+", groups[0]):
            raise ValueError("Expected exactly one OS group for this host")
        group = groups[0]
        self.ip = str(ipaddress.IPv4Address(inventory[group]["hosts"][self.name]["ansible_host"]))
        self.recipe = HERE / "autoinstall" / group
        self.prepare = runpy.run_path(str(self.recipe / "prepare.py"))["prepare"]
        keys = args.key.read_text().strip().splitlines()
        if len(keys) != 1 or not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+( .*)?", keys[0]):
            raise ValueError("Expected a single Ed25519 public key")
        output("ssh-keygen", "-lf", args.key)
        self.key = " ".join(keys[0].split()[:2])
        images = list((args.iso_dir / group).glob("*.iso"))
        if len(images) != 1 or not images[0].is_file():
            raise ValueError(f"Expected one ISO in {args.iso_dir / group}")
        self.iso = images[0].resolve()
        self.label = output("blkid", "-p", "-s", "LABEL", "-o", "value", self.iso)
        self.work = args.directory.resolve() / self.name
        self.disk = self.work / "root.qcow2"
        self.cds = [self.iso]
        self.cmdline = None
        self.console = None
        self.nic = "virtio"

    def render(self, filename):
        path = self.work / filename
        text = (self.recipe / filename).read_text()
        path.write_text(text.replace("@HOST@", self.name).replace("@KEY@", self.key))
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
    disk = add(devices, "disk", type="file", device="disk")
    add(disk, "driver", name="qemu", type="qcow2")
    add(disk, "source", file=str(vm.disk))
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("--inventory", type=Path, default=HERE / "inventory.toml")
    parser.add_argument("--key", type=Path, default=HERE / "inventory/id_ed25519.pub")
    parser.add_argument("--iso-dir", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True, help="existing parent for new VM")
    parser.add_argument("--network", required=True)
    parser.add_argument("--uri", choices=["qemu:///system", "qemu:///session"])
    parser.add_argument("--cpus", type=int, default=4)
    parser.add_argument("--memory", type=int, default=4096, help="MiB")
    parser.add_argument("--size", type=int, default=64, help="GiB")
    parser.add_argument("--create", action="store_true", help="define and start the VM")
    args = parser.parse_args()
    if min(args.cpus, args.memory, args.size) <= 0 or not args.network:
        parser.error("Invalid resources or network")
    vm = Media(args)
    if args.create:
        if not args.uri or not os.access("/dev/kvm", os.R_OK | os.W_OK):
            parser.error("--create requires --uri and local KVM access")
        virsh = ["virsh", "-c", args.uri]
        if vm.name in output(*virsh, "list", "--all", "--name").splitlines():
            parser.error("Domain already exists")
        old = reservation(output(*virsh, "net-dumpxml", args.network), vm)
        saved = reservation(output(*virsh, "net-dumpxml", args.network, "--inactive"), vm)
        if old.attrib != saved.attrib or args.network not in output(*virsh, "net-list", "--name").splitlines():
            parser.error("Need an active network with matching persistent DHCP settings")

    vm.work.mkdir()  # Exclusive creation. Never attach an existing system disk.
    vm.work.chmod(0o755)
    vm.prepare(vm)
    xml = vm.work / "install.xml"
    ET.ElementTree(domain(vm, args)).write(xml)
    run("virt-xml-validate", xml, "domain")
    if not args.create:
        print(f"Prepared {xml} only")
        return

    output(*virsh, "domxml-to-native", "qemu-argv", xml)
    run("qemu-img", "create", "-f", "qcow2", vm.disk, f"{args.size}G")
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
    while output(*virsh, "domstate", vm.name) != "shut off":
        time.sleep(5)
    run(*virsh, "start", vm.name)


if __name__ == "__main__":
    os.environ["LC_ALL"] = "C"
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
