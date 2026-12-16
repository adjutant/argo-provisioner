"""Offline launcher tests. All external commands are mocked."""
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from installer import create


class LauncherTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pool = self.root / "disks"
        self.pool.mkdir()
        self.key = self.root / "key.pub"
        self.key.write_text("ssh-ed25519 AAAA fixture")
        self.name = "fixture-01"
        inventory = self.root / "inventory.toml"
        inventory.write_text("""
[debian.hosts]
fixture-01 = { ansible_host = "192.0.2.10" }
[all.vars]
kvm_disk_pool = "guests"
kvm_iso_pool = "media"
kvm_network = "lab"
""")
        self.argv = ["create.py", self.name, "--ensure", "--uri", "qemu:///system",
                     "--key", str(self.key), "--inventory", str(inventory),
                     "--directory", str(self.root)]
        self.domain = None
        self.graphics = "spice"
        self.record = '<host name="fixture-01" ip="192.0.2.10" mac="52:54:00:00:00:01"/>'
        self.calls = []

    def read(self, *args):
        if args[0] == "ssh-keygen":
            return ""
        return {
            "domcapabilities": ("<domainCapabilities><devices><graphics supported='yes'>"
                                f"<enum name='type'><value>{self.graphics}</value></enum>"
                                "</graphics></devices></domainCapabilities>"),
            "pool-list": "guests\nmedia",
            "pool-dumpxml": f"<pool type='dir'><target><path>{self.pool}</path></target></pool>",
            "net-dumpxml": f"<network><ip><dhcp>{self.record}</dhcp></ip></network>",
            "net-list": "lab",
            "list": self.name if self.domain is not None else "",
            "dumpxml": self.domain,
            "domstate": "running" if self.running else "shut off",
        }[args[3]]

    def write(self, *args):
        if args[0] == "virt-xml-validate":
            return
        self.calls.append(args[3:])
        if args[3] == "define":
            xml = ET.parse(args[4])
            graphics, = xml.findall("devices/graphics")
            self.assertEqual(graphics.attrib, {"type": "spice", "autoport": "yes", "port": "-1"})
            self.assertEqual(graphics.find("listen").attrib, {"type": "address", "address": "127.0.0.1"})
            self.assertEqual(xml.find("devices/video/model").get("type"), "vga")
            self.assertEqual(xml.find("devices/console/target").get("type"), "serial")
            nic = xml.find("devices/interface")
            if nic.find("mac") is None:
                ET.SubElement(nic, "mac", address="52:54:00:00:00:02")
            self.domain = ET.tostring(xml.getroot(), encoding="unicode")
        if args[3] == "net-update":
            self.record = args[7]

    def launch(self, running=False):
        self.running = running
        def fake_iso(vm, directory):
            vm.cds, vm.nic, vm.cmdline, vm.console = [self.root / "test.iso"], "virtio", None, None
            vm.prepare = lambda vm: None

        with (patch.object(sys, "argv", self.argv), patch.object(create.os, "access", return_value=True),
              patch.object(create, "run", self.write), patch.object(create, "output", self.read),
              patch.object(create.Media, "select_iso", fake_iso)):
            create.main()

    def test_single_pool_disk_and_safe_rerun(self):
        self.argv.extend(["--iso-dir", str(self.root / "media")])
        self.launch()
        self.assertEqual(self.calls[0], ("vol-create-as", "guests", "fixture-01.qcow2",
                                       "74GiB", "--allocation", "0", "--format", "qcow2"))
        self.assertEqual([c[0] for c in self.calls[1:]],
                         ["define", "net-update", "start", "define", "resume", "start"])
        xml = ET.fromstring(self.domain)
        disk, = xml.findall("devices/disk")
        self.assertEqual(disk.find("source").attrib, {"pool": "guests", "volume": "fixture-01.qcow2"})
        self.assertEqual(xml.findtext("memory"), "8192")
        self.calls.clear()
        self.launch(running=True)
        self.assertFalse(self.calls)
        self.domain = self.domain.replace("fixture-01.qcow2", "other.qcow2")
        with self.assertRaises(ValueError):
            self.launch()
        self.assertFalse(self.calls)

    def test_missing_spice_stops_before_allocating_disk(self):
        self.graphics = "vnc"
        with self.assertRaisesRegex(ValueError, "SPICE"):
            self.launch()
        self.assertFalse(self.calls)
        self.assertFalse((self.root / self.name).exists())

    def test_display_only_changes_the_saved_xml_once_without_power_operations(self):
        self.argv.extend(["--iso-dir", str(self.root / "media")])
        self.launch()
        expected = self.domain
        xml = ET.fromstring(expected)
        devices = xml.find("devices")
        devices.remove(devices.find("graphics"))
        self.argv.remove("--ensure")
        self.argv.extend(["--display", "check"])
        for running in (True, False):
            self.domain = ET.tostring(xml, encoding="unicode")
            self.calls.clear()
            self.argv[-1] = "check"
            self.launch(running)
            self.assertFalse(self.calls)
            self.argv[-1] = "apply"
            self.launch(running)
            self.launch(running)
            self.assertEqual([call[0] for call in self.calls], ["define"])
            result = ET.fromstring(self.domain)
            self.assertTrue(create.loopback_spice(result))
            result.find("devices").remove(result.find("devices/graphics"))
            self.assertEqual(ET.tostring(result), ET.tostring(xml))

        self.calls.clear()
        self.domain = expected.replace('127.0.0.1', '0.0.0.0')
        with self.assertRaisesRegex(ValueError, "graphics"):
            self.launch(running=True)
        self.assertFalse(self.calls)

    def test_migrate_old_spice_and_accept_normalized_inactive_xml(self):
        self.argv.extend(["--iso-dir", str(self.root / "media")])
        self.launch()
        root = ET.fromstring(self.domain)
        graphics = root.find("devices/graphics")
        graphics.clear()
        graphics.attrib.update(type="spice", autoport="no")
        ET.SubElement(graphics, "listen", type="none")
        self.domain = ET.tostring(root, encoding="unicode")
        self.calls.clear()
        self.argv.remove("--ensure")
        self.argv.extend(["--display", "check"])
        self.launch(running=True)
        self.assertFalse(self.calls)
        self.argv[-1] = "apply"
        self.launch(running=True)
        self.assertEqual([c[0] for c in self.calls], ["define"])
        normalized = ET.fromstring(self.domain)
        graphics = normalized.find("devices/graphics")
        del graphics.attrib["port"]
        graphics.set("listen", "127.0.0.1")
        self.domain = ET.tostring(normalized, encoding="unicode")
        self.calls.clear()
        self.launch(running=True)
        self.assertFalse(self.calls)

    def test_display_rejects_other_console_settings(self):
        for graphics in (
            '<graphics type="vnc"><listen type="none"/></graphics>',
            '<graphics type="spice"><listen type="socket"/></graphics>',
            '<graphics type="spice" port="5910"><listen type="none"/></graphics>',
            '<graphics type="spice"><listen type="none"/><gl enable="yes"/></graphics>',
            '<graphics type="spice" autoport="yes" listen="0.0.0.0">'
            '<listen type="address" address="127.0.0.1"/></graphics>',
            '<graphics type="spice"><listen type="none"/></graphics><graphics type="vnc"/>',
        ):
            with self.subTest(graphics=graphics), self.assertRaisesRegex(ValueError, "graphics"):
                create.loopback_spice(ET.fromstring(f"<domain><devices>{graphics}</devices></domain>"))

    def test_display_never_creates_a_missing_guest(self):
        self.argv.remove("--ensure")
        self.argv.extend(["--display", "apply"])
        with self.assertRaises(SystemExit):
            self.launch()
        self.assertFalse(self.calls)

    def test_existing_volume_stops_before_install(self):
        (self.pool / "fixture-01.qcow2").touch()
        with self.assertRaises(SystemExit):
            self.launch()
        self.assertFalse(self.calls)
