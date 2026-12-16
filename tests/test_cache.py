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

    def test_tls(self):
        with self.assertRaises(ValueError):
            cache_url({"package_cache_tls_url": "http://cache.test"}, tls=True)
        self.vm.cache = cache_url({"package_cache_tls_url": "https://cache.test:8443"}, tls=True)
        self.vm.cache_cert = self.vm.work / "cache.crt"
        subprocess.run(["openssl", "req", "-new", "-newkey", "ec", "-pkeyopt",
                        "ec_paramgen_curve:prime256v1", "-x509", "-nodes", "-days", "1",
                        "-addext", "subjectAltName=DNS:cache.test",
                        "-subj", "/CN=cache.test", "-keyout", self.vm.work / "key",
                        "-out", self.vm.cache_cert], check=True, capture_output=True)
        for group, file in [("netbsd", "rc"), ("dragonflybsd", "install.sh")]:
            script = self.render(group, file)
            self.assertIn("https://cache.test:8443/" + group, script)
            self.assertIn("BEGIN CERTIFICATE", script)
            self.assertNotIn("PRIVATE KEY", script)
            subprocess.run(["sh", "-n"], input=script, text=True, check=True)
        self.vm.cache = ""
        self.assertIn("https://cdn.netbsd.org", self.render("netbsd", "rc"))
        self.assertNotIn("PKG_ENV", self.render("dragonflybsd", "install.sh"))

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
            self.assertEqual(f'|{cache}/gentoo/releases/|' in script, bool(cache))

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

    def test_signed_bsd(self):
        freebsd = self.render("freebsd", "installerconfig")
        self.assertLess(freebsd.index(self.vm.cache + "/freebsd/"), freebsd.index("pkg install"))
        self.assertIn('mirror_type: "none"', freebsd)
        openbsd = self.render("openbsd", "install.sh")
        self.assertLess(openbsd.index(self.vm.cache + "/openbsd"), openbsd.index("pkg_add"))
        self.vm.cache = ""
        self.assertNotIn("installurl", self.render("openbsd", "install.sh"))
        self.assertNotIn("FreeBSD.conf", self.render("freebsd", "installerconfig"))

    def test_openbsd_python_install_has_no_console_input(self):
        script = self.render("openbsd", "install.sh")
        first_boot = script.split("<<'FIRSTBOOT'\n", 1)[1].split("\nFIRSTBOOT", 1)[0]
        pkg_add = self.vm.work / "pkg_add"
        pkg_add.write_text('#!/bin/sh\ntest "$*" = "-I python%3" && test /dev/stdin -ef /dev/null\n')
        pkg_add.chmod(0o755)
        subprocess.run(["sh", "-ec", 'PATH="$1:$PATH"\n' + first_boot, "sh", self.vm.work],
                       input="console input\n", text=True, timeout=3, check=True)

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
            self.assertEqual("inst.repo=http://192.0.2.1:8080/fedora/releases/45/" in cmdline, enabled)
            self.assertEqual("repos.override.d" in self.render("fedora", "ks.cfg"), enabled)
            self.vm.recipe = HERE / "autoinstall/opensuse"
            runpy.run_path(str(self.vm.recipe / "prepare.py"))["prepare"](self.vm)
            data = json.loads(self.vm.seed.call_args.args[1].read_text())
            scripts = data["scripts"]["post"]
            self.assertEqual(len(scripts), 2 if enabled else 1)
            if enabled:
                self.assertIn(self.vm.cache + "/opensuse", scripts[1]["content"])
                subprocess.run(["sh", "-n"], input=scripts[1]["content"], text=True, check=True)
