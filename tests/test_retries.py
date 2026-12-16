"""Exercise real install task retries with a disposable local npm stand-in."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class InstallerRetries(unittest.TestCase):
    def test_media_attempts_and_exit_status(self):
        script = (ROOT / "installer/retry.sh").read_text()
        for cmd, expected, attempts in [("true", 0, 0), ("exit 23", 23, 3), ("sleep 5", 124, 3)]:
            result = subprocess.run(
                ["sh", "-ec", script + '\nsleep() { :; }\nretry_install 1 sh -c "$1"', "sh", cmd],
                capture_output=True, text=True, timeout=8)
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertEqual(result.stderr.count("Install attempt"), attempts)

    def test_install_tasks_have_limits(self):
        for path in (ROOT / "installer/tasks/development").glob("*.yml"):
            for task in path.read_text().split("\n    - name: ")[1:]:
                name = task.splitlines()[0]
                if name.startswith(("Install ", "Initialize ", "Bootstrap ", "Repair ",
                                    "Restore missing", "Resolve the latest")):
                    with self.subTest(os=path.stem, task=name):
                        self.assertIn("retries: 2", task)
                        self.assertTrue(any(word in task for word in
                                            ("async:", "timeout:", "timeout -k", "[timeout,")))

    def test_partial_npm_install(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            npm = work / "npm"
            npm.write_text("""#!/bin/sh
set -e
mkdir -p node_modules/.bin
echo attempt >> attempts
if test "$(wc -l < attempts)" -lt "$SUCCEED_ON"; then
    sleep 10
    exit 1
fi
ln -s /bin/true node_modules/.bin/tsc
""")
            npm.chmod(0o755)
            source = (ROOT / "installer/tasks/development/archlinux.yml").read_text()
            tasks = source[source.index("    - name: Check for existing dependencies"):]
            play = work / "test.yml"
            play.write_text("""- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    typescript_project: "{{ playbook_dir }}"
    build_env: 'export PATH="{{ playbook_dir }}:$PATH"'
    node_env: ""
    tool_install_timeout: 1
  tasks:
""" + tasks.replace("retries: 2", "retries: 2\n      delay: 0"))
            runner = ["ansible-playbook"] if shutil.which("ansible-playbook") else [
                "uv", "run", "--no-project", "--with", "ansible==15.1.0", "ansible-playbook"]
            for success in (3, 4):
                result = subprocess.run(
                    [*runner, "-i", "localhost,", str(play)], cwd=work,
                    env=dict(os.environ, SUCCEED_ON=str(success), UV_OFFLINE="1", ANSIBLE_NOCOWS="1"),
                    capture_output=True, text=True, timeout=35)
                self.assertEqual(result.returncode, 0 if success == 3 else 2, result.stdout + result.stderr)
                self.assertEqual((work / "attempts").read_text().splitlines(), ["attempt"] * 3)
                (work / "attempts").unlink()
                shutil.rmtree(work / "node_modules")
