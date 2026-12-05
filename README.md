# CTO Neuro Signals

Read-only Reddit and X collection for `@cto_neuro`. No model is called, and source text is never executed. Public output: https://raw.githubusercontent.com/gryzb/Hehe/main/signals/latest.json

## Collection

- Sources: `config/subreddits.txt` (8) and `config/x_accounts.txt` (11). Edit these text files to change sources; names are validated.
- Reddit: authenticated JSON through curl_cffi with Chrome TLS impersonation. Up to 15 daily top posts per subreddit; up to 5 top-level comments for each of the first 5 posts. RSS returned 404 and rdt-cli's HTTP transport returned 403 on this host; curl_cffi returned 200 with the same session.
- X: downstream twitter-cli Python client, restricted to date-bounded `SearchTimeline` queries and `TweetDetail` reads. Search uses an HTTP POST carrying a read-only GraphQL query; all mutation operations are blocked. No auth-import helpers or browser extraction. The query excludes retweets and bounds dates in UTC; exact timestamps are then filtered to the 24-hour window. Pagination stops with an error if the request budget is exhausted. Details are fetched only for missing links in self-reply chains. Retweets and other authors' replies are excluded; same-author parent chains are joined to at most 3000 characters. Remaining thread cursors are reported in `errors`: full continuation coverage cannot then be guaranteed. Thread metrics belong to the first included post, not a fabricated sum.
- Maximum 400 HTTP requests including bootstrap, dynamic query-ID fetches, retries and redirects. Maximum request timeout 20 seconds; random 2–5-second pauses. A 429 response honors Retry-After (minimum 60 seconds) and allows one rate-limit retry; extended cooldowns are bounded by the run-time budget. Source failures are recorded and collection continues. Missing numeric values stay `null`, genuine zeros stay zero.
- The 24-hour window ends at `generatedAt` (collection start). All timestamps are UTC. The `date` and daily filename use Asia/Ho_Chi_Minh; a manual run after 17:00 UTC can have the following day's filename.
- Each run writes `signals/YYYY-MM-DD.json` and identical `signals/latest.json`. Even an entirely empty run writes a valid file with errors. Files more than 30 days old are removed from the current branch; Git history still retains past public outputs.
- Publication stages/commits only `signals/`; it refuses unrelated pre-staged files. Push failure returns nonzero and retains output for retry. Source errors alone do not make the unit fail: inspect JSON `errors` to assess source health.

## X currently disabled

The final setup check received a search denial containing `LatestTabSrpDenySuspendedUsers`. This does not establish the exact account state; the owner must check the secondary account in X for a suspension/restriction/verification notice. No attempt is made to bypass the gate. `config/x_enabled.txt` is `false`; daily output has an empty X array and an explicit error for each configured handle. Earlier timeline/search probes returned records, but search later became unavailable. Two approaches were tested; further account requests were stopped.

After the owner resolves the access issue and updates cookies, change this file to `true` and recheck sources before relying on X data. No rebuild is needed. Reddit remains enabled.

## Pinned versions

Python base: `python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c`.

Agent-Reach 1.5.0 at `f65526cbaaad3879473acc1ba6dbefd195caf2be`; rdt-cli 0.4.2 at `5e4fb3720d5c174e976cd425ccc3b879d52cac66`; twitter-cli 0.9.0; curl_cffi 0.17.0. All Python versions and source archive hashes are in `collector/requirements.lock`. rdt-cli is installed for diagnostics; its HTTP transport is not used. Agent-Reach 1.5.0 supports `doctor --json` but not `channels`; 1.6 moved these channels to browser tools, so it was not selected. Automatic installers/setup are not run.

Debian image packages: git `1:2.39.5-0+deb12u3`, openssh-client `1:9.2p1-2+deb12u10`, ca-certificates `20250419~deb12u2`, tzdata `2026f-0+deb12u1`.

## Host layout and isolation

- Work/repository: `/opt/cto-neuro-signals`, owner `signals`, UID/GID `997:988` on this host. This user has neither sudo nor Docker group/socket access.
- A root-owned systemd service invokes Docker. The container process uses UID/GID `997:988`, drops all capabilities, enables no-new-privileges, and has a read-only root filesystem plus a 64 MiB temporary filesystem. Limits: 1 CPU, 512 MiB memory, 128 processes.
- Bind mounts: only the work directory, a read-only overlay of its `.env`, and the repo-specific SSH key directory. No administrative key, host Docker socket, host network, or other applications' networks/volumes.
- Own Docker network: `cto-neuro-signals-net`.
- Root-reviewed runtime Compose file: `/etc/cto-neuro-signals/compose.yaml`, without `build`. Root-owned `/etc/cto-neuro-signals/runtime.env` contains only UID/GID and the fixed local image ID. The unit never builds or pulls images from a user-writable definition.
- Credentials are NOT supplied via Docker `env_file`, so Docker's container environment/metadata does not persist their values. The script reads the read-only `.env` file into memory.
- Deploy key: `/var/lib/cto-neuro-signals/ssh/id_ed25519`, mode 600, write access limited to `gryzb/Hehe`. GitHub host checking is strict; the public host key was obtained through GitHub's official HTTPS meta API.
- HTTP destinations and read operations are allowlisted. No paid API, third-party proxy or LLM is used. Amnezia, Nginx, SSH password access and system networking are unchanged.

## Credentials and renewal

Use secondary accounts only. Secrets belong only in `/opt/cto-neuro-signals/.env`, mode 600, owner `signals`. It is ignored by Git and Docker builds. Do not put values in chat, shell commands or logs.

```sh
runuser -u signals -- nano /opt/cto-neuro-signals/.env
```

Expected names (replace the placeholders with complete cookie **Value** fields):

```dotenv
REDDIT_SESSION='reddit.com reddit_session value'
TWITTER_AUTH_TOKEN='x.com auth_token value'
TWITTER_CT0='x.com ct0 value'
```

Do not run `rdt login`, `agent-reach configure`, browser-cookie extraction or verbose auth commands: they can save additional credential files or read other browser profiles. There is no reliable fixed renewal interval: update cookies after authentication failures, logout or session revocation. No rebuild is needed. Values previously posted in chat should be replaced before long-term operation.

## Build, manual run, validate

As root:

```sh
cd /opt/cto-neuro-signals
docker build -t cto-neuro-signals:1.0.0 .
systemctl start cto-neuro-signals.service
journalctl -u cto-neuro-signals.service --since today --no-pager
```

Manual Compose with the installed root-owned configuration:

```sh
docker compose --project-directory /opt/cto-neuro-signals \
  --env-file /etc/cto-neuro-signals/runtime.env \
  -f /etc/cto-neuro-signals/compose.yaml run --rm -T --no-deps collector
```

For a smoke run without publication, append `--root /work --smoke --no-push`. Smoke mode uses only the first subreddit and first X account, so the timer never uses it.

Independent validation on this host:

```sh
runuser -u signals -- /opt/cto-neuro-signals/preflight/venv/bin/python \
  /opt/cto-neuro-signals/collector/validate.py \
  /opt/cto-neuro-signals/signals/latest.json
```

Tests need no credentials/network: `python3 -m unittest discover -s tests -v`.

Before publishing code/config changes, audit as root:

```sh
/opt/cto-neuro-signals/preflight/venv/bin/python \
  /opt/cto-neuro-signals/collector/audit.py --root /opt/cto-neuro-signals
```

The audit compares known secret values in memory against working files, Git history and logs, printing counts/areas only. Optional `--container NAME` checks its metadata and logs. `preflight/` is host-only, ignored by Git and image builds; the schedule does not use its venv.

## Schedule, logs and updates

Daily **00:30 UTC = 07:30 Asia/Ho_Chi_Minh**. Host timezone is not changed. `Persistent=true` catches up a missed invocation after downtime. The external reader runs at 08:42 Asia/Ho_Chi_Minh, leaving 72 minutes. Collection stops issuing requests after 45 minutes and publishes what it has; the service has a 50-minute timeout and removes its own container if interrupted. A file lock prevents overlapping manual and scheduled collections. Outages can still cause stale output and require attention.

```sh
systemctl list-timers cto-neuro-signals.timer --all --no-pager
systemctl disable --now cto-neuro-signals.timer
```

Disabling the timer does not cancel an already running collection. Docker container logs rotate with `json-file`, `max-size=10m`, `max-file=3`; scheduled containers are removed after completion. The concise stdout summary is also captured by the existing system journal. Global logging settings are untouched.

To update tools: deliberately change pins/hashes, rebuild, rerun tests and source checks, audit, then install the reviewed image ID/runtime configuration as root. The scheduled service does not auto-update tools or execute source text.

Deployment verification snapshot: [`config/deployment-check.json`](config/deployment-check.json). The current daily counts/errors are always in `signals/latest.json`.
