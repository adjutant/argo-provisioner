# KVM cluster management

This repository manages a KVM cluster that currently runs on a single host.
Keep code and scripts reusable on other KVM hosts and across different cluster
layouts.

## Ansible only

- All VM installation and management must go through Ansible playbooks.
  This includes media preparation, storage, networking, guest lifecycle,
  SSH access and software configuration.
- Never operate on VMs or the hypervisor directly, including for testing,
  inspection or troubleshooting. No manual virsh, QEMU, virt-manager, SSH
  or standalone provisioning commands. Keep installer scripts inside the
  Ansible workflow.
- Write and validate automation offline. Leave live playbook runs to the
  user unless they explicitly request an Ansible run for a specific target.

## Portability

- Keep deployment-specific values in inventory or configuration. Use arguments
  or environment variables for runtime overrides.
- Avoid hardcoding hostnames, IP addresses, usernames, paths, network bridges,
  storage pools, device names, VM names, or libvirt connection URIs.
- Support a single local host without assuming that every target is local.
  Make the target explicit when an operation could affect the wrong host or VM.
- Validate required settings and host capabilities before making changes.
  Report missing inputs clearly instead of guessing host-specific values.
- Document prerequisites and configuration with portable examples. Keep
  credentials and private host configuration out of version control.
