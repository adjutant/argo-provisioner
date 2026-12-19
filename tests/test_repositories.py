"""Run the repository migration on disposable local trees with no network."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HTTP = "http://192.0.2.1:8080"
TLS = "https://cache.test:8443"
FILES = {
    "archlinux": [("/etc/pacman.d/mirrorlist", f"CacheServer = {HTTP}/$repo/os/$arch", HTTP)],
    "ubuntu": [("/etc/apt/sources.list.d/ubuntu.sources",
                f"URIs: {HTTP}/ubuntu/\nSuites: test\n\nURIs: {HTTP}/ubuntu-security/",
                "URIs: http://archive.ubuntu.com/ubuntu/\nSuites: test\n\nURIs: http://security.ubuntu.com/ubuntu/ http://archive.ubuntu.com/ubuntu/")],
    "debian": [("/etc/apt/sources.list",
                f"deb {HTTP}/debian trixie main\ndeb {HTTP}/debian-security trixie-security main",
                "deb http://deb.debian.org/debian trixie main\ndeb http://security.debian.org/debian-security trixie-security main")],
    "gentoo": [("/etc/portage/binrepos.conf/gentoo.conf",
                f"sync-uri = {HTTP}/gentoo/releases/amd64/binpackages",
                "sync-uri = https://distfiles.gentoo.org/releases/amd64/binpackages")],
    "fedora": [("/etc/dnf/repos.override.d/90-argo.repo",
                f"[fedora]\nmetalink=\nbaseurl={HTTP}/fedora/releases/ direct\n\n"
                f"[updates]\nmetalink=\nbaseurl={HTTP}/fedora/updates/ direct",
                "# Restored vendor fedora mirrors\n\n# Restored vendor updates mirrors")],
    "opensuse": [("/etc/zypp/services.d/openSUSE.service", "url=dir:/etc/zypp/argo",
                  "url=dir:/usr/share/zypp/local/service/openSUSE"),
                 ("/etc/zypp/repos.d/oss.repo", f"baseurl={HTTP}/opensuse/distribution/",
                  "baseurl=http://cdn.opensuse.org/distribution/")],
    "freebsd": [("/usr/local/etc/pkg/repos/FreeBSD.conf",
                 ('url: "' + HTTP + '/freebsd/$' + '{ABI}/quarterly",\n  mirror_type: "none",\n') * 2,
                 ('url: "pkg+https://pkg.FreeBSD.org/$' + '{ABI}/quarterly",\n  mirror_type: "srv",\n') * 2)],
    "dragonflybsd": [("/usr/local/etc/pkg.conf",
                      'PKG_ENV: { SSL_CA_CERT_FILE: "/usr/local/etc/pkg/cache.pem" }', ""),
                     ("/usr/local/etc/pkg/repos/df-latest.conf", f"url: {TLS}/dragonflybsd/abc",
                      "url: https://mirror-master.dragonflybsd.org/dports/abc")],
    "netbsd": [("/etc/openssl/certs.conf", "path /etc/openssl/argo", ""),
               ("/usr/pkg/etc/pkgin/repositories.conf", f"{TLS}/netbsd/NetBSD/amd64/11.1/All",
                "https://cdn.netbsd.org/pub/pkgsrc/packages/NetBSD/amd64/11.1/All")],
    "openbsd": [("/etc/installurl", f"{HTTP}/openbsd", "https://cdn.openbsd.org/pub/OpenBSD")],
}


class RepositoryTest(unittest.TestCase):
    def test_upstream_migration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installer = root / "installer"
            (installer / "tasks").mkdir(parents=True)
            shutil.copy(ROOT / "argo", root)
            shutil.copy(ROOT / "installer/repositories.yml", installer)
            shutil.copy(ROOT / "installer/tasks/package-cache.yml", installer / "tasks")
            source = (ROOT / "installer/tasks/restore-repositories.yml").read_text()
            # Redirect every lookup to a fixture and replace all privileged commands.
            source = source.replace('paths: "{{ item[0] }}"', 'paths: "{{ playbook_dir }}/{{ inventory_hostname }}{{ item[0] }}"')
            source = source.replace('ansible.builtin.command: /usr/sbin/certctl rehash', 'ansible.builtin.command: /bin/true')
            source = source.replace('ansible.builtin.command: "{{ refresh[distro] }}"', 'ansible.builtin.command: /bin/true')
            self.assertIn('paths: "{{ playbook_dir }}/{{ inventory_hostname }}', source)
            self.assertEqual(source.count("ansible.builtin.command: /bin/true"), 2)
            (installer / "tasks/restore-repositories.yml").write_text(source.replace('poll: 5', 'poll: 1'))
            inv = ['[all.vars]', 'ansible_connection = "local"', 'package_install_timeout = 60', 'manage_package_cache = false',
                   f'legacy_cache_url = "{HTTP}"', f'legacy_cache_tls_url = "{TLS}"']
            for group, files in FILES.items():
                inv += [f'[{group}.hosts]', f'test-{group} = {{}}']
                for name, old, _ in files:
                    dest = installer / f"test-{group}" / name.lstrip("/")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(old + "\n# preserve me\n")
            (installer / "inventory.toml").write_text("\n".join(inv))
            for flags in (["--check"], [], []):
                result = subprocess.run(["./argo", "repositories", *flags], cwd=root,
                                        env=dict(os.environ, ANSIBLE_NOCOWS="1", UV_OFFLINE="1"),
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                for group, files in FILES.items():
                    for name, old, expected in files:
                        contents = (installer / f"test-{group}" / name.lstrip("/")).read_text()
                        self.assertIn("# preserve me", contents)
                        self.assertIn(old if flags else expected, contents)
                        if not flags and group != "archlinux":
                            self.assertNotIn(HTTP, contents)
                            self.assertNotIn(TLS, contents)
                            self.assertNotIn("cache.pem", contents)
                            self.assertNotIn("path /etc/openssl/argo", contents)
            self.assertEqual(result.stdout.count("changed=0"), len(FILES))
            zypp = installer / "test-opensuse/etc/zypp"
            self.assertFalse(list(zypp.glob("*.d/*~")))
            self.assertEqual(len(list(zypp.glob("*~"))), 2)

            # Guests first repaired to the single official security URI get the alternate too.
            sources = installer / "test-ubuntu/etc/apt/sources.list.d/ubuntu.sources"
            sources.write_text("URIs: http://security.ubuntu.com/ubuntu/\nSuites: test-security\n")
            subprocess.run(["./argo", "repositories", "--limit", "ubuntu"], cwd=root,
                           env=dict(os.environ, ANSIBLE_NOCOWS="1", UV_OFFLINE="1"),
                           check=True, capture_output=True, timeout=30)
            self.assertEqual(sources.read_text(), "URIs: http://security.ubuntu.com/ubuntu/ "
                             "http://archive.ubuntu.com/ubuntu/\nSuites: test-security\n")

            # An unexpected override must not be reported as successfully restored.
            override = installer / "test-fedora/etc/dnf/repos.override.d/90-argo.repo"
            override.write_text(f"[custom]\nbaseurl={HTTP}/other/\n")
            failure = subprocess.run(["./argo", "repositories", "--limit", "fedora"], cwd=root,
                                     env=dict(os.environ, ANSIBLE_NOCOWS="1", UV_OFFLINE="1"),
                                     capture_output=True, text=True, timeout=30)
            self.assertEqual(failure.returncode, 2, failure.stdout + failure.stderr)
            self.assertIn("Fail if a managed repository", failure.stdout)
            self.assertEqual(override.read_text(), f"[custom]\nbaseurl={HTTP}/other/\n")
