# CTO Neuro Signals

Daily, read-only collection of public Reddit and X posts for @cto_neuro.

## Setup status

Repository access verified. Source access is being tested; no collection schedule is installed yet.

## Deployment constraints

- Host account `signals` has no sudo or Docker socket access.
- A root-owned systemd service will start Docker; the container process runs as the host `signals` UID/GID.
- No host network, Docker socket, or Amnezia networks/volumes are exposed to the collector.
- Docker logs: `json-file`, `max-size=10m`, `max-file=3`.
- Schedule: daily 00:30 UTC (07:30 Asia/Ho_Chi_Minh); pending setup.
- Credentials: host-only `.env`, mode 600; never committed or included in image builds.
- Repository-specific deploy key: `/var/lib/cto-neuro-signals/ssh/id_ed25519`, mode 600.
- Public outputs will be `signals/YYYY-MM-DD.json` and `signals/latest.json`.

Pinned versions, manual run commands and cookie maintenance instructions will be added after source verification.
