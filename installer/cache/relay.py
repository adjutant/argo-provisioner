#!/usr/bin/env python3
"""Loopback package downloader: optional cache, then the original upstream.

Metadata never visits the cache. Native package managers retain responsibility
for repository signatures and package integrity. No third-party Python modules.
"""
import argparse
import json
import os
import pwd
import shutil
import signal
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener


def package_path(group, path):
    path = urlsplit(path).path
    if group in ('debian', 'ubuntu'):
        return '/pool/' in path and path.endswith(('.deb', '.udeb'))
    if group in ('fedora', 'opensuse'):
        return path.endswith('.rpm')
    if group in ('freebsd', 'dragonflybsd', 'netbsd'):
        return '/All/' in path and path.endswith(('.pkg', '.txz', '.tgz'))
    if group == 'openbsd':
        return ('/packages/' in path or '/packages-stable/' in path) and path.endswith('.tgz')
    if group == 'gentoo':
        return path.endswith(('.gpkg.tar', '.tbz2', '.tar.xz', '.tar.gz', '.tar.bz2',
                              '.tar.zst', '.zip', '.crate', '.jar', '.patch.gz'))
    return False


def cache_path(group, route, suffix):
    """Translate an upstream URL path to the router's existing cache namespace."""
    prefix = route['cache_prefix']
    strip = {'ubuntu': '/ubuntu', 'debian': '/debian',
             'fedora': '/pub/fedora/linux', 'dragonflybsd': '/dports',
             'netbsd': '/pub/pkgsrc/packages', 'openbsd': '/pub/OpenBSD'}.get(group, '')
    if group == 'debian' and suffix.startswith('/debian-security/'):
        prefix, strip = '/debian-security', '/debian-security'
    if group == 'ubuntu' and 'security.ubuntu.com' in route['origin']:
        prefix = '/ubuntu-security'
    if strip and suffix.startswith(strip + '/'):
        suffix = suffix[len(strip):]
    return prefix + suffix


class Relay(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, config, address=None):
        self.config = config
        # A proxy environment must not accidentally route upstream through cache.
        self.opener = build_opener(ProxyHandler({}))
        super().__init__(address or ('127.0.0.1', config['port']), Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def handle(self):
        # Native package clients may close a keepalive socket after probing it.
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            pass

    def do_HEAD(self):
        self.transfer(head=True)

    def do_GET(self):
        self.transfer()

    def transfer(self, head=False):
        config = self.server.config
        parts = self.path.split('/', 3)
        if len(parts) != 4 or parts[1] != 'r' or parts[2] not in config['routes']:
            self.send_error(404)
            return
        route = config['routes'][parts[2]]
        suffix = '/' + parts[3]
        parsed = urlsplit(suffix)
        if any(part in ('.', '..') for part in parsed.path.split('/')):
            self.send_error(400)
            return
        upstream = route['origin'] + suffix
        headers = {'Accept-Encoding': 'identity'}
        for name in ('Range', 'If-Modified-Since', 'If-None-Match'):
            if name in self.headers:
                headers[name] = self.headers[name]
        cached = config.get('cache_url') and package_path(config['group'], suffix) and not parsed.query and not head
        if cached:
            try:
                cached = self.from_cache(config['cache_url'].rstrip('/') + cache_path(config['group'], route, suffix), headers)
            except OSError as error:
                self.log_error('cache unavailable locally (%s); using upstream', error)
                cached = None
        if cached:
            status, response_headers, body = cached
            self.log_message('cache HIT %s', upstream)
            try:
                self.respond(status, response_headers, body)
            finally:
                body.close()
            return
        try:
            request = Request(upstream, headers=headers, method='HEAD' if head else 'GET')
            try:
                response = self.server.opener.open(request, timeout=config.get('upstream_timeout', 120))
            except HTTPError as error:
                response = error
            with response:
                self.respond(response.code, response.headers, response, head)
        except (OSError, ValueError) as error:
            self.log_error('upstream failed: %s', error)
            self.close_connection = True

    def from_cache(self, url, headers):
        """Buffer before replying so errors/truncation can safely fall back."""
        config = self.server.config
        body = tempfile.TemporaryFile()
        deadline = time.monotonic() + config.get('cache_budget', 20)
        try:
            request = Request(url, headers=headers)
            with self.server.opener.open(request, timeout=config.get('cache_timeout', 5)) as response:
                if response.code not in (200, 206):
                    raise ValueError('unexpected cache status')
                received = 0
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('cache time budget exhausted')
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    body.write(chunk)
                    received += len(chunk)
                expected = response.headers.get('Content-Length')
                if expected is not None and received != int(expected):
                    raise ValueError('truncated cache response')
                body.seek(0)
                return response.code, response.headers, body
        except Exception as error:
            # This entire optimization is optional, including local spool errors.
            if isinstance(error, HTTPError):
                error.close()
            body.close()
            self.log_message('cache MISS/error (%s); using upstream', error)
            return None

    def respond(self, status, headers, body, head=False):
        self.send_response(status)
        for name in ('Content-Length', 'Content-Type', 'Content-Range', 'Accept-Ranges',
                     'Last-Modified', 'ETag'):
            if name in headers:
                self.send_header(name, headers[name])
        if 'Content-Length' not in headers:
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.end_headers()
        if not head:
            try:
                shutil.copyfileobj(body, self.wfile, 65536)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config')
    parser.add_argument('--daemon', action='store_true')
    parser.add_argument('--pidfile')
    parser.add_argument('--logfile')
    parser.add_argument('--user')
    args = parser.parse_args()
    config = json.loads(open(args.config).read())
    for route in config['routes'].values():
        url = urlsplit(route['origin'])
        if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.path:
            parser.error('Invalid upstream origin')
    if args.daemon:
        if not args.pidfile or not args.logfile:
            parser.error('Daemon mode requires pidfile and logfile')
        if os.fork():
            return
        os.setsid()
        if os.fork():
            os._exit(0)
        with open('/dev/null', 'rb') as source, open(args.logfile, 'ab', buffering=0) as log:
            os.dup2(source.fileno(), 0)
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
        with open(args.pidfile, 'w') as pidfile:
            pidfile.write(str(os.getpid()) + '\n')
    if args.user:
        user = pwd.getpwnam(args.user)
        os.initgroups(user.pw_name, user.pw_gid)
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
    signal.signal(signal.SIGTERM, lambda *_: exit(0))
    Relay(config).serve_forever()


if __name__ == '__main__':
    main()
