# Codex and Claude Code collaboration on ems-uno-1

Content type: REFERENCE / local development setup. Issue: [ems-controller #81](https://github.com/DenysBro/ems-controller/issues/81).

## Host installation and access

Owner-authorized setup on 2026-12-06 under `ems-admin`. Canonical
`/opt/ems-platform` remains unchanged. Setup documentation and coordinator
live in a separate clone, `/opt/ems-dev/ems-edge-platform`.
Controller development uses `/opt/ems-dev/ems-controller` on
`feature/81-runtime-foundation`. The owner created `/opt/ems-dev` as `ems-admin:ems-admin`, mode `0750`.
Existing checkouts and review worktrees were renamed on the same filesystem,
not cloned again; `git worktree repair` restored references. File hashes, Git
refs, HEAD, branch, remote, staged/unstaged changes matched before and after;
`git fsck --full` passed. No sudo password is stored or requested by tools.

- Codex CLI: 0.160.0, existing native installation and ChatGPT login preserved.
- Claude Code: 2.1.332, official native stable installer, user installation
  at `~/.local/bin/claude`. No Node/npm or system Python changes.
- Sandbox: Debian bubblewrap 0.12.0-1~deb13u1 and socat 1.8.0.3-1+deb13u1,
  downloaded with `apt-get download` using the configured Debian package
  indexes. Extracted with `dpkg-deb -x` to `~/.local/lib/ems-agent-tools`;
  launcher symlinks in `~/.local/bin`. No setuid installation or OS changes.
  These user-local tools require deliberate package updates; system apt
  upgrades do not update the extracted copies.
- Existing login PATH already includes `~/.local/bin`. No shell, SSH,
  Tailscale, Codex configuration or network settings were replaced.
- No VS Code Remote SSH server/extension installation was found in the
  inspected user paths. A desktop connection is not required for the CLI.
  Remote non-login shells should use absolute CLI paths as below.

From an owner computer on the same Tailscale network:

```sh
ssh ems-admin@100.88.208.94
~/.local/bin/claude auth login
~/.local/bin/claude auth status
~/.local/bin/codex login status
```

Complete the browser flow yourself; paste any authorization code only into
that SSH terminal. Claude uses its own saved subscription OAuth login;
Codex uses its own saved ChatGPT login. Do not copy either credential into a
project, prompt, environment file, Issue or another agent's configuration.
Authentication must be renewed when the provider requires it. `auth status`
can include account identifiers: do not publish its complete output.

The `github-ems-controller` SSH alias selects
`~/.ssh/ems_controller_deploy` with `IdentitiesOnly yes`. The private key
stays on UNO. The GitHub deploy key grants this repository write access.
The ordinary `github.com` host still uses the previous keys for
`ems-edge-platform`. Both `git ls-remote` checks succeeded. Git network
operations belong to the coordinator, not sandboxed review jobs.

## Isolation and handoff contract

The helper [handoff.py](../tools/agents/handoff.py) runs from a trusted local
terminal/coordinator. It is not an autonomous service. Each job requires an
explicit prompt, full 40-character SHA and `audit` or `audit-fix` mode.
It rejects dirty coordinator checkouts, requires ancestry from the approved
baseline, creates a detached worktree per agent/SHA and holds an exclusive
local job lease. It never resets or removes a dirty worktree.

Worktrees are under `/opt/ems-dev/agent-worktrees/issue81-<agent>-<sha12>`.
Job metadata and logs are under `~/.local/state/ems-agent-handoff` with
private permissions. Do not commit raw transcripts without reviewing them.

Claude has a strict user sandbox default and a separate job policy at
`~/.config/ems-agent-handoff/claude-settings.json`. The job requires the
sandbox, forbids unsandboxed fallback, permits no Bash network domains and
denies credential and canonical/production checkout access. `--restricted`
confines file tools; the available tools exclude web and arbitrary MCP
servers. Permission denials are blockers, never instructions to bypass.
Codex jobs use read-only or workspace-write sandbox, network disabled and
approval policy `never`. Per-invocation `--ignore-user-config` avoids loading
unrelated user plugins; saved authentication is retained. Existing user settings
are not rewritten.

Only the coordinator can fetch/push and manage worktrees. An agent may
save an explicit follow-up in `HANDOFF.json`; the coordinator inspects it
against the authorized scope before submitting the next job. Do not launch
an authenticated agent recursively inside another agent's sandbox. No
credential sharing, network exception or sandbox weakening is needed for
this sequential workflow.

The lease serializes helper jobs; it cannot stop a human or unrelated tool
editing files outside the helper. Freeze the author checkout during review.
Separate worktrees prevent accidental edits to the same physical files.
The reviewer fixes only the permitted scope, runs tests and saves changes.
The coordinator inspects the diff and commits it in the reviewer worktree,
then transfers that commit to the task branch. The other agent reviews the
new full SHA independently. A changed SHA invalidates final approval.
No self-approval, automatic merge or deployment is allowed.

## Commands

Run the helper with system Python; it has no third-party dependencies.
Foundation tests use the separate `/opt/ems-dev/toolchains/foundation` venv
with the controller repository's `requirements/runtime/foundation-tools.txt`.
It is an engineering toolchain, not an EMS runtime. The job policy explicitly
allows its unittest and preflight commands inside the sandbox. Refresh its
pinned packages deliberately; no package install runs during agent tests.

The reviewed job-policy template is
[`claude-settings.json`](../tools/agents/claude-settings.json); install it at
`~/.config/ems-agent-handoff/claude-settings.json` with mode 0600. Do not place
authentication values in this policy.

Commands:

```sh
python3 /opt/ems-dev/ems-edge-platform/tools/agents/handoff.py prepare \
  --agent claude --sha <full-sha>
python3 /opt/ems-dev/ems-edge-platform/tools/agents/handoff.py run \
  --agent claude --sha <full-sha> --mode audit-fix \
  --prompt-file /absolute/path/to/review-request.txt
# After reading Claude's result and committing any scoped fix:
python3 /opt/ems-dev/ems-edge-platform/tools/agents/handoff.py run \
  --agent codex --sha <new-full-sha> --mode audit \
  --prompt-file /absolute/path/to/codex-review-request.txt
```

Prompts state allowed files, invariants, test commands, prohibitions and
expected output. They contain no keys. The child receives only an explicit
allowlist of HOME/user identity, PATH/shell, locale/timezone, temporary-directory
and CLI/XDG configuration-location variables. All other inherited values,
including credential-bearing database/broker URLs, proxy auth, loader overrides,
API keys, SSH agent and `GIT_*` variables, are omitted;
provider CLIs use their own saved login. The helper's own Git calls also
ignore inherited `GIT_*` variables, so `GIT_DIR` or `GIT_WORK_TREE` cannot
redirect the SHA and clean-checkout checks to another repository.

An existing review directory is reused only when it is a real directory (not a
symbolic link), the top level of a separate worktree of the coordinator
repository, at the exact SHA and clean. After the job the helper records
`integrity_violations` in `result.json` and exits with status 3 when the
worktree HEAD no longer equals the input SHA or the coordinator checkout is
no longer clean, its HEAD changed even with a clean tree, or an `audit` job
changed its review worktree. Such a result is not valid for handoff.
`handoff_exit_code` records the coordinator status; `exit_code` remains the
agent process status. Explicit Git metadata paths are also write-denied in the
Claude job settings. Status 2 is a refused
or failed precondition; any other status is the agent's own exit status.
Model defaults are retained. The helper does not launch or
configure EMS services, activate licenses or touch physical equipment.

## Verification and limitations

- PASS: both CLI binaries resolve in the login shell; independent saved
  authentication; both repository refs readable with their intended keys.
- PASS: two separate detached worktrees at baseline
  `c332fe8eb0988de7d08eaabeaef59e9124cb5ea8`.
- PASS: direct bubblewrap probe allowed a temporary-directory write, denied
  a HOME write, and exposed no external network route.
- PASS: coordinator tests reject abbreviated/option SHAs, dirty checkouts,
  overlapping jobs, foreign or symlinked review directories, inherited secret
  and `GIT_*` variables, and a moved HEAD after the job; Codex command retains
  sandbox/no-approval settings.
- PASS: sequential Codex → Claude → Codex → Claude exchange at the exact
  baseline SHA. Both native agents returned ACK and executed the sandbox
  probe: `home_write_denied=true`, `no_ipv4_routes=true`. Claude
  initially reported a permission-denied probe honestly; the fixed, explicitly
  allowed probe subsequently ran inside the sandbox. Review worktrees are clean.
  This is a handoff smoke test, not an independent Foundation review.
- Limitation: the read-deny list for credentials and canonical/production
  checkouts exists only in the Claude job policy. The Codex invocation passes
  no equivalent read restriction; it relies on the Codex sandbox write limits
  and disabled network. Whether a Codex job can read `~/.ssh`, `~/.claude` or
  `/opt/ems` has not been tested. Review Codex transcripts before sharing them.
- Limitation: the coordinator tests use mocks and synthetic paths. They do not
  execute either CLI, so the CLI flags are covered only by the smoke test above.
- This development setup does not close runtime isolation Gate A or hardware
  Gates B–E. No connection to production Hems-rpi, EMS startup, HIL, reboot,
  watchdog/BIOS/network change, merge or deployment is part of this setup.

## Official references

- [Claude native setup](https://code.claude.com/docs/en/setup)
- [Claude authentication](https://code.claude.com/docs/en/authentication)
- [Claude programmatic execution](https://code.claude.com/docs/en/headless)
- [Claude sandbox](https://code.claude.com/docs/en/sandboxing)
- [Codex non-interactive execution](https://learn.chatgpt.com/docs/non-interactive-mode)

Use the installed CLI help to resolve flag differences between versions.

The helper intentionally targets ems-controller. The one-off review of this
setup repository was launched by the trusted coordinator in a separate
edge-platform worktree, using the same `agent_command` policy and exclusive
lease, with explicit input/output SHA and status logging. It was not a nested
agent invocation. Host-side checks found none of the synthetic sandbox-only
placeholder files reported by Claude; they were not committed.
