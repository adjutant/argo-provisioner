#!/usr/bin/env python3
"""Create independent boot images without relocating active VM disks.

Run on the inventory's local KVM host. Each selected running guest is gracefully
shut down, copied through libvirt, and restarted before proceeding to the next.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import time
import tomllib
import xml.etree.ElementTree as ET


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def image_xml(name, source):
    source = ET.fromstring(source)
    if source.find('./target/format').get('type') != 'qcow2':
        raise ValueError('Expected a QCOW2 source volume')
    root = ET.Element('volume', type='file')
    ET.SubElement(root, 'name').text = name
    ET.SubElement(root, 'capacity', unit='bytes').text = str(int(source.findtext('capacity')))
    ET.SubElement(ET.SubElement(root, 'target'), 'format', type='qcow2')
    return ET.tostring(root, encoding='unicode')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hosts', nargs='+')
    parser.add_argument('--inventory', type=Path, default=Path(__file__).with_name('inventory.toml'))
    parser.add_argument('--uri', required=True, choices=['qemu:///system', 'qemu:///session'])
    parser.add_argument('--pool', required=True, help='Destination image pool; source pool stays unchanged')
    parser.add_argument('--label', default='provisioned-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    parser.add_argument('--output', type=Path, required=True, help='New directory for image manifests and domain XML')
    parser.add_argument('--shutdown-timeout', type=int, default=180)
    args = parser.parse_args()
    inv = tomllib.loads(args.inventory.read_text())
    settings = inv['all']['vars']
    hosts = {name: values for group in inv.values() for name, values in group.get('hosts', {}).items()}
    if (settings['kvm_host'] not in ('localhost', '127.0.0.1', '::1')
            or settings['kvm_uri'] != args.uri or not set(args.hosts) <= hosts.keys()
            or len(set(args.hosts)) != len(args.hosts)):
        parser.error('Select unique inventory guests on the configured local KVM host')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,80}', args.label):
        parser.error('Invalid image label')
    if args.shutdown_timeout <= 0:
        parser.error('Shutdown timeout must be positive')
    virsh = ['virsh', '-c', args.uri]
    source_pool = settings['kvm_disk_pool']
    if args.pool == source_pool:
        parser.error('Use a separate destination pool for independent boot images')
    active_pools = run(*virsh, 'pool-list', '--name').splitlines()
    if not {source_pool, args.pool} <= set(active_pools):
        parser.error('Both source and destination pools must be active')
    plan = []
    # Validate the complete set before shutting down any guest.
    for name in args.hosts:
        saved = run(*virsh, 'dumpxml', name, '--inactive')
        domain = ET.fromstring(saved)
        live = ET.fromstring(run(*virsh, 'dumpxml', name))
        for definition in (domain, live):
            disks = definition.findall('./devices/disk')
            if (len(disks) != 1 or disks[0].get('device') != 'disk'
                    or definition.find('./os/kernel') is not None):
                raise ValueError(f'{name}: expected one installed guest disk')
            source = disks[0].find('source')
            if source is None or source.get('pool') != source_pool or source.get('volume') != name + '.qcow2':
                raise ValueError(f'{name}: unexpected source disk')
        state = run(*virsh, 'domstate', name)
        if state not in ('running', 'shut off'):
            raise ValueError(f'{name}: unexpected state {state}')
        target = name + '-' + args.label + '.qcow2'
        existing = [line.split()[0] for line in run(*virsh, 'vol-list', args.pool).splitlines()[2:] if line.split()]
        if target in existing:
            raise ValueError(f'Refusing to replace existing image {target}')
        xml = image_xml(target, run(*virsh, 'vol-dumpxml', '--pool', source_pool, name + '.qcow2'))
        plan.append((name, state, saved, target, xml))
    args.output.mkdir(parents=True, exist_ok=False)
    for name, state, saved, target, xml in plan:
        print(f'{name}: shutting down for a consistent standalone image', flush=True)
        try:
            if state == 'running':
                run(*virsh, 'shutdown', name)
                started = time.monotonic()
                deadline = started + args.shutdown_timeout
                used_ssh = False
                while run(*virsh, 'domstate', name) != 'shut off':
                    if time.monotonic() >= deadline:
                        raise ValueError(f'{name}: graceful shutdown timed out; no image created')
                    if not used_ssh and time.monotonic() - started >= 20:
                        print(f'{name}: ACPI shutdown pending; requesting native shutdown over SSH', flush=True)
                        subprocess.run([
                            'ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
                            '-o', 'StrictHostKeyChecking=yes', '-p', str(hosts[name].get('ansible_port', 22)),
                            'root@' + hosts[name]['ansible_host'], 'sh', '-s',
                        ], input='if command -v poweroff >/dev/null 2>&1; then poweroff; else shutdown -p now; fi\n',
                            text=True, timeout=15, check=True)
                        used_ssh = True
                    time.sleep(2)
            (args.output / (name + '-domain.xml')).write_text(saved)
            volume_xml = args.output / (name + '-volume.xml')
            volume_xml.write_text(xml)
            run(*virsh, 'vol-create-from', args.pool, str(volume_xml), name + '.qcow2', '--inputpool', source_pool)
            result = ET.fromstring(run(*virsh, 'vol-dumpxml', '--pool', args.pool, target))
            if (result.find('./target/format').get('type') != 'qcow2'
                    or result.findtext('./backingStore/path')
                    or result.findtext('capacity') != ET.fromstring(xml).findtext('capacity')):
                raise ValueError(f'{name}: independent image verification failed')
            manifest = dict(host=name, image_pool=args.pool, image_volume=target,
                            image_path=result.findtext('./target/path'), source_pool=source_pool,
                            created_utc=datetime.now(timezone.utc).isoformat(),
                            consistency='graceful shutdown', format='qcow2', backing_file=None)
            (args.output / (name + '.json')).write_text(json.dumps(manifest, indent=2) + '\n')
            print(f'{name}: image ready: {manifest["image_path"]}', flush=True)
        finally:
            if state == 'running' and run(*virsh, 'domstate', name) == 'shut off':
                run(*virsh, 'start', name)
                print(f'{name}: restarted on its original disk', flush=True)
        if run(*virsh, 'dumpxml', name, '--inactive') != saved:
            raise ValueError(f'{name}: persistent domain XML changed unexpectedly')
    print(f'Completed {len(plan)} independent images; active disk definitions unchanged.', flush=True)


if __name__ == '__main__':
    os.environ['LC_ALL'] = 'C'
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
