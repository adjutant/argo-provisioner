# Argo Provisioner

Argo Provisioner is a project for provisioning and managing virtual machines
in a KVM cluster. All virtual machines currently run on a single physical host.

The goal is to reuse the same automation across different KVM hosts and cluster
layouts. Host-specific settings such as network bridges, storage pools, and
libvirt connection URIs belong in configuration so that moving to another host
doesn't require editing scripts.

## Set up the cluster

The build and test targets are Debian 13, Ubuntu Server 26.04 LTS, openSUSE
Leap 16.1, Fedora 45, FreeBSD 15.2, DragonFly BSD 6.4.2, NetBSD 11.1 and
OpenBSD 8.0, plus current rolling Arch Linux and Gentoo. macOS runs on a
physical Mac and is outside this automation.

Use the latest point-release installer for each target and keep exactly one
ISO in each OS media directory. Changing installation media affects fresh
installs only; `setup` reuses matching existing guests without reinstalling
their OS.

Run from the repository root with the SSH identity for the guests.
`./argo` uses `ansible-playbook` from your PATH or runs Ansible through
`uv`. The launcher uses Python 3.11+ to count inventory guests.
A system installation needs `ansible.posix` and `community.general`.
The controller needs network access to the guests and the guests need internet
access. Install `mkpasswd` (from `whois`) on the controller. Copy the public key
and save the administrator's console password once. Git ignores both files.

```sh
install -Dm644 ~/.ssh/id_ed25519.pub installer/inventory/id_ed25519.pub
read -rsp 'Console password: ' password && echo
(umask 077 && printf '%s\n' "$password" > installer/inventory/admin_password)
unset password
./argo setup
```

New administrator accounts use this password for console login. SSH requires
a public key. Existing passwords are preserved unless you pass
`-e reset_admin_password=true` to `./argo configure` or `./argo setup`.

`./argo setup` runs **all selected guests in parallel**. Each guest proceeds
from OS installation to SSH readiness, access, packages and developer tools
as soon as its own previous step succeeds. A slow build or a failed task on
one guest leaves the others free to continue. Failures still make the run
exit with a nonzero status.

After first boot, Ansible allows 20 minutes per readiness check, or 100 minutes
on OpenBSD. Override the limit in seconds with `-e guest_ready_timeout=3600`.
On OpenBSD, Ansible waits for SSH, installs missing Python over a noninteractive
root connection, then checks that Python runs. The install gets three attempts
of `tool_install_timeout` seconds each. Rerun `./argo setup --limit openbsd`
to resume a matching installed guest.

Argo retries failed download and package installation tasks twice. The third
failure stops provisioning for that guest. Ansible defaults in
`installer/group_vars/all.yml` limit each package batch to 3,600 seconds
(43,200 on Gentoo), developer tool installs to 1,800 seconds and individual
OpenBSD package downloads to 600 seconds. These are per-attempt limits.
For example, use `./argo configure --limit openbsd -e download_timeout=900`
to allow 15 minutes per OpenBSD download.

Installation media have separate limits for bootstrap downloads and package
commands. Vendor installers and package managers can also retry internally.
Argo never retries disk partitioning or VM creation automatically.

All `./argo` commands default to one Ansible worker per inventory guest.
Direct `ansible-playbook` invocations use Ansible's own worker settings.
Override with `--forks` or `ANSIBLE_FORKS`. Use `--limit debian-core-01` to target
one guest or a comma-separated list for a subset. First contact uses SSH
`accept-new` on the trusted guest network. Changed host keys are rejected.

- `./argo install` runs the OS installation stage only. It starts
  matching stopped guests and skips running ones. It refuses mismatched
  guests and existing disks without a domain.
- `./argo configure` reapplies access and developer tools in parallel over SSH
  without creating or starting VMs.
- `./argo access` connects as root by default. It creates the inventory
  administrator and group, grants passwordless sudo and authorizes the key
  for both root and the administrator.

To repair sudo on existing guests with working administrator SSH keys, run
`./argo configure --tags sudo --limit openbsd,netbsd,opensuse,dragonflybsd`.
This verifies passwordless elevation as the administrator. On DragonFly BSD,
if Python reports a missing OpenSSL library, the repair first upgrades
`security/openssl` and affected dependencies and checks Python TLS again.
Omit `--tags sudo` to continue through package and developer tool installation.

## Package and base-system upgrades

```sh
./argo setup                         # new guest: upgrade, then provision
./argo configure                     # existing guest: install missing prerequisites only
./argo upgrade                       # explicit package/tool upgrades and FreeBSD/OpenBSD base patches
./argo upgrade --limit ubuntu        # upgrade only selected guests
./argo setup -e skip_upgrade=true    # skip the first-run upgrade
```

The first full provisioning upgrades installed repository packages on all ten
guests and applies native binary base patches on FreeBSD and OpenBSD. Successful
provisioning writes `/var/lib/argo/provisioned` only after the final checks pass.
Later runs preserve installed package and developer-tool versions; missing tools
are still installed. Guests provisioned by older Argo versions are recognized
by their managed login profile and are treated as existing guests.

`./argo upgrade` requires an existing administrator login and passwordless sudo.
It leaves SSH access, accounts, sudo rules, login profiles, package cache
settings and provisioning markers alone. To upgrade during normal provisioning,
pass `-e upgrade_packages=true` to `setup`, `configure` or a per-OS playbook.
`skip_upgrade=true` takes precedence.
A failed first provisioning is retried on the next full run. A packages-only
run does not mark a fresh guest fully provisioned.

| Platform | Base-system update during an upgrade |
| --- | --- |
| Linux guests | Included in the native package-manager upgrade |
| FreeBSD | `freebsd-update fetch install`; pkgbase installations use native `pkg` |
| OpenBSD | `syspatch`, repeated if the tool updates itself |
| NetBSD, DragonFly BSD | Skipped; installed packages and developer tools still upgrade |

Where the package manager uses a separate repository refresh, Argo stops
that guest after three failed refresh attempts. On Debian and Ubuntu, Argo
runs the equivalent of `apt update && apt upgrade -y` with strict index error
handling. The upgrade allows new dependencies and blocks package removals.

“Latest” follows configured repositories and the installed release, including
quarterly BSD package branches. Argo does not change OS releases, build an OS
from source, or reboot guests automatically. Kernel patches may require a
user-run reboot. FreeBSD/OpenBSD retain native verification of binary patches;
each patch operation is limited by `base_upgrade_timeout` (3,600 seconds).
Native unattended-update services retain their own policies. Installing missing
prerequisites or repairing broken libraries can update required dependencies.

Native update references:
https://docs.freebsd.org/en/books/handbook/cutting-edge/
https://man.openbsd.org/syspatch.8

## Optional ZFS tools

ZFS is currently the only optional OS package feature, enabled by default with
`install_zfs: true`. It adds `zfsutils-linux` on Ubuntu; Debian also adds
`zfs-dkms` and the kernel header metapackage and enables the official `contrib`
component in its existing source files. Gentoo adds `sys-fs/zfs`, using Portage's
normal kernel compatibility checks and `dist-kernel` integration. FreeBSD and
NetBSD already include ZFS in their base systems. Argo checks that `zfs` and
`zpool` are installed; it does not create pools, change partitions, or prove the
running kernel module is usable.
A kernel update may need a reboot before ZFS can be used.

Arch, Fedora and openSUSE are skipped because they require additional ZFS
repositories; OpenBSD and DragonFly BSD have no native ZFS support. No external
repositories are added. See the vendor installation notes:
https://openzfs.github.io/openzfs-docs/Getting%20Started/index.html
https://packages.gentoo.org/packages/sys-fs/zfs
https://wiki.netbsd.org/zfs/

```sh
./argo configure --tags packages        # add missing prerequisites, including ZFS where supported
./argo configure -e install_zfs=false   # omit optional ZFS installation (keeps existing packages)
```

Per-platform optional package names are in `os_zfs_packages` in
`installer/group_vars/`. Override `debian_zfs_sources` if Debian's standard
installer source files have been relocated. Repository URLs and cache fallback
are preserved when enabling `contrib`.

## Rebuild from empty disks

Run the purge script on the inventory's local KVM host with its explicit libvirt
URI. It validates all inventory domains and disk ownership before deleting any.
The first command only previews; the second stops and undefines those guests,
deletes their dedicated volumes and installer staging, and removes their old
SSH host keys. Shared networks, DHCP reservations and installer ISOs remain.
This deletes guest data; it does not securely erase underlying storage sectors.

```sh
python3 installer/purge.py --uri qemu:///system
python3 installer/purge.py --uri qemu:///system --execute
./argo setup
```

The purge refuses unexpected domain layouts and disks shared by other guests.
Use `--inventory` and `--known-hosts` to select alternative configuration files.
Fresh installation assigns new MAC addresses and updates the retained DHCP
reservations before starting each installer.

## Reusable boot images

Create independent QCOW2 images in a separate libvirt storage pool, similar to
machine images used to launch new cloud instances. Run on the configured local
KVM host and select only fully provisioned guests. Each selected running guest
is gracefully shut down for a consistent copy, then restarted on its original
disk. If the virtual power button has no effect, it requests native shutdown
over root SSH using the existing trusted guest key. The command preserves active disk locations and refuses existing image
names. It copies through libvirt, so controller access to pool files is unnecessary.

```sh
python3 installer/image.py --uri qemu:///system --pool snapshot \
  --output ./boot-image-manifests --label provisioned-20261220 \
  archlinux-core-01 gentoo-core-01 debian-core-01 fedora-core-01 \
  opensuse-core-01 freebsd-core-01 dragonflybsd-core-01 netbsd-core-01 openbsd-core-01
```

The output directory contains image manifests and the original domain XML for
reference. Images have no backing-file dependency on their source VM. In
virt-manager, copy an image into the active disk pool for each new VM, then
choose **Import existing disk image**. Keep the stored image as the reusable
baseline. Assign the new guest its own hostname, network reservation and SSH
host keys. These are disk images, not entries in virt-manager's snapshot tree.

## Package cache

All ten guests use **package cache first, upstream fallback**, including manual
package commands and updates after provisioning. Repository metadata comes from
upstream. Keep `package_cache_url` in `installer/inventory.toml` pointed at the
optional router cache.

- Arch uses native pacman `CacheServer` and independent upstream `Server` lines.
  Set `arch_mirror_servers` in inventory to select those upstream mirrors.
- The other nine guests run a small Python transport on loopback, port 18080
  by default. Native repository URLs point at this local transport, which keeps
  their original HTTP/HTTPS upstream origins in `/etc/argo-cache/relay.json`.
  Package requests try the router first; HTTP errors, missing packages, refused
  connections, timeouts and truncated cache downloads fall back to the original
  upstream URL before replying to the package manager. Metadata bypasses the
  router. Native signing policies and package integrity checks stay enabled.
- The transport runs as `nobody` through the host's native startup service:
  `argo-cache` on Linux and `argo_cache` on BSD. The local service must be running;
  availability of the router cache is never required. Linux logs are available
  through the service manager; BSD daemon logs use `/var/log/argo-cache.log`
  (OpenBSD uses its native rc.d logging).

`package_cache_timeout` limits a stalled router read to five seconds and
`package_cache_budget` limits a cache attempt to twenty seconds by default.
Both are configurable in inventory, as are `package_cache_port` and
`package_upstream_timeout`. Files are buffered before serving a cache hit so a
partial download can be discarded safely. Cache transport never disables TLS
verification or vendor signature checks. No private router certificate is needed.

To check fallback on a guest without changing its repository settings or
installing packages, give the transport verifier a small package URL printed by
the native package manager:

```sh
python3 /usr/local/libexec/argo-cache/verify.py 'PACKAGE_URL'
```

It compares the upstream download against requests through isolated test
listeners with a cache returning 404 and an offline cache. Both results must be
true. Arch uses pacman's native fallback instead of this transport verifier.

The initial OS installer and Python bootstrap can still use upstream directly;
the persistent configuration is installed before Ansible provisions packages.
Gentoo's stage archive also has an explicit cache-first upstream fallback.

### Existing guests

Use the original cache addresses in `legacy_cache_url` and
`legacy_cache_tls_url` to identify settings from older installs.
Preview or apply the configuration independently of provisioning.

```sh
./argo repositories --check --diff
./argo repositories
```

The playbook backs up modified files and refreshes affected package
indexes. It installs no upgrades. Original client files are backed up under
`/etc/argo-cache/upstream/`. Set `package_cache_url` to an empty string and rerun
`./argo repositories` to restore direct upstream URLs and disable the local
transport. Reapply this command after a distribution upgrade or vendor repository
reconfiguration. openSUSE's repository service is disabled while the transport
is configured so it cannot replace the managed URLs during a refresh.

If an index refresh fails, retry with
`./argo repositories -e refresh_repositories=true --limit ubuntu`,
substituting the affected guest or group. The same migration runs before
package installation during `setup`, `configure` and `access`.

Gentoo prefers official binary packages by default, including for `sudo` and
`ncdu`. The `ncdu` binary needs no Zig compiler. Portage falls back to source
when a compatible binary is unavailable. Make and Ninja use six jobs for these
builds, set in `installer/autoinstall/gentoo/make.conf`.

### Taenarus

The OpenWrt `pacman-cache` service loads [the shared Nginx configuration](cache/taenarus.conf)
from `/etc/nginx/pacman-cache.conf`. Keep the USB mount guard in its init script.
The shared cache has a 45 GiB target. Nginx evicts least recently used files
under pressure, targets 5 GiB free and removes objects unused for 60 days.
Repository indexes bypass storage. Test a versioned package URL twice and
look for `X-Cache-Status: HIT` on the second response.

To update this router after reviewing the site configuration, run

```sh
ssh root@taenarus 'set -e
  f=/etc/nginx/pacman-cache.conf
  cat > "$f.next"
  nginx -t -c "$f.next"
  cp -p "$f" "$f.previous"
  mv "$f.next" "$f"
  nginx -c "$f" -s reload' < cache/taenarus.conf
```

To roll back, restore `/etc/nginx/pacman-cache.conf.previous` and repeat
the syntax check and reload on the restored file. The original Arch-only
configuration is saved separately as `/etc/nginx/pacman-cache.conf.pre-argo`.

## Guest power

```sh
./argo status
./argo start --limit debian-core-01
./argo shutdown --limit debian-core-01
```

Omit `--limit` to target all inventory guests. Shutdown waits up to five minutes for
a graceful stop. Power operations never create guests or force a power cut.

## KVM host and storage

Configure the KVM host, connection, network and pools in
[`installer/inventory.toml`](installer/inventory.toml). The default controller
is also the KVM host. For a remote KVM host set `kvm_host` to its SSH destination
and point `kvm_installer_dir` and `kvm_inventory_file` at the matching checkout
and inventory there. Place the same public key in that checkout.

The x86-64 KVM host needs Python 3.11+, libvirt, `virsh`, `virt-xml-validate`,
QEMU with SPICE support, `blkid`, `bsdtar`, GNU `cpio`, `xorriso` and `ssh-keygen`. The active and
persistent network must have one matching reservation per guest name and IP.
The launcher updates both copies with the generated MAC before first boot.

| Location | Purpose |
| --- | --- |
| `iso` pool | One trusted ISO per OS in `/mnt/virt/iso/<group>/` |
| `vmpool01` pool | One sparse `<hostname>.qcow2` per guest for boot, root and other partitions |
| `/mnt/virt/vmi/<hostname>/` | Temporary files removed after Ansible verifies a fresh installation |

Defaults are 4 vCPUs, 8 GiB RAM and one 74 GiB disk per new VM. Override with
`vm_cpus`, `vm_memory_mib` and `vm_disk_gib`. Pool ownership stays unchanged.

### Graphical console

Connect virt-manager to the KVM host using QEMU/KVM over SSH. Each new
guest gets a SPICE port allocated by libvirt on the host's loopback address
(`127.0.0.1`). Virt-manager tunnels it over SSH using `nc` on the KVM host.
No LAN port needs to be opened. Local processes on the KVM host can also
reach these ports, so use this on a trusted host. The VGA text console and
serial console remain available without installing a desktop.

For existing guests, preview and apply the saved display change.

```sh
./argo display --check
./argo display
```

This adds a missing display or migrates Argo's old `listen type="none"`
configuration. It leaves compatible displays alone and refuses conflicting
settings. Running guests keep their current display until a full shutdown and
start. When ready to interrupt guest sessions, run
`./argo shutdown && ./argo start`. Use the same `--limit` on each command
to change only selected guests. An in-guest reboot keeps the old display.

### Guest partitions

Every new VM gets one 8 GiB swap partition on that disk. Root takes the
remaining space after boot partitions and alignment. Existing guests keep
their current partitions.

| Guests | `/boot` | Root at 74 GiB | `/tmp` |
| --- | --- | --- | --- |
| All six Linux distributions | 2 GiB ext4 | ~64 GiB ext4 | 2 GiB tmpfs |
| DragonFly BSD | 2 GiB UFS | ~64 GiB HAMMER2 | 2 GiB tmpfs |
| FreeBSD | On root | ~66 GiB UFS2 | 2 GiB tmpfs |
| NetBSD | On root | ~66 GiB FFSv2 | 2 GiB tmpfs |
| OpenBSD | On root | ~66 GiB FFS2 | 2 GiB MFS |

On first boot Ansible checks active disk swap and the memory-backed `/tmp`
before installing developer tools. Use `TMPDIR=/var/tmp` for larger builds.
On OpenBSD the installer applies `wxallowed` to the filesystem containing
`/usr/local`, which in this layout is root.

The [per-OS installers](installer/autoinstall/) use Arch and Gentoo minimal
media, Ubuntu Server, Debian netinst, Fedora Everything netinst, openSUSE Leap
offline and the four BSD installation CDs. The OpenBSD 8.0 media builder
downloads signed set checksums. The guest scripts partition the
whole virtual disk. Never run them on the host.

For a standalone fresh installation on the KVM host, run
`installer/create.py debian-core-01 --create --uri qemu:///system`.
It leaves the staging directory for inspection. To prepare media offline,
omit `--create` and pass `--iso-dir` and a separate scratch `--directory`.

## Developer tools

After initial access, run the playbook for the desired guest. Each playbook
targets its own inventory group and installs its own `os_packages` with sudo.
The remaining tasks run as the configured administrator.

```sh
ansible-playbook -i installer/inventory.toml installer/debian.yml
```

| Guest | Playbook |
| --- | --- |
| archlinux-core-01 | [`archlinux.yml`](installer/archlinux.yml) |
| debian-core-01 | [`debian.yml`](installer/debian.yml) |
| dragonflybsd-core-01 | [`dragonflybsd.yml`](installer/dragonflybsd.yml) |
| fedora-core-01 | [`fedora.yml`](installer/fedora.yml) |
| freebsd-core-01 | [`freebsd.yml`](installer/freebsd.yml) |
| gentoo-core-01 | [`gentoo.yml`](installer/gentoo.yml) |
| netbsd-core-01 | [`netbsd.yml`](installer/netbsd.yml) |
| openbsd-core-01 | [`openbsd.yml`](installer/openbsd.yml) |
| opensuse-core-01 | [`opensuse.yml`](installer/opensuse.yml) |
| ubuntu-core-01 | [`ubuntu.yml`](installer/ubuntu.yml) |

Use current package indexes and the installation prerequisites in the guest's
`installer/group_vars/` file. Add `--tags packages` for packages alone.

- Linux uses nvm for Node.js LTS and uv for managed Python. BSD uses native
  Node.js, npm and Python with nvm set to `system`.
- Ubuntu and Debian install Astral's uv in `~/.local/bin` and update it on initial provisioning
  or an explicit upgrade. An existing system copy of uv stays in place.
- Rustup tracks stable Rust, including an upstream bootstrap on Gentoo and
  NetBSD. OpenBSD and DragonFly use native Rust.
- Go uses automatic toolchain selection. C and C++ use native compilers.
  Java uses JDK 25 except on NetBSD, which uses JDK 21.

After installing packages, each playbook sets the administrator's login shell
to Bash. Root keeps its original shell. The playbooks preserve existing startup
files and load the development environment from `~/.bashrc` on interactive
login. Ansible reconnects as the administrator and checks the tools in a fresh
interactive login shell, including SQLite imports in both Python commands.
NetBSD also checks that Java, javac and Maven use JDK 21. Reconnect existing
SSH sessions after provisioning to pick up the changes.

For a trusted TypeScript checkout on the guest, pass
`-e typescript_project=/path/to/project`. This runs `npm ci --include=dev`
when `node_modules` is absent and checks the project's local `tsc`. The
project must include a lockfile and a TypeScript dependency.
