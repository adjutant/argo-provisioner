# Argo Provisioner

Argo Provisioner is a project for provisioning and managing virtual machines
in a KVM cluster. All virtual machines currently run on a single physical host.

The goal is to reuse the same automation across different KVM hosts and cluster
layouts. Host-specific settings such as network bridges, storage pools, and
libvirt connection URIs belong in configuration so that moving to another host
doesn't require editing scripts.

The project is in early development. This branch contains the
[development guidelines](AGENTS.md) and project documentation. Provisioning
scripts have yet to be added.
