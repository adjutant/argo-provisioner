"""Render the actual installer templates without using KVM or the network."""
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from installer.create import HERE, Media, cache_url


class CacheTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.vm = Media.__new__(Media)
        self.vm.work = Path(work.name)
        self.vm.key = "ssh-ed25519 AAAA"
        self.vm.name = "fixture-01"
        self.vm.cache = cache_url({"package_cache_url": "http://192.0.2.1:8080/"})

    def render(self, group, filename):
        self.vm.recipe = HERE / "autoinstall" / group
        return self.vm.render(filename).read_text()

    def test_cache_origin(self):
        self.assertEqual(cache_url({}), "")
        for value in ["http://u:p@host", "http://host:99999", "http://host/$x", "http://host\ncmd"]:
            with self.assertRaises(ValueError):
                cache_url({"package_cache_url": value})

    def test_bootstrap(self):
        for group, marker in [("archlinux", "/$repo/os/$arch"), ("gentoo", "/gentoo/releases/")]:
            script = self.render(group, "install.sh")
            self.assertIn(self.vm.cache + marker, script)
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        self.vm.cache = ""
        self.assertNotIn("CacheServer", self.render("archlinux", "install.sh"))
        self.assertNotIn("GENTOO_MIRRORS", self.render("gentoo", "install.sh"))

    def test_gentoo_portage_defaults(self):
        for cache in [self.vm.cache, ""]:
            self.vm.cache = cache
            script = self.render("gentoo", "install.sh")
            block = script.split("# BEGIN Argo build jobs\n")[1].split("# END Argo build jobs")[0]
            self.assertEqual(block.splitlines(), [
                'FEATURES="getbinpkg"', 'MAKEOPTS="-j6"', 'NINJAOPTS="-j6"',
            ])
            self.assertLess(script.index(block), script.index("emerge --getbinpkg"))
            self.assertEqual(f'GENTOO_MIRRORS="{cache}/gentoo https://distfiles.gentoo.org"' in script, bool(cache))
            self.assertNotIn("binrepos.conf", script)

    def test_upstream_with_and_without_cache(self):
        for cache in (self.vm.cache, ""):
            self.vm.cache = cache
            debian = self.render("debian", "preseed.cfg")
            self.assertIn("mirror/http/hostname string deb.debian.org", debian)
            self.assertNotIn("apt-setup/security_host", debian)
            ubuntu = self.render("ubuntu", "user-data")
            self.assertIn("http://archive.ubuntu.com/ubuntu/", ubuntu)
            self.assertIn("http://security.ubuntu.com/ubuntu/", ubuntu)
            self.assertNotIn("192.0.2.1", debian + ubuntu)
            for group, file, upstream in [
                ("netbsd", "rc", "https://cdn.netbsd.org/pub/pkgsrc/packages/"),
                ("dragonflybsd", "install.sh", "pkg install -y python"),
                ("freebsd", "installerconfig", "pkg install -y python"),
                ("openbsd", "install.sh", "https://cdn.openbsd.org/pub/OpenBSD"),
            ]:
                script = self.render(group, file)
                self.assertIn(upstream, script)
                for forbidden in ("192.0.2.1", "cache.pem", "FreeBSD.conf", "df-latest.conf"):
                    self.assertNotIn(forbidden, script)
                subprocess.run(["sh", "-n"], input=script, text=True, check=True)

    def test_rpm_media(self):
        self.vm.linux = Mock()
        self.vm.seed = Mock()
        self.vm.label = "Fedora-E-dvd-x86_64-45"
        for enabled in [True, False]:
            if not enabled:
                self.vm.cache = ""
            self.vm.recipe = HERE / "autoinstall/fedora"
            runpy.run_path(str(self.vm.recipe / "prepare.py"))["prepare"](self.vm)
            cmdline = self.vm.linux.call_args.args[2]
            self.assertIn("inst.repo=https://download.fedoraproject.org/pub/fedora/linux/releases/45/", cmdline)
            self.assertNotIn("repos.override.d", self.render("fedora", "ks.cfg"))
            self.vm.recipe = HERE / "autoinstall/opensuse"
            runpy.run_path(str(self.vm.recipe / "prepare.py"))["prepare"](self.vm)
            data = json.loads(self.vm.seed.call_args.args[1].read_text())
            self.assertEqual([s["name"] for s in data["scripts"]["post"]], ["tmpfs.sh"])
