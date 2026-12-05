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

## Source preflight (2026-12-05)

- Agent-Reach 1.5.0, commit `f65526cbaaad3879473acc1ba6dbefd195caf2be`.
- rdt-cli 0.4.2, commit `5e4fb3720d5c174e976cd425ccc3b879d52cac66`.
- twitter-cli 0.9.0. Exact Python dependency versions: `collector/requirements.lock`.
- Anonymous Reddit RSS `https://www.reddit.com/r/LocalLLaMA/top/.rss?t=day`: HTTP 404, 0 entries.
- Authenticated Reddit and X checks pending owner-provided secondary-account cookies.
- Agent-Reach 1.5.0 has `doctor --json`, but no `channels` subcommand. Upstream 1.6.1 changed these channels to browser-based tools, so it is not used for this env-only deployment.
- CLI help confirms `rdt sub LocalLLaMA -s top -t day -n 15 --json` and `rdt read POST_ID -s top -n 5 --json`.
- Auth helpers which save Reddit credentials or extract browser cookies will not be called. The downstream Python clients accept credentials in memory; the collector will use only read methods. No browser profiles or credential.json files are created.

## Source check result

See `config/source-status.json`. Reddit RSS returned HTTP 404. The rdt-cli HTTP transport returned HTTP 403 with the session, while curl_cffi 0.17.0 with Chrome TLS impersonation returned HTTP 200 for the same session: 15 daily top posts and 5 top-level comments. The collector will use authenticated read-only Reddit JSON requests through curl_cffi, not the incompatible rdt-cli HTTP transport. Credentials remain in `.env` and process memory only.

X user timeline access returned 20 records for `karpathy` via the downstream twitter-cli client. This preflight does not establish complete 24-hour coverage or thread reconstruction; those require implementation and full-run validation. Source methods await owner confirmation.
