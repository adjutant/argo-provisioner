"""Verify optional ZFS repository changes on disposable files, without packages."""
from pathlib import Path
import tempfile
import unittest

from test_development import INSTALLER, run_local


class OptionalPackagesTest(unittest.TestCase):
    def test_debian_contrib_preserves_cache_sources_and_repeats_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            sources = {
                'sources.list': ('# deb https://disabled.invalid/debian trixie main\n'
                                 'deb http://127.0.0.1:18080/r/cache/debian trixie main non-free-firmware # keep\n'
                                 'deb-src [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://deb.debian.org/debian trixie main contrib\n'),
                'debian.sources': ('Types: deb\nURIs: http://127.0.0.1:18080/r/cache/debian\n'
                                   'Suites: trixie\nComponents: main non-free-firmware\n'
                                   'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg\n'),
            }
            for name, text in sources.items():
                (work / name).write_text(text)
            task = (INSTALLER / 'tasks/zfs-repositories.yml').read_text()
            task = task.split('\n- name: Build Gentoo')[0].replace('become: true', 'become: false')
            task = task.replace('      ansible.builtin.apt:\n        update_cache: true',
                                "      ansible.builtin.command: sh -c 'echo refreshed >> refreshes'")
            (work / 'repositories.yml').write_text(task.replace('poll: 5', 'poll: 1'))
            (work / 'hosts').write_text('[debian]\nlocalhost ansible_connection=local\n')
            play = '''- hosts: all
  gather_facts: false
  vars:
    install_zfs: true
    package_install_timeout: 10
    debian_zfs_sources:
      - "{{ playbook_dir }}/sources.list"
      - "{{ playbook_dir }}/debian.sources"
      - "{{ playbook_dir }}/missing.sources"
  tasks:
    - import_tasks: repositories.yml
'''
            result = run_local(work, play.replace('install_zfs: true', 'install_zfs: false'), 'hosts')
            self.assertEqual(result.returncode, 0, result.stdout)
            for name, text in sources.items():
                self.assertEqual((work / name).read_text(), text)
            for repeat in range(2):
                result = run_local(work, play, 'hosts')
                self.assertEqual(result.returncode, 0, result.stdout)
                if repeat:
                    self.assertIn('changed=0', result.stdout)
            self.assertEqual((work / 'sources.list').read_text(), sources['sources.list'].replace(
                'main non-free-firmware # keep', 'main non-free-firmware contrib # keep'))
            self.assertEqual((work / 'debian.sources').read_text(), sources['debian.sources'].replace(
                'Components: main non-free-firmware', 'Components: main non-free-firmware contrib'))
            self.assertEqual((work / 'refreshes').read_text().splitlines(), ['refreshed'])

    def test_zfs_verification_only_finds_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            task = (INSTALLER / 'tasks/zfs-verify.yml').read_text()
            # Isolate command lookup from the controller's filesystem tools.
            start = task.index('    PATH: ')
            end = task.index('\n', start)
            task = task[:start] + '    PATH: "{{ playbook_dir }}:/usr/bin:/bin"' + task[end:]
            (work / 'verify.yml').write_text(task)
            for name in ('zfs', 'zpool'):
                path = work / name
                path.write_text('#!/bin/sh\nexit 42\n')
                path.chmod(0o755)
            play = '''- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    install_zfs: true
    zfs_available: true
  tasks:
    - import_tasks: verify.yml
'''
            result = run_local(work, play)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn('changed=0', result.stdout)
            (work / 'verify.yml').write_text(task.replace('command -v zfs', 'command -v argo-missing-zfs-fixture'))
            result = run_local(work, play)
            self.assertNotEqual(result.returncode, 0, result.stdout)
