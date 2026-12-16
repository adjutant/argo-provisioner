"""Render the actual installer templates without using KVM or the network."""
from pathlib import Path
import subprocess
import tempfile
import unittest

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

    def render(self, group, filename, **values):
        self.vm.recipe = HERE / "autoinstall" / group
        return self.vm.render(filename, **values).read_text()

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

    def test_apt(self):
        debian = self.render("debian", "preseed.cfg")
        self.assertIn("mirror/http/hostname string 192.0.2.1:8080", debian)
        self.assertIn("apt-setup/security_host string 192.0.2.1:8080", debian)
        self.assertNotIn("deb.debian.org", debian)
        ubuntu = self.render("ubuntu", "user-data")
        self.assertIn(self.vm.cache + "/ubuntu/", ubuntu)
        self.assertIn(self.vm.cache + "/ubuntu-security/", ubuntu)
        self.vm.cache = ""
        self.assertIn("deb.debian.org", self.render("debian", "preseed.cfg"))
        self.assertNotIn("mirror-selection", self.render("ubuntu", "user-data"))
