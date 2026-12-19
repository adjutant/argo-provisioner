"""Configure every OS against fixtures, including repeat runs and disabling cache."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cache_config', ROOT / 'installer/cache/configure.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

FILES = {
    'archlinux': {'etc/pacman.d/mirrorlist': 'Server = https://upstream.test/$repo/os/$arch\n'},
    'ubuntu': {'etc/apt/sources.list.d/ubuntu.sources': 'Types: deb\nURIs: https://archive.ubuntu.com/ubuntu/\nSigned-By: /usr/share/keyrings/ubuntu.gpg\n'},
    'debian': {'etc/apt/sources.list': 'deb https://deb.debian.org/debian trixie main\n'},
    'fedora': {},
    'opensuse': {'etc/zypp/repos.d/oss.repo': '[oss]\nbaseurl=https://cdn.opensuse.org/distribution/leap/$releasever/repo/oss\nservice=openSUSE\ngpgcheck=1\n',
                 'etc/zypp/services.d/openSUSE.service': '[openSUSE]\nenabled=1\n'},
    'freebsd': {'etc/pkg/FreeBSD.conf': 'FreeBSD-ports: {\n url: "pkg+https://pkg.FreeBSD.org/${ABI}/quarterly",\n signature_type: "fingerprints",\n mirror_type: "srv",\n enabled: yes\n}\n',
                'usr/local/etc/pkg/repos/FreeBSD.conf': 'FreeBSD-ports: { priority: 2 }\n'},
    'dragonflybsd': {'usr/local/etc/pkg/repos/df-latest.conf': 'Avalon: {\n url: https://mirror-master.dragonflybsd.org/dports/${ABI}/LATEST,\n enabled: yes\n}\n'},
    'netbsd': {'usr/pkg/etc/pkgin/repositories.conf': 'https://cdn.netbsd.org/pub/pkgsrc/packages/NetBSD/amd64/11.1/All\n'},
    'openbsd': {'etc/installurl': 'https://cdn.openbsd.org/pub/OpenBSD\n'},
    'gentoo': {'etc/portage/make.conf': 'FEATURES="getbinpkg"\n',
               'etc/portage/binrepos.conf/gentoo.conf': '[gentoo]\nsync-uri = https://distfiles.gentoo.org/releases/amd64/binpackages/\nverify-signature = true\n'},
}


class ConfigurationTest(unittest.TestCase):
    def settings(self, group):
        return {'group': group, 'port': 18080, 'cache_url': 'http://192.0.2.1:8080',
                'fedora_repositories': {'fedora': 'https://download.fedoraproject.org/pub/fedora/linux/releases/$releasever/Everything/$basearch/os/'}}

    def test_all_clients_are_idempotent_and_can_return_to_upstream(self):
        for group, files in FILES.items():
            with self.subTest(group=group), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for name, content in files.items():
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content)
                settings = self.settings(group)
                config = module.Configuration(settings, root)
                result = config.configure()
                self.assertTrue(config.changes)
                self.assertFalse((root / 'etc/argo-cache/relay.json').exists(), 'Planning must not mutate files')
                config.apply()
                if group == 'archlinux':
                    self.assertIn('CacheServer = http://192.0.2.1:8080/', (root / 'etc/pacman.d/mirrorlist').read_text())
                else:
                    self.assertTrue(result['routes'])
                    self.assertTrue(any('http://127.0.0.1:18080/r/' in p.read_text() for p in root.rglob('*')
                                        if p.is_file() and 'upstream' not in p.parts and p.suffix != '.json'))
                again = module.Configuration(settings, root)
                again.configure()
                self.assertFalse(again.changes, list(again.changes))
                settings['cache_url'] = ''
                disable = module.Configuration(settings, root)
                disable.configure()
                disable.apply()
                for path in root.rglob('*'):
                    if path.is_file() and 'upstream' not in path.parts:
                        self.assertNotIn('http://127.0.0.1:', path.read_text())
                if group == 'freebsd':
                    # The native source has never had its signing policy rewritten.
                    self.assertIn('signature_type: "fingerprints"', (root / 'etc/pkg/FreeBSD.conf').read_text())

    def test_pkg_preserves_repository_policy_and_user_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, content in FILES['freebsd'].items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(content)
            config = module.Configuration(self.settings('freebsd'), root)
            config.configure(); config.apply()
            text = (root / 'usr/local/etc/pkg/repos/zz-argo-cache.conf').read_text()
            self.assertIn('signature_type: "fingerprints"', text)
            self.assertIn('priority: 2', text)
            self.assertIn('${ABI}/quarterly', text)
            self.assertIn('mirror_type: "none"', text)

    def test_arch_rejects_cache_without_independent_upstream(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, 'independent upstream'):
                module.Configuration(self.settings('archlinux'), Path(directory)).configure()
