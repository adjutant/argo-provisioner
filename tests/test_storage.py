"""Exercise the first-boot checks without querying a real guest."""
import subprocess
import unittest
from pathlib import Path


CHECK = (Path(__file__).resolve().parents[1] / "installer/verify-storage.sh").read_text()


class StorageTest(unittest.TestCase):
    def check_guest(self, os_name, swap, tmp):
        mocks = """
uname() { echo "$os_name"; }
swapinfo() { echo "$swap"; }
swapctl() {
    case ":$PATH:" in
        *:/sbin:*) echo "$swap" ;;
        *) exit 127 ;;
    esac
}
df() { echo "$tmp"; }
"""
        return subprocess.run(
            ["sh", "-c", mocks + CHECK.replace("/proc/swaps", "")],
            input=swap, text=True, capture_output=True,
            env={"os_name": os_name, "swap": swap, "tmp": tmp, "PATH": "/usr/bin:/bin"},
        )

    def test_active_devices(self):
        for os_name, swap, tmp in [
            ("Linux", "/dev/zram0 partition 8388604\n/dev/vda2 partition 8388604", "tmpfs 2097152"),
            ("FreeBSD", "/dev/vtbd0p1 8388608", "tmpfs 2097152"),
            ("DragonFly", "/dev/vbd0s1b 8388608", "tmpfs 2097152"),
            ("NetBSD", "/dev/dk0 8388608", "tmpfs 2097152"),
            ("OpenBSD", "/dev/sd0b 8388608", "mfs:123 2030000"),
        ]:
            with self.subTest(os=os_name):
                result = self.check_guest(os_name, swap, tmp + " 0 0 0% /tmp")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_or_incorrect_storage(self):
        for swap in ("", "/swapfile file 8388604", "/dev/zram0 partition 8388604",
                     "/dev/vda2 partition 1048576"):
            result = self.check_guest("Linux", swap, "tmpfs 2097152 0 0 0% /tmp")
            self.assertIn("8 GiB swap", result.stderr)
        for tmp in ("/dev/vda3 64000000 0 0 0% /", "tmpfs 4194304 0 0 0% /tmp"):
            result = self.check_guest("Linux", "/dev/vda2 partition 8388604", tmp)
            self.assertIn("2 GiB tmpfs", result.stderr)
