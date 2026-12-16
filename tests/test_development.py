"""Run developer tasks against temporary home directories and local tool doubles."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


INSTALLER = Path(__file__).resolve().parents[1] / "installer"


def run_local(work, play):
    (work / "test.yml").write_text(play)
    runner = ["ansible-playbook"] if shutil.which("ansible-playbook") else [
        "uv", "run", "--no-project", "--with", "ansible==15.1.0", "ansible-playbook"]
    return subprocess.run(
        [*runner, "-i", "localhost,", "test.yml"], cwd=work,
        env=dict(os.environ, UV_OFFLINE="1", ANSIBLE_NOCOWS="1"),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=40)


class DevelopmentTest(unittest.TestCase):
    def test_upstream_uv_install_update_and_repeat(self):
        for group in ("ubuntu", "debian"):
            with self.subTest(group=group), tempfile.TemporaryDirectory() as folder:
                work = Path(folder)
                # A system uv must never be used for self-update or Python selection.
                (work / "uv").write_text("#!/bin/sh\nexit 42\n")
                (work / "uv").chmod(0o755)
                (work / "curl").write_text("""#!/bin/sh
echo install >> "$HOME/log"
echo 'mkdir -p "$UV_INSTALL_DIR" && cp "$HOME/standalone" "$UV_INSTALL_DIR/uv"'
""")
                (work / "curl").chmod(0o755)
                (work / "standalone").write_text("""#!/bin/sh
set -e
case "$*" in
  --version) if test -f "$HOME/new"; then echo v2; else echo v1; fi ;;
  "self update") test "$UV_NO_MODIFY_PATH" = 1; echo update >> "$HOME/log"; touch "$HOME/new" ;;
  "python install --default --upgrade 3") echo python >> "$HOME/log" ;;
  *) exit 1 ;;
esac
""")
                (work / "standalone").chmod(0o755)
                source = (INSTALLER / "tasks/development" / f"{group}.yml").read_text()
                tasks = source[source.index("    - name: Install or update uv"):
                               source.index("    - name: Install or update stable Rust")]
                result = run_local(work, """- hosts: localhost
  connection: local
  gather_facts: false
  environment:
    HOME: "{{ playbook_dir }}"
    PATH: "{{ playbook_dir }}:/usr/bin:/bin"
  vars:
    build_env: ""
    download_timeout: 2
    tool_install_timeout: 5
  tasks:
""" + tasks * 3)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn("changed=2", result.stdout)
                self.assertEqual((work / "log").read_text().splitlines(),
                                 ["install", "python", "update", "python", "update", "python"])
