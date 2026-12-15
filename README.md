# Argo Provisioner

Argo Provisioner is a project for provisioning and managing virtual machines
in a KVM cluster. All virtual machines currently run on a single physical host.

The goal is to reuse the same automation across different KVM hosts and cluster
layouts. Host-specific settings such as network bridges, storage pools, and
libvirt connection URIs belong in configuration so that moving to another host
doesn't require editing scripts.

## Install a headless VM

Run `installer/create.py` on the target x86-64 KVM host. It needs Python 3.11+,
libvirt with `virsh` and `virt-xml-validate`, QEMU, `qemu-img`, `blkid`,
`bsdtar`, GNU `cpio`, `xorriso` and `ssh-keygen`. Guests need internet access.
Use one trusted ISO per inventory group in `<iso-pool-path>/<group>/` and a
writable staging directory accessible to QEMU. The active, persistent libvirt network must
already have one DHCP reservation matching each guest's name and IP.

Each directory in [autoinstall](installer/autoinstall/) contains one OS recipe.
Use the Arch and Gentoo minimal media, Ubuntu Server, Debian netinst, Fedora
Everything netinst, openSUSE Leap offline and the four BSD installation CDs.
The OpenBSD recipe targets 8.0 and downloads the signed set checksums.

```sh
install -Dm644 ~/.ssh/id_ed25519.pub installer/inventory/id_ed25519.pub
installer/create.py debian-core-01 --create --uri qemu:///system
```

Replace the hostname with any entry from `installer/inventory.toml`.
Defaults are 4 vCPUs, 8 GiB RAM and one sparse 64 GiB QCOW2 disk. Override them
with `--cpus`, `--memory` and `--size`. To prepare media offline, omit
`--create` and pass `--iso-dir` and `--directory` with a separate scratch path.

The inventory selects the `iso` and `vmpool01` directory pools. The launcher
asks libvirt to create `<hostname>.qcow2` in the disk pool. Only installation
files go in `/mnt/virt/vmi/<hostname>/`. Pool permissions stay unchanged.

The launcher refuses an existing VM or guest directory. It creates a fresh
disk, updates the live and saved DHCP reservation with libvirt's generated MAC,
then boots the installer once. Keep the launcher running until it starts the
installed disk. Each installer partitions and formats its VM's QCOW2 volume
for the bootloader, root filesystem and any swap or other required partitions.
Depending on the OS, `/boot` lives on the root filesystem or its own partition.
Never run guest scripts on the host or attach installation media to a guest
with data.

## Initial guest access

Use Ansible with the `ansible.posix` and `community.general` collections.
The installers enable root SSH key access and install Python. On OpenBSD,
wait for the first boot package installation to finish. Run the playbook from
the repository root, limiting it to the guest you just installed.

```sh
ansible-playbook -i installer/inventory.toml installer/access.yml -u root --limit debian-core-01
```

The playbook creates the administrator and matching group specified in
`installer/inventory.toml`, grants passwordless sudo and adds the key to
both root and the administrator. It preserves existing keys and SSH daemon
settings. Git ignores the local public key.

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
- Rustup tracks stable Rust, including an upstream bootstrap on Gentoo and
  NetBSD. OpenBSD and DragonFly use native Rust.
- Go uses automatic toolchain selection. C and C++ use native compilers.
  Java uses JDK 25 except on NetBSD, which uses JDK 21.

The playbooks configure `~/.bashrc` and check tool versions. Open a new Bash
session after provisioning. Package versions depend on the guest repositories.

For a trusted TypeScript checkout on the guest, pass
`-e typescript_project=/path/to/project`. This runs `npm ci --include=dev`
when `node_modules` is absent and checks the project's local `tsc`. The
project must include a lockfile and a TypeScript dependency.
