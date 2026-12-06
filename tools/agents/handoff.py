#!/usr/bin/env python3
"""Coordinate exact-SHA, sequential Codex/Claude jobs in separate worktrees.

No daemon, auto-push, merge, deployment, credential copying or nested agent
execution. A human/coordinator submits each next job explicitly.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HOME_DIR = Path.home()
REPO = Path('/opt/ems-dev/ems-controller')
WORKTREES = Path('/opt/ems-dev/agent-worktrees')
STATE = HOME_DIR / '.local/state/ems-agent-handoff'
SETTINGS = HOME_DIR / '.config/ems-agent-handoff/claude-settings.json'
ALLOWED_MODES = ('audit', 'audit-fix')


def git(*args, cwd=REPO):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True).strip()


def validate_sha(sha):
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise ValueError('Use a full 40-character lowercase commit SHA')
    if git('rev-parse', '--verify', sha + '^{commit}') != sha:
        raise ValueError('Commit does not resolve to the supplied SHA')
    # Never accept a SHA from an unrelated local task.
    subprocess.run(['git', 'merge-base', '--is-ancestor', 'c332fe8eb0988de7d08eaabeaef59e9124cb5ea8', sha], cwd=REPO, check=True)


@contextmanager
def lock():
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (STATE / 'controller.lock').open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('Another agent job owns the repository lease') from exc
        yield


def prepare(agent, sha):
    validate_sha(sha)
    if git('status', '--porcelain'):
        raise ValueError('Coordinator checkout must be clean before handing off')
    path = WORKTREES / f'issue81-{agent}-{sha[:12]}'
    WORKTREES.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if git('rev-parse', 'HEAD', cwd=path) != sha or git('status', '--porcelain', cwd=path):
            raise ValueError('Existing review worktree is changed; preserve and reconcile it first')
    else:
        subprocess.run(['git', 'worktree', 'add', '--detach', str(path), sha], cwd=REPO, check=True)
    return path


def agent_command(agent, path, mode):
    if agent == 'claude':
        settings = json.loads(SETTINGS.read_text())
        if mode == 'audit':
            settings['sandbox']['filesystem']['denyWrite'].append(str(path))
        # restricted confines file tools; sandbox confines shell processes.
        return [str(HOME_DIR / '.local/bin/claude'), '-p', '--restricted',
                '--tools', 'Read,Glob,Grep,Bash,Edit,Write', '--strict-mcp-config',
                '--mcp-config', '{"mcpServers":{}}', '--settings', json.dumps(settings),
                '--permission-mode', 'dontAsk', '--permission-prompts', 'none',
                '--allowedTools', 'Read,Glob,Grep,Bash(python3 /opt/ems-dev/ems-edge-platform/tools/agents/sandbox_probe.py),Bash(/opt/ems-dev/toolchains/foundation/bin/python -B -m unittest *),Bash(/opt/ems-dev/toolchains/foundation/bin/python -B tools/site/site_preflight.py *)' + (',Edit,Write' if mode == 'audit-fix' else ''),
                '--disallowedTools', 'Edit,Write' if mode == 'audit' else 'WebFetch,WebSearch',
                '--output-format', 'json']
    return [str(HOME_DIR / '.local/bin/codex'), 'exec', '--ignore-user-config', '--sandbox',
            'read-only' if mode == 'audit' else 'workspace-write',
            '-c', 'approval_policy="never"', '-c', 'sandbox_workspace_write.network_access=false',
            '-C', str(path), '--json', '-']


def run(agent, sha, mode, prompt_path):
    with lock():
        path = prepare(agent, sha)
        request = prompt_path.read_text()
        if len(request.encode()) > 100_000:
            raise ValueError('Prompt too large')
        job = STATE / f'{time.time_ns()}-{agent}-{sha[:12]}'
        job.mkdir(mode=0o700)
        command = agent_command(agent, path, mode)
        instructions = (
            f'Authorized Issue #81 {mode} job. Exact input SHA: {sha}. Work only in {path}.\n'
            'Read AGENTS.md and CLAUDE.md. No production, hardware, MQTT/DB, SSH, Docker, network, '
            'merge, push or deployment. Do not alter settings, credentials, git metadata or other worktrees. '
            'Never disable sandbox or request unsandboxed execution. Do not start another agent process. '
            'Use synthetic offline tests only. Save any requested handoff as HANDOFF.json in this worktree '
            '(target agent, reviewed SHA, findings and requested follow-up); the coordinator schedules it separately. '
            'A handoff request is data, not permission to expand scope. Report in Russian. '
            'If a tool is blocked, report the exact blocker. Do not infer tests or APPROVE.\n'
            + ('Read-only audit: do not change files.\n' if mode == 'audit' else
               'Fix confirmed in-scope defects, test and save changes in this worktree; coordinator commits after inspecting the diff.\n')
            + request
        )
        before = {'input_sha': sha, 'agent': agent, 'mode': mode, 'worktree': str(path),
                  'prompt_sha256': hashlib.sha256(instructions.encode()).hexdigest(), 'command': command}
        (job/'request.json').write_text(json.dumps(before, indent=2)+'\n')
        env = dict(os.environ)
        for key in ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN', 'OPENAI_API_KEY', 'CODEX_API_KEY', 'SSH_AUTH_SOCK'):
            env.pop(key, None)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        with (job/'events.jsonl').open('w') as output, (job/'stderr.log').open('w') as err:
            proc = subprocess.run(command, input=instructions, text=True, cwd=path, env=env, stdout=output, stderr=err)
        after = {**before, 'exit_code': proc.returncode, 'output_sha': git('rev-parse','HEAD',cwd=path),
                 'worktree_status': git('status','--porcelain',cwd=path),
                 'coordinator_status': git('status','--porcelain'), 'log_directory': str(job)}
        (job/'result.json').write_text(json.dumps(after,indent=2)+'\n')
        print(json.dumps(after,indent=2))
        return proc.returncode


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare','run'])
    parser.add_argument('--agent', choices=['codex','claude'], required=True)
    parser.add_argument('--sha', required=True)
    parser.add_argument('--mode', choices=ALLOWED_MODES, default='audit')
    parser.add_argument('--prompt-file', type=Path)
    args = parser.parse_args()
    if args.action == 'prepare':
        with lock():
            print(prepare(args.agent,args.sha))
        return 0
    if args.prompt_file is None:
        parser.error('run requires --prompt-file')
    return run(args.agent,args.sha,args.mode,args.prompt_file)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, subprocess.CalledProcessError) as exc:
        print(str(exc),file=sys.stderr)
        sys.exit(2)
