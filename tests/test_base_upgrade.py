"""Verify native BSD binary patch commands using local executable doubles."""
from pathlib import Path
import tempfile
import unittest

from test_development import INSTALLER, run_local


class BaseUpgradeTest(unittest.TestCase):
    def test_binary_bsd_tools_handle_self_updates_and_pkgbase(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            for name in ('freebsd', 'openbsd'):
                source = (INSTALLER / f'tasks/base-upgrade/{name}.yml').read_text()
                for prefix in ('/usr/local/sbin/', '/usr/sbin/'):
                    source = source.replace(prefix, str(work) + '/')
                (work / f'{name}.yml').write_text(source.replace('poll: 10', 'poll: 1'))
            (work / 'pkg').write_text('#!/bin/sh\nif test "$BASE_MODE" = pkgbase; then echo FreeBSD-runtime; else exit 1; fi\n')
            (work / 'freebsd-update').write_text('#!/bin/sh\ntest "$PAGER" = cat || exit 1\nprintf "%s\\n" "$*" >> "$TEST_DIR/freebsd.log"\n')
            (work / 'syspatch').write_text("""#!/bin/sh
if test "$1" = -c; then
  if test ! -f "$TEST_DIR/patched"; then echo pending; fi
elif test ! -f "$TEST_DIR/self"; then
  touch "$TEST_DIR/self"
  echo self >> "$TEST_DIR/openbsd.log"
  exit 2
else
  touch "$TEST_DIR/patched"
  echo patched >> "$TEST_DIR/openbsd.log"
fi
""")
            for name in ('pkg', 'freebsd-update', 'syspatch'):
                (work / name).chmod(0o755)
            play = """- hosts: localhost
  connection: local
  gather_facts: false
  environment:
    TEST_DIR: "{{ playbook_dir }}"
    BASE_MODE: classic
  vars:
    base_upgrade_timeout: 10
  tasks:
    - import_tasks: freebsd.yml
    - import_tasks: openbsd.yml
"""
            result = run_local(work, play)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual((work / 'freebsd.log').read_text().splitlines(),
                             ['--not-running-from-cron fetch install'])
            self.assertEqual((work / 'openbsd.log').read_text().splitlines(), ['self', 'patched'])
            result = run_local(work, play.replace('BASE_MODE: classic', 'BASE_MODE: pkgbase'))
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(len((work / 'freebsd.log').read_text().splitlines()), 1)

    def test_base_dispatch_skips_normal_runs_and_other_bsd_platforms(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / 'base-upgrade').mkdir()
            wrapper = (INSTALLER / 'tasks/upgrade-system.yml').read_text()
            (work / 'upgrade.yml').write_text(wrapper.replace('become: true', 'become: false'))
            for name in ('freebsd', 'openbsd'):
                (work / f'base-upgrade/{name}.yml').write_text('''- ansible.builtin.shell: >-
    echo {{ group_names[0] }} >> "{{ playbook_dir }}/events"
''')
            (work / 'hosts').write_text('\n'.join(
                f'[{group}]\nmock-{group} ansible_connection=local'
                for group in ('freebsd', 'openbsd', 'netbsd', 'dragonflybsd')))
            play = '''- hosts: all
  gather_facts: false
  vars:
    argo_upgrade: false
  tasks:
    - import_tasks: upgrade.yml
'''
            result = run_local(work, play, 'hosts')
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertFalse((work / 'events').exists())
            result = run_local(work, play.replace('argo_upgrade: false', 'argo_upgrade: true'), 'hosts')
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(sorted((work / 'events').read_text().splitlines()), ['freebsd', 'openbsd'])
