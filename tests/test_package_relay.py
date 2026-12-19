"""Real HTTP fixtures exercise package-level cache failure and direct fallback."""
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen
from pathlib import Path

spec = importlib.util.spec_from_file_location('relay', Path(__file__).resolve().parents[1] / 'installer/cache/relay.py')
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


class Origin(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append(self.path)
        if self.server.mode == 'timeout':
            time.sleep(0.2)
        code = self.server.code
        self.send_response(code)
        data = b'package' if code == 200 else b'error'
        self.send_header('Content-Length', str(len(data) + (3 if self.server.mode == 'truncated' else 0)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass
        self.close_connection = True

    def log_message(self, *_):
        pass


class RelayTest(unittest.TestCase):
    def server(self, server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        self.cache = self.server(ThreadingHTTPServer(('127.0.0.1', 0), Origin))
        self.upstream = self.server(ThreadingHTTPServer(('127.0.0.1', 0), Origin))
        for server in (self.cache, self.upstream):
            server.mode, server.code, server.requests = '', 200, []
        config = {'group': 'ubuntu', 'port': 0, 'cache_timeout': 0.05,
                  'cache_budget': 1, 'cache_url': self.url(self.cache),
                  'routes': {'fixture': {'origin': self.url(self.upstream), 'cache_prefix': '/ubuntu'}}}
        self.relay = self.server(relay.Relay(config, ('127.0.0.1', 0)))

    def url(self, server):
        return 'http://127.0.0.1:' + str(server.server_port)

    def fetch(self, path='/pool/main/p/package.deb'):
        with urlopen(self.url(self.relay) + '/r/fixture' + path, timeout=3) as response:
            return response.read()

    def test_hit_does_not_contact_upstream(self):
        self.assertEqual(self.fetch(), b'package')
        self.assertEqual(self.cache.requests, ['/ubuntu/pool/main/p/package.deb'])
        self.assertEqual(self.upstream.requests, [])

    def test_miss_and_server_error_use_upstream(self):
        for code in (404, 403, 500, 503):
            self.cache.code = code
            self.assertEqual(self.fetch(), b'package')
        self.assertEqual(len(self.upstream.requests), 4)

    def test_partial_cache_response_is_discarded(self):
        self.cache.mode = 'truncated'
        self.assertEqual(self.fetch(), b'package')
        self.assertEqual(len(self.upstream.requests), 1)

    def test_timeout_uses_upstream(self):
        self.cache.mode = 'timeout'
        self.assertEqual(self.fetch(), b'package')
        self.assertEqual(len(self.upstream.requests), 1)

    def test_connection_refused_uses_upstream(self):
        self.relay.config['cache_url'] = 'http://127.0.0.1:1'
        self.assertEqual(self.fetch(), b'package')

    def test_metadata_bypasses_cache(self):
        self.assertEqual(self.fetch('/dists/resolute/InRelease'), b'package')
        self.assertEqual(self.cache.requests, [])
        self.assertEqual(self.upstream.requests, ['/dists/resolute/InRelease'])

    def test_upstream_error_is_not_hidden(self):
        self.cache.code = 404
        self.upstream.code = 503
        with self.assertRaises(HTTPError) as error:
            self.fetch()
        self.assertEqual(error.exception.code, 503)

    def test_unknown_route_is_rejected(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url(self.relay) + '/r/unknown/file.deb')
        self.assertEqual(error.exception.code, 404)

    def test_repository_catalogs_are_never_packages(self):
        for group, path in [('freebsd', '/ABI/quarterly/packagesite.pkg'),
                            ('dragonflybsd', '/ABI/LATEST/meta.txz'),
                            ('netbsd', '/All/pkg_summary.gz'),
                            ('openbsd', '/8.0/amd64/base80.tgz'),
                            ('gentoo', '/releases/amd64/Packages')]:
            self.assertFalse(relay.package_path(group, path), (group, path))
        for group, path in [('freebsd', '/ABI/All/a.pkg'), ('dragonflybsd', '/ABI/All/a.txz'),
                            ('netbsd', '/All/a.tgz'), ('openbsd', '/8.0/packages/amd64/a.tgz'),
                            ('gentoo', '/releases/amd64/a.gpkg.tar'), ('fedora', '/a.rpm'),
                            ('opensuse', '/a.rpm'), ('debian', '/pool/a.deb')]:
            self.assertTrue(relay.package_path(group, path), (group, path))

    def test_router_paths_match_the_existing_cache_namespaces(self):
        cases = [
            ('ubuntu', 'https://archive.ubuntu.com', '/ubuntu/pool/a.deb', '/ubuntu/pool/a.deb'),
            ('ubuntu', 'https://security.ubuntu.com', '/ubuntu/pool/a.deb', '/ubuntu-security/pool/a.deb'),
            ('debian', 'https://deb.debian.org', '/debian/pool/a.deb', '/debian/pool/a.deb'),
            ('debian', 'https://security.debian.org', '/debian-security/pool/a.deb', '/debian-security/pool/a.deb'),
            ('fedora', 'https://download.fedoraproject.org', '/pub/fedora/linux/releases/45/a.rpm', '/fedora/releases/45/a.rpm'),
            ('opensuse', 'https://cdn.opensuse.org', '/distribution/a.rpm', '/opensuse/distribution/a.rpm'),
            ('freebsd', 'https://pkg.FreeBSD.org', '/ABI/All/a.pkg', '/freebsd/ABI/All/a.pkg'),
            ('dragonflybsd', 'https://mirror-master.dragonflybsd.org', '/dports/ABI/All/a.pkg', '/dragonflybsd/ABI/All/a.pkg'),
            ('netbsd', 'https://cdn.netbsd.org', '/pub/pkgsrc/packages/All/a.tgz', '/netbsd/All/a.tgz'),
            ('openbsd', 'https://cdn.openbsd.org', '/pub/OpenBSD/8.0/packages/amd64/a.tgz', '/openbsd/8.0/packages/amd64/a.tgz'),
            ('gentoo', 'https://distfiles.gentoo.org', '/releases/a.gpkg.tar', '/gentoo/releases/a.gpkg.tar'),
        ]
        for group, origin, path, expected in cases:
            with self.subTest(group=group):
                self.assertEqual(relay.cache_path(group, {'origin': origin, 'cache_prefix': '/' + group}, path), expected)
