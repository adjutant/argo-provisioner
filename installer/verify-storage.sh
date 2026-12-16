#!/bin/sh
# Read-only checks on first boot. Allow for swap headers and filesystem overhead.
set -eu
export LC_ALL=C
# NetBSD's non-interactive SSH sessions omit the system administration tools.
export PATH="/sbin:/usr/sbin:$PATH"

case $(uname -s) in
    Linux)
        swap=$(awk '$2 == "partition" && $1 !~ /zram/ {print $1, $3}' /proc/swaps)
        ;;
    FreeBSD|DragonFly) swap=$(swapinfo -k) ;;
    NetBSD|OpenBSD) swap=$(swapctl -lk) ;;
    *) echo "Unsupported guest OS" >&2; exit 1 ;;
esac

echo "$swap" | awk '
    $1 ~ /^\/dev\// { devices++; size = $2 }
    END { exit !(devices == 1 && size >= 8190 * 1024 && size <= 8192 * 1024) }
' || { echo "Expected one active 8 GiB swap partition, found: $swap" >&2; exit 1; }

df -k /tmp | awk '
    $NF == "/tmp" && $1 ~ /^(tmpfs|mfs:)/ && $2 >= 1792 * 1024 && $2 <= 2048 * 1024 { ok = 1 }
    END { exit !ok }
' || { echo "Expected a 2 GiB tmpfs or MFS at /tmp" >&2; df -k /tmp; exit 1; }
