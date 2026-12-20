"""Exercise the real launcher and dispatch playbooks with local-only stand-ins."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ParallelProvisioningTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        installer = self.root / "installer"
        development = installer / "tasks/development"
        development.mkdir(parents=True)
        for path in ("argo", "installer/setup.yml", "installer/configure.yml",
                     "installer/tasks/configure.yml"):
            shutil.copy(ROOT / path, self.root / path)

        # No real inventory, guest tasks, keys or VM launcher in the fixture.
        groups = tomllib.loads((ROOT / "installer/inventory.toml").read_text())
        inventory = ['[all.vars]', 'ansible_connection = "local"', 'admin_user = "fixture"']
        self.groups = {group for group in groups if "hosts" in groups[group]}
        for group in sorted(self.groups):
            inventory.extend([f"[{group}.hosts]", f"mock-{group} = {{}}"])
            (development / f"{group}.yml").write_text(f"""
- name: Mock {group} packages
  ansible.builtin.shell: |
    cd "{{{{ playbook_dir }}}}/.." || exit 1
    test "{{{{ inventory_hostname }}}}" = mock-{group} || exit 1
    test "{{{{ ansible_user }}}}" = fixture || exit 1
    touch {group}.started
    for i in $(seq 1 80); do
      set -- *.started
      if [ "$#" -eq "{{{{ expected | default(ansible_play_hosts_all | length) }}}}" ]; then
        touch {group}.done && exit 0
      fi
      sleep 0.25
    done
    exit 1
  tags: packages
""")
        (installer / "inventory.toml").write_text("\n".join(inventory))
        (installer / "tasks/install.yml").write_text("""
- name: Hold one OS installation until a different guest starts packages
  ansible.builtin.wait_for:
    path: "{{ playbook_dir }}/../archlinux.started"
    timeout: 15
  when: inventory_hostname == 'mock-gentoo'
""")
        (installer / "tasks/access.yml").write_text("""
- ansible.builtin.assert:
    that: ansible_user == 'root'

- name: Simulate an isolated access failure
  ansible.builtin.fail:
    msg: simulated access failure
  when: inventory_hostname == (failed_guest | default(''))
""")

    def launch(self, *args):
        env = dict(os.environ, ANSIBLE_NOCOWS="1", UV_OFFLINE="1")
        env.pop("ANSIBLE_FORKS", None)
        return subprocess.run(["./argo", *args], cwd=self.root, env=env, timeout=60,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def test_all_package_jobs_overlap_across_os_groups(self):
        result = self.launch("setup")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual({p.stem for p in self.root.glob("*.done")}, self.groups)

    def test_configure_limits_and_failure_isolation(self):
        # A failed host must never reach packages. Let the surviving host finish alone.
        result = self.launch("configure", "--limit", "mock-gentoo,mock-debian",
                             "-e", "failed_guest=mock-debian expected=1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("simulated access failure", result.stdout)
        self.assertEqual([p.stem for p in self.root.glob("*.started")], ["gentoo"])
        self.assertTrue((self.root / "gentoo.done").exists(), result.stdout)

    def test_upgrade_uses_existing_access(self):
        tasks = self.root / "installer/tasks"
        with (tasks / "development/debian.yml").open("a") as development:
            development.write("""
- ansible.builtin.assert:
    that: upgrade_packages | bool
""")
        result = self.launch("upgrade", "--limit", "mock-debian", "-e", "failed_guest=mock-debian")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual([p.stem for p in self.root.glob("*.done")], ["debian"])

    def test_upgrade_excludes_provisioning_writes(self):
        # List static imports only. Never execute the real guest tasks.
        installer = self.root / "installer"
        shutil.copytree(ROOT / "installer/tasks", installer / "tasks", dirs_exist_ok=True)
        (installer / "configure.yml").write_text("""- hosts: debian
  gather_facts: false
  tasks:
    - import_tasks: tasks/development/debian.yml
""")
        result = self.launch("upgrade", "--list-tasks")
        self.assertEqual(result.returncode, 0, result.stdout)
        for name in ("Upgrade installed packages", "Install or update uv", "Verify developer tools"):
            self.assertIn(name, result.stdout)
        for name in ("Load user tools", "Preserve Bash", "Load Bash settings", "Register the packaged",
                     "Set the administrator", "Create the provisioning state directory",
                     "Mark this guest", "Distinguish interrupted", "Write portable package cache"):
            self.assertNotIn(name, result.stdout)

    def test_standalone_commands_do_not_wait_for_slow_guests(self):
        for action, play in (("install", "install"), ("access", "access"), ("shutdown", "power")):
            with self.subTest(action=action):
                # Retain the play settings, replacing all operational tasks.
                path = Path("installer") / (play + ".yml")
                header, tasks = (ROOT / path).read_text().split("  tasks:\n", 1)
                self.assertTrue(tasks)
                (self.root / path).write_text(header + """  tasks:
    - ansible.builtin.assert:
        that: ansible_forks >= ansible_play_hosts_all | length
    - ansible.builtin.wait_for:
        path: "{{ playbook_dir }}/{{ ansible_play_name }}.ready"
        timeout: 10
      when: inventory_hostname == 'mock-gentoo'
    - ansible.builtin.file:
        path: "{{ playbook_dir }}/{{ ansible_play_name }}.ready"
        state: touch
      when: inventory_hostname == 'mock-archlinux'
""")
                result = self.launch(action, "-e", "ansible_become=false")
                self.assertEqual(result.returncode, 0, result.stdout)
