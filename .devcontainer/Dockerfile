FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm

# Remove stale Yarn APT source (expired key NO_PUBKEY 62D54FD4003F6525) so
# apt-get update succeeds during devcontainer feature installation.
RUN rm -f /etc/apt/sources.list.d/yarn.list
