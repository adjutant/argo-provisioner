#!/usr/bin/env python3
"""Configure native package clients for cache-first downloads, without installing packages."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


class Configuration:
    def __init__(self, settings, root=Path('/')):
        if settings.get('cache_url'):
            url = urlsplit(settings['cache_url'])
            if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError('Invalid cache endpoint')
            url.port  # Reject invalid/out-of-range ports before writing any files.
        self.settings, self.root = settings, root
        self.group = settings['group']
        self.directory = root / 'etc/argo-cache'
        path = self.directory / 'relay.json'
        self.previous = json.loads(path.read_text()) if path.exists() else {'routes': {}}
        self.routes, self.changes = {}, {}

    def read(self, name):
        path = self.root / name.lstrip('/')
        return path.read_text() if path.exists() else ''

    def write(self, name, text):
        path = self.root / name.lstrip('/')
        if not path.exists() or path.read_text() != text:
            self.changes[path] = text

    def files(self, pattern):
        return sorted(self.root.glob(pattern.lstrip('/')))

    def original(self, text):
        for key, route in self.previous['routes'].items():
            prefix = 'http://127.0.0.1:' + str(self.previous['port']) + '/r/' + key
            text = text.replace(prefix, route['origin'])
        return text

    def url(self, match):
        url = match[0] if hasattr(match, 'group') else match
        url = self.original(url).removeprefix('pkg+')
        found = re.match(r'(https?://[^/\s]+)(.*)', url)
        if not found:
            raise ValueError('Unsupported repository URL: ' + url)
        origin, path = found.groups()
        if '@' in origin or '?' in origin:
            raise ValueError('Repository credentials are not supported by the relay')
        if not self.settings.get('cache_url'):
            return url
        key = hashlib.sha256(origin.encode()).hexdigest()[:16]
        prefixes = {'ubuntu': '/ubuntu', 'debian': '/debian', 'fedora': '/fedora',
                    'opensuse': '/opensuse', 'gentoo': '/gentoo', 'freebsd': '/freebsd',
                    'dragonflybsd': '/dragonflybsd', 'netbsd': '/netbsd', 'openbsd': '/openbsd'}
        prefix = prefixes[self.group]
        # The router's paths include a distribution prefix, whereas these
        # upstream paths already contain it. Store only the origin here; the
        # per-request cache mapping below removes the redundant upstream path.
        self.routes[key] = {'origin': origin, 'cache_prefix': prefix}
        return 'http://127.0.0.1:' + str(self.settings['port']) + '/r/' + key + path

    def replace_urls(self, text):
        # Leave repository variable expansions (${ABI}, $releasever, ...) intact.
        return re.sub(r'(?:pkg\+)?https?://[^\s<>"\',]+', self.url, self.original(text))

    def configure(self):
        group = self.group
        if group == 'archlinux':
            path = '/etc/pacman.d/mirrorlist'
            text = self.read(path)
            text = re.sub(r'^CacheServer\s*=.*\n?', '', text, flags=re.M)
            servers = self.settings.get('arch_mirror_servers', [])
            if servers:
                text = '\n'.join('Server = ' + server for server in servers) + '\n'
            if self.settings.get('cache_url'):
                text = 'CacheServer = ' + self.settings['cache_url'].rstrip('/') + '/$repo/os/$arch\n' + text
            if not re.search(r'^Server\s*=\s*https?://', text, re.M):
                raise ValueError('Arch needs at least one independent upstream Server')
            self.write(path, text)
        elif group in ('ubuntu', 'debian'):
            paths = self.files('/etc/apt/sources.list') + self.files('/etc/apt/sources.list.d/*.sources') + self.files('/etc/apt/sources.list.d/*.list')
            for path in paths:
                text = ''.join(line if line.lstrip().startswith('#') else self.replace_urls(line)
                               for line in path.read_text().splitlines(keepends=True))
                self.write(str(path.relative_to(self.root)), text)
        elif group == 'fedora':
            defaults = self.settings['fedora_repositories']
            lines = ['# Argo: metadata upstream; optional per-package cache via loopback relay.']
            if self.settings.get('cache_url'):
                for repo, url in defaults.items():
                    lines.extend(['[' + repo + ']', 'metalink=', 'mirrorlist=', 'baseurl=' + self.url(url), ''])
            self.write('/etc/dnf/repos.override.d/95-argo-cache.repo', '\n'.join(lines) + '\n')
        elif group == 'opensuse':
            for path in self.files('/etc/zypp/repos.d/*.repo'):
                text = self.replace_urls(path.read_text())
                # A service refresh must not regenerate upstream-only URLs.
                text = re.sub(r'^service\s*=\s*openSUSE\s*$', '', text, flags=re.M)
                self.write(str(path.relative_to(self.root)), text)
            for path in self.files('/etc/zypp/services.d/openSUSE.service'):
                text = re.sub(r'^enabled\s*=.*$', 'enabled=0' if self.settings.get('cache_url') else 'enabled=1', path.read_text(), flags=re.M)
                self.write(str(path.relative_to(self.root)), text)
        elif group in ('freebsd', 'dragonflybsd'):
            self.pkg()
        elif group == 'netbsd':
            path = '/usr/pkg/etc/pkgin/repositories.conf'
            upstream = self.original(self.read(path))
            rewritten = self.replace_urls(upstream)
            self.write(path, rewritten)
            urls = [line.strip() for line in rewritten.splitlines() if line.strip() and not line.lstrip().startswith('#')]
            for path in ('/etc/pkg_install.conf', '/usr/pkg/etc/pkg_install.conf'):
                text = re.sub(r'^PKG_PATH=.*\n?', '', self.read(path), flags=re.M)
                self.write(path, text + 'PKG_PATH=' + ';'.join(urls) + '\n')
        elif group == 'openbsd':
            path = '/etc/installurl'
            self.write(path, self.replace_urls(self.read(path)))
        elif group == 'gentoo':
            path = '/etc/portage/make.conf'
            text = re.sub(r'^GENTOO_MIRRORS=.*\n?', '', self.read(path), flags=re.M)
            # Source downloads also go through the same bounded fallback, rather
            # than spending wget's complete retry budget on a failed cache.
            text += 'GENTOO_MIRRORS="' + self.url('https://distfiles.gentoo.org') + '"\n'
            self.write(path, text)
            for path in self.files('/etc/portage/binrepos.conf/*.conf'):
                self.write(str(path.relative_to(self.root)), self.replace_urls(path.read_text()))
        else:
            raise ValueError('Unsupported OS group: ' + group)
        config = dict(self.settings, routes=self.routes)
        self.write('/etc/argo-cache/relay.json', json.dumps(config, indent=2, sort_keys=True) + '\n')
        return config

    def pkg(self):
        repos = {}
        paths = self.files('/etc/pkg/*.conf') + self.files('/usr/local/etc/pkg/repos/*.conf')
        for path in paths:
            if path.name == 'zz-argo-cache.conf':
                continue
            for match in re.finditer(r'^([\w-]+):\s*\{((?:\$\{[^}]*\}|[^}])*)\}', path.read_text(), re.M):
                fields = repos.setdefault(match[1], {})
                for field in re.finditer(r'(\w+)\s*:\s*([^,\n]+)', match[2]):
                    fields[field[1]] = field[2].strip()
        lines = ['# Argo cache-first transport. Vendor repositories retain their signing policy.']
        if self.settings.get('cache_url'):
            for name, fields in repos.items():
                if 'url' not in fields or fields.get('enabled', 'yes').strip('"').lower() in ('no', 'false', '0'):
                    continue
                fields['url'] = '"' + self.url(fields['url'].strip('"')) + '"'
                fields['mirror_type'] = '"none"'
                lines += [name + ': {'] + ['  ' + k + ': ' + v + ',' for k, v in fields.items()] + ['}', '']
        self.write('/usr/local/etc/pkg/repos/zz-argo-cache.conf', '\n'.join(lines) + '\n')
        if self.settings.get('cache_url') and not self.routes:
            raise ValueError('No active pkg repositories found')

    def apply(self):
        for path, text in self.changes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                backup = self.directory / 'upstream' / path.relative_to(self.root)
                if not backup.exists():
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    backup.write_bytes(path.read_bytes())
            temporary = path.with_name(path.name + '.argo-next')
            temporary.write_text(text)
            temporary.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o644)
            temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('settings')
    parser.add_argument('--root', type=Path, default=Path('/'))
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--disable', action='store_true', help='restore direct upstream URLs')
    args = parser.parse_args()
    settings = json.loads(Path(args.settings).read_text())
    if args.disable:
        settings['cache_url'] = ''
    configuration = Configuration(settings, args.root)
    configuration.configure()
    if not args.check:
        configuration.apply()
    print(json.dumps({'changed': bool(configuration.changes), 'files': [str(p) for p in configuration.changes]}))


if __name__ == '__main__':
    main()
