"""Run developer tasks against temporary home directories and local tool doubles."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


INSTALLER = Path(__file__).resolve().parents[1] / "installer"


def run_local(work, play, inventory="localhost,"):
    (work / "test.yml").write_text(play)
    runner = ["ansible-playbook"] if shutil.which("ansible-playbook") else [
        "uv", "run", "--no-project", "--with", "ansible==15.1.0", "ansible-playbook"]
    return subprocess.run(
        [*runner, "-i", inventory, "test.yml"], cwd=work,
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

    def test_profile_preserves_existing_login_and_loads_tools_once(self):
        source = (INSTALLER / "tasks/login.yml").read_text()
        # Exercise the actual file tasks only. No sudo or account management.
        tasks = source.split("- name: Register the packaged Bash")[0]
        self.assertNotIn("become:", tasks)
        self.assertNotIn("ansible.builtin.user:", tasks)
        for profile in (".profile", ".bash_login", ".bash_profile"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as folder:
                work = Path(folder)
                (work / ".profile").write_text("echo fallback\n")
                (work / profile).write_text(f"echo {profile}\n" + (
                    ". ~/.bashrc\n" if profile != ".bash_login" else ""))
                (work / ".bashrc").write_text("echo original\n")
                tasks_file = work / "profile.yml"
                tasks_file.write_text(tasks.replace("path: ~/", f"path: {work}/")
                                      .replace("dest: ~/", f"dest: {work}/"))
                result = run_local(work, """- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    bash_path: /bin/bash
    build_env: |
      export JAVA_HOME=/jdk
      export PATH="$HOME/.local/bin:$JAVA_HOME/bin:$PATH"
    node_env: |
      export NVM_DIR="$HOME/.nvm"
      echo nvm
  tasks:
    - import_tasks: profile.yml
    - import_tasks: profile.yml
""")
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn("changed=2" if profile == ".bash_profile" else "changed=3",
                              result.stdout)
                probe = subprocess.run(
                    ["bash", "--noprofile", "--norc", "-ic",
                     '. ~/.bash_profile; echo "$JAVA_HOME $NVM_DIR $PATH"'],
                    env={"HOME": folder, "PATH": "/usr/bin:/bin", "TERM": "dumb"},
                    capture_output=True, text=True, timeout=5)
                self.assertEqual(probe.returncode, 0, probe.stderr)
                self.assertEqual(probe.stdout.splitlines(), [
                    profile, "original", "nvm",
                    f"/jdk {work}/.nvm {work}/.local/bin:/jdk/bin:/usr/bin:/bin"])

    def test_login_check_rejects_broken_profiles_and_tools(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            tools = work / ".local/bin"
            tools.mkdir(parents=True)
            for tool in ("cc", "c++", "make", "gmake", "cmake", "ninja", "pkg-config",
                         "rustc", "cargo", "uv", "uvx", "go", "node", "npm"):
                (tools / tool).symlink_to("/bin/true")
            for tool, script in {
                "java": """echo 'openjdk version "21.0.12"' >&2""",
                "javac": 'echo javac 21.0.12',
                "mvn": 'echo "Java version: $JDK.0.12, vendor: N/A"',
                "python": 'case "$2" in *"import sqlite3"*) exit "$SQLITE_RC";; *) exit 1;; esac',
            }.items():
                (tools / tool).write_text("#!/bin/sh\n" + script + "\n")
                (tools / tool).chmod(0o755)
            (tools / "python3").symlink_to("python")

            # Isolate Bash from the controller's system and user profiles.
            shell = work / "bash"
            shell.write_text("""#!/bin/sh
test "$1" = -ilc || exit 1
exec /bin/bash --noprofile --norc -ilc '. ~/.bash_profile
'"$2" "$3" "$4"
""")
            shell.chmod(0o755)
            shutil.copy(INSTALLER / "verify-login.sh", work)
            source = (INSTALLER / "tasks/login.yml").read_text()
            (work / "check.yml").write_text(source[source.index("- name: Reconnect"):])
            (work / "hosts").write_text("[netbsd]\nlocalhost\n")
            play = """- hosts: localhost
  connection: local
  gather_facts: false
  vars:
    admin_user: "{{ lookup('pipe', 'id -un') }}"
    bash_path: "{{ playbook_dir }}/bash"
  environment:
    HOME: "{{ playbook_dir }}"
    SHELL: "{{ bash_path }}"
  tasks:
    - import_tasks: check.yml
"""
            profile = """export PATH="$HOME/.local/bin:$PATH" JAVA_HOME="$HOME/.local"
nvm() { echo 1; }
export JDK=21 SQLITE_RC=0
"""
            for variant, expected in [
                (profile, 0), ("exit 0", 2), (profile + "unset -f nvm", 2),
                (profile + "export JDK=17", 2), (profile + "export SQLITE_RC=1", 2),
            ]:
                with self.subTest(profile=variant):
                    (work / ".bash_profile").write_text(variant)
                    result = run_local(work, play, "hosts")
                    self.assertEqual(result.returncode, expected, result.stdout)
