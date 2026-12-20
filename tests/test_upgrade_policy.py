"""Exercise package upgrade policy locally with package-manager doubles."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_development import INSTALLER, run_local


class UpgradePolicyTest(unittest.TestCase):
    def test_first_repeat_manual_skip_legacy_and_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            for name in ('package-policy', 'package-policy-complete'):
                text = (INSTALLER / 'tasks' / (name + '.yml')).read_text()
                # The fixture owns all state and requires no privilege.
                (work / (name + '.yml')).write_text(text.replace('become: true', 'become: false'))
            (work / 'upgrade-packages.yml').write_text('''- command: sh -c 'echo upgrade >> upgrades; test ! -f fail'
  changed_when: true
''')
            (work / 'policy.yml').write_text('''- hosts: localhost
  connection: local
  gather_facts: false
  environment:
    HOME: "{{ playbook_dir }}"
  vars:
    argo_provisioned_marker: "{{ playbook_dir }}/state/provisioned"
    upgrade_packages: false
    skip_upgrade: false
  tasks:
    - import_tasks: package-policy.yml
    - import_tasks: package-policy-complete.yml
''')
            # Set HOME for shell expansion even on controllers with a shell override.
            source = (work / 'package-policy.yml').read_text().replace('~/.bash_profile', '"{{ playbook_dir }}/.bash_profile"')
            (work / 'package-policy.yml').write_text(source)
            play = (work / 'policy.yml').read_text()
            for upgrade, skip, expected in [(False, False, 1), (False, False, 1),
                                            (True, False, 2), (True, True, 2)]:
                actual = play.replace('upgrade_packages: false', f'upgrade_packages: {str(upgrade).lower()}')
                actual = actual.replace('skip_upgrade: false', f'skip_upgrade: {str(skip).lower()}')
                result = run_local(work, actual)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(len((work / 'upgrades').read_text().splitlines()), expected)
            (work / 'state/provisioned').unlink()
            result = run_local(work, play.replace('skip_upgrade: false', 'skip_upgrade: true'))
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(len((work / 'upgrades').read_text().splitlines()), 2)
            (work / 'state/provisioned').unlink()
            (work / 'state/provisioned.started').unlink()
            (work / '.bash_profile').write_text('# BEGIN Argo login\n')
            result = run_local(work, play)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(len((work / 'upgrades').read_text().splitlines()), 2)
            (work / 'state/provisioned').unlink()
            (work / '.bash_profile').unlink()
            (work / 'fail').touch()
            result = run_local(work, play)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertFalse((work / 'state/provisioned').exists())
            # A profile written before a failed final check is not a legacy guest.
            (work / '.bash_profile').write_text('# BEGIN Argo login\n')
            (work / 'fail').unlink()
            count = len((work / 'upgrades').read_text().splitlines())
            result = run_local(work, play)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(len((work / 'upgrades').read_text().splitlines()), count + 1)

    def run_package_commands(self, work, groups, fail=False):
        source = (INSTALLER / 'tasks/upgrade-packages.yml').read_text()
        # Replace absolute BSD binaries with the same executable names in PATH.
        for prefix in ('/usr/local/sbin/', '/usr/pkg/bin/'):
            source = source.replace(prefix, '')
        source = source.replace('become: true', 'become: false').replace('poll: 5', 'poll: 1\n  delay: 0')
        (work / 'upgrade.yml').write_text(source)
        for name in ('pacman', 'emerge', 'apt-get', 'dnf', 'zypper', 'pkg', 'pkgin', 'pkg_add'):
            path = work / name
            path.write_text('#!/bin/sh\nprintf "%s" "${0##*/}" >> "$ARGO_LOG"\nprintf " <%s>" "$@" >> "$ARGO_LOG"\nprintf "\\n" >> "$ARGO_LOG"\n')
            if fail:
                with path.open('a') as script:
                    script.write('exit 100\n')
            path.chmod(0o755)
        (work / 'hosts').write_text('\n'.join(f'[{g}]\nmock-{g} ansible_connection=local' for g in groups))
        return run_local(work, '''- hosts: all
  gather_facts: false
  environment:
    PATH: "{{ playbook_dir }}:/usr/bin:/bin"
    ARGO_LOG: "{{ playbook_dir }}/{{ group_names[0] }}.log"
  vars:
    package_install_timeout: 20
  tasks:
    - import_tasks: upgrade.yml
''', 'hosts')

    def test_native_upgrade_commands_for_all_platforms(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            groups = ['archlinux', 'gentoo', 'ubuntu', 'debian', 'fedora', 'opensuse',
                      'freebsd', 'dragonflybsd', 'netbsd', 'openbsd']
            result = self.run_package_commands(work, groups)
            self.assertEqual(result.returncode, 0, result.stdout)
            for group in groups:
                self.assertTrue((work / (group + '.log')).exists(), group)
            self.assertIn('<--sysupgrade>', (work / 'archlinux.log').read_text())
            self.assertIn('<@world>', (work / 'gentoo.log').read_text())
            self.assertIn('<full-upgrade>', (work / 'netbsd.log').read_text())
            self.assertIn('pkg_add <-u> <-I>', (work / 'openbsd.log').read_text())
            for group in ('ubuntu', 'debian'):
                refresh, upgrade = (work / (group + '.log')).read_text().splitlines()
                self.assertEqual(refresh, 'apt-get <--error-on=any> <update>')
                self.assertIn('<--with-new-pkgs>', upgrade)
                self.assertIn('<--no-remove>', upgrade)
                self.assertTrue(upgrade.endswith('<upgrade>'), upgrade)
            for group in ('freebsd', 'dragonflybsd'):
                self.assertEqual((work / (group + '.log')).read_text().splitlines(),
                                 ['pkg <update> <-f>', 'pkg <upgrade> <-y>'])

    def test_failed_refresh_never_starts_upgrade(self):
        refreshes = {
            'gentoo': 'emerge <--sync>',
            'debian': 'apt-get <--error-on=any> <update>',
            'ubuntu': 'apt-get <--error-on=any> <update>',
            'opensuse': 'zypper <--non-interactive> <refresh>',
            'freebsd': 'pkg <update> <-f>',
            'dragonflybsd': 'pkg <update> <-f>',
            'netbsd': 'pkgin <-y> <update>',
        }
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            result = self.run_package_commands(work, refreshes, fail=True)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            for group, refresh in refreshes.items():
                self.assertEqual((work / (group + '.log')).read_text().splitlines(),
                                 [refresh] * 3, group)

    def test_upgrade_launcher_selects_configure_and_explicit_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            shutil.copy(INSTALLER.parent / 'argo', work)
            runner = work / 'ansible-playbook'
            runner.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            runner.chmod(0o755)
            result = subprocess.run(['./argo', 'upgrade', '--limit', 'test-guest'], cwd=work,
                                    env=dict(os.environ, PATH=f'{work}:' + os.environ['PATH'], ANSIBLE_FORKS='1'),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('installer/configure.yml\n-e\nupgrade_packages=true\n--limit\ntest-guest', result.stdout)

    def test_repeat_run_preserves_installed_python_rust_and_node(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            for tool, body in {
                'uv': 'case "$*" in "python install --default 3") exit 0;; *) exit 42;; esac',
                'rustup': 'case "$*" in "toolchain list") echo "stable-x86_64-test (active, default)";; *) exit 42;; esac',
                'nvm': 'case "$*" in "version default"|"version v26.0.0") echo v26.0.0;; *) exit 42;; esac',
            }.items():
                path = work / tool
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            source = (INSTALLER / 'tasks/development/archlinux.yml').read_text()
            tasks = source[source.index('    - name: Install the latest stable Python'):
                           source.index('    - name: Enable automatic Go')]
            result = run_local(work, """- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    argo_upgrade: false
    build_env: 'export PATH="{{ playbook_dir }}:$PATH"'
    node_env: ''
    tool_install_timeout: 5
  tasks:
""" + tasks)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn('changed=0', result.stdout)
