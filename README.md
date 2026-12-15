# Argo Provisioner

Argo Provisioner is a project for provisioning and managing virtual machines
in a KVM cluster. All virtual machines currently run on a single physical host.

The goal is to reuse the same automation across different KVM hosts and cluster
layouts. Host-specific settings such as network bridges, storage pools, and
libvirt connection URIs belong in configuration so that moving to another host
doesn't require editing scripts.

## Initial guest access

Use Ansible with the `ansible.posix` and `community.general` collections.
Guests need Python, a configured package manager and an existing privileged
SSH login. From the repository root, copy only the public key and run the
playbook with your bootstrap account.

```sh
install -Dm644 ~/.ssh/id_ed25519.pub installer/inventory/id_ed25519.pub
ansible-playbook -i installer/inventory.toml installer/access.yml -u root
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
