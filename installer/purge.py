#!/usr/bin/env python3
"""Remove inventory guests and their dedicated disks on an explicit local KVM host."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import shutil
import subprocess
import tomllib
import xml.etree.ElementTree as ET


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def validate_domain(xml, name, pool, network):
    domain = ET.fromstring(xml)
    disks = domain.findall('./devices/disk')
    source = domain.find('./devices/disk/source')
    interfaces = domain.findall('./devices/interface')
    nic = domain.find('./devices/interface/source')
    if (domain.findtext('name') != name or len(disks) != 1
            or disks[0].get('device') != 'disk' or source is None
            or {k: v for k, v in source.attrib.items() if k != 'index'}
            != {'pool': pool, 'volume': name + '.qcow2'}
            or len(interfaces) != 1 or nic is None or nic.get('network') != network
            or domain.find('./os/nvram') is not None):
        raise ValueError(f'Refusing unexpected domain configuration: {name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory', type=Path, default=Path(__file__).with_name('inventory.toml'))
    parser.add_argument('--uri', required=True, choices=['qemu:///system', 'qemu:///session'])
    parser.add_argument('--execute', action='store_true', help='Delete; default is validation only')
    parser.add_argument('--known-hosts', type=Path, default=Path.home() / '.ssh/known_hosts')
    args = parser.parse_args()
    inventory = tomllib.loads(args.inventory.read_text())
    settings = inventory['all']['vars']
    if settings['kvm_host'] not in ('localhost', '127.0.0.1', '::1') or settings['kvm_uri'] != args.uri:
        parser.error('Run on the configured local KVM host with its inventory URI')
    pool, network = settings['kvm_disk_pool'], settings['kvm_network']
    virsh = ['virsh', '-c', args.uri]
    pool_xml = ET.fromstring(run(*virsh, 'pool-dumpxml', pool))
    if pool_xml.get('type') != 'dir':
        parser.error('Expected a directory disk pool')
    disk_dir = Path(pool_xml.findtext('target/path')).resolve(strict=True)
    work_dir = Path(settings['kvm_work_dir']).resolve(strict=True)
    if disk_dir == work_dir or disk_dir in work_dir.parents or work_dir in disk_dir.parents:
        parser.error('Disk pool and installer staging must be separate')
    guests = {}
    for group in inventory.values():
        for name, values in group.get('hosts', {}).items():
            if not re.fullmatch(r'[a-z][a-z0-9-]{0,62}', name) or name in guests:
                parser.error('Invalid or duplicate inventory hostname')
            guests[name] = str(ipaddress.ip_address(values['ansible_host']))
    if not guests:
        parser.error('Inventory contains no guests')
    domains = run(*virsh, 'list', '--all', '--name').splitlines()
    # Validate every target, live definition and storage reference before any deletion.
    for name in domains:
        for flags in (['--inactive'], []):
            xml = run(*virsh, 'dumpxml', name, *flags)
            if name in guests:
                validate_domain(xml, name, pool, network)
            else:
                domain = ET.fromstring(xml)
                for source in domain.findall('./devices/disk/source'):
                    for target in guests:
                        if (source.get('pool') == pool and source.get('volume') == target + '.qcow2'
                                or source.get('file') == str(disk_dir / (target + '.qcow2'))):
                            raise ValueError(f'{name} shares a target disk; refusing purge')
    for name in guests:
        disk, stage = disk_dir / (name + '.qcow2'), work_dir / name
        if disk.is_symlink() or stage.is_symlink():
            raise ValueError(f'Refusing symlink for {name}')
        if disk.exists() and not disk.is_file() or stage.exists() and not stage.is_dir():
            raise ValueError(f'Unexpected disk or staging type for {name}')
        if disk.exists():
            actual = Path(run(*virsh, 'vol-path', '--pool', pool, name + '.qcow2'))
            if actual != disk:
                raise ValueError(f'Unexpected volume path for {name}: {actual}')
        print(f'{name}: remove domain, {disk}, {stage}; forget SSH keys for {guests[name]}', flush=True)
    if not args.execute:
        print('Validated only. Add --execute to delete all listed inventory guests.')
        return
    for name, address in guests.items():
        if name in domains:
            if run(*virsh, 'domstate', name) != 'shut off':
                run(*virsh, 'destroy', name)
            run(*virsh, 'undefine', name, '--managed-save', '--snapshots-metadata', '--checkpoints-metadata')
        disk, stage = disk_dir / (name + '.qcow2'), work_dir / name
        if disk.exists():
            run(*virsh, 'vol-delete', '--pool', pool, name + '.qcow2')
        if stage.exists():
            shutil.rmtree(stage)
        if args.known_hosts.is_file():
            for identity in (name, address):
                run('ssh-keygen', '-f', str(args.known_hosts), '-R', identity)
        print(f'Purged {name}', flush=True)
    remaining = set(run(*virsh, 'list', '--all', '--name').splitlines())
    if remaining.intersection(guests) or any((disk_dir / (name + '.qcow2')).exists() or (work_dir / name).exists() for name in guests):
        raise ValueError('Purge verification failed')
    print('Verified: all inventory domains, dedicated disks and staging removed. Shared network and ISOs preserved.')


if __name__ == '__main__':
    os.environ['LC_ALL'] = 'C'
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
