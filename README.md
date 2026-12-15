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

## Node Version Manager

Use inventory groups matching the filenames in `installer/group_vars/`. Install the
guest's `os_packages` first. Arch Linux gets `nvm` from its package list.

For the other nine groups, run the playbook as the intended SSH user.

```sh
ansible-playbook -i installer/inventory.toml installer/nvm.yml
```

The playbook installs or updates nvm in `~/.nvm` using the latest upstream
release. It leaves Node.js version selection to the user.

## Rust on BSD

Install each guest's `os_packages` first. DragonFly BSD and OpenBSD use their
native `rust` packages. FreeBSD provides `rustup-init` and NetBSD uses the
upstream installer.

Run `ansible-playbook -i installer/inventory.toml installer/rust.yml` as the intended SSH user
to install or update stable Rust on FreeBSD and NetBSD and set it as the
user's default toolchain.

## uv

Debian uses Astral's standalone installer. After installing the guest packages,
run `ansible-playbook -i installer/inventory.toml installer/uv.yml` to install uv in the SSH user's
`~/.local/bin`. Use `uv self update` for upgrades. The other nine guests get
uv from their OS packages.
