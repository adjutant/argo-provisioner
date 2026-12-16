# KVM cluster management

This repository manages a KVM cluster that currently runs on a single host.
Keep code and scripts reusable on other KVM hosts and across different cluster
layouts.

## User-run automation

- Write Ansible playbooks, standalone launchers and custom scripts that the
  user can run to install and manage every VM without an LLM. Document the
  commands and keep all operational steps in the automation.
- Agents must never operate on VMs or KVM themselves. Leave live runs to
  the user, including installation, inspection, testing and troubleshooting.
  This applies equally to direct commands, scripts and Ansible runs.
- Validate changes offline with syntax checks, fixtures and mocks. Do not
  connect to a hypervisor or guest, even for a read-only check.
- For FreeBSD, call native `pkg` directly from Ansible and installer scripts.
  Avoid `community.general.pkgng` and automatic package module selection there.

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
