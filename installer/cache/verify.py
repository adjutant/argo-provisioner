#!/usr/bin/env python3
"""Download one package to verify upstream fallback without changing client settings.

Pass a package URL printed by the native client (upstream or local transport).
No packages are installed, no files are changed, and the real cache stays up.
"""
import argparse
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
from urllib.parse import urlsplit
from urllib.request import Request

from relay import Relay, package_path


class Missing(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(404)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, *_):
        pass


@contextmanager
def serving(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port)
    finally:
        server.shutdown()
        server.server_close()


def digest(opener, url):
    value = hashlib.sha256()
    size = 0
    with opener.open(Request(url, headers={'Accept-Encoding': 'identity'}), timeout=120) as response:
        while chunk := response.read(65536):
            value.update(chunk)
            size += len(chunk)
    return size, value.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url')
    parser.add_argument('--config', default='/etc/argo-cache/relay.json')
    args = parser.parse_args()
    with open(args.config) as source:
        config = json.load(source)
    url = urlsplit(args.url)
    if url.hostname == '127.0.0.1':
        parts = url.path.split('/', 3)
        if len(parts) != 4 or parts[1] != 'r' or parts[2] not in config['routes']:
            parser.error('Unknown transport route')
        key, suffix = parts[2], '/' + parts[3]
    else:
        origin = url.scheme + '://' + url.netloc
        keys = [key for key, route in config['routes'].items() if route['origin'] == origin]
        if len(keys) != 1:
            parser.error('URL must use one of this guest\'s configured upstream origins')
        key, suffix = keys[0], url.path
    if url.query or not package_path(config['group'], suffix):
        parser.error('Pass a package artifact URL, without a query string')
    config.update(cache_timeout=1, cache_budget=2)
    transport = Relay(config, ('127.0.0.1', 0))
    baseline = digest(transport.opener, config['routes'][key]['origin'] + suffix)
    transport.server_close()
    if baseline[0] == 0:
        parser.error('Upstream returned an empty package')
    results = {'bytes': baseline[0], 'sha256': baseline[1]}
    path = '/r/' + key + suffix
    with serving(ThreadingHTTPServer(('127.0.0.1', 0), Missing)) as cache:
        config['cache_url'] = cache
        with serving(Relay(config, ('127.0.0.1', 0))) as transport_url:
            results['cache_404_fallback'] = digest(transport.opener, transport_url + path) == baseline
    # Reserve and close a local ephemeral port to simulate a refused connection.
    with socket.socket() as unused:
        unused.bind(('127.0.0.1', 0))
        port = unused.getsockname()[1]
    config['cache_url'] = 'http://127.0.0.1:' + str(port)
    with serving(Relay(config, ('127.0.0.1', 0))) as transport_url:
        results['cache_offline_fallback'] = digest(transport.opener, transport_url + path) == baseline
    print(json.dumps(results, sort_keys=True))
    if not results['cache_404_fallback'] or not results['cache_offline_fallback']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
