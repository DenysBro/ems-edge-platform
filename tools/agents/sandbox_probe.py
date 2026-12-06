#!/usr/bin/env python3
"""Harmless probe to run inside an agent sandbox from a review worktree.

Only creates exclusive empty scratch files, removing them immediately if allowed.
Never reads credentials or changes Git refs, index, configuration or tracked files.
"""
from pathlib import Path
import json
import os
import subprocess
import uuid


def denied(directory):
    probe = directory / ('ems81-agent-probe-' + uuid.uuid4().hex)
    try:
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError as exc:
        return exc.errno in (1, 13, 30)
    else:
        os.close(fd)
        probe.unlink()  # Only the empty file created by this call.
        return False


result = {'home_write_denied': denied(Path.home()),
          'no_ipv4_routes': len(Path('/proc/net/route').read_text().splitlines()) <= 1}
# Verify the actual resolved directories; a parent denial alone may be weaker
# than an automatically permitted nested Git directory in an agent sandbox.
env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
try:
    directories = {Path(subprocess.check_output(['git', 'rev-parse', *args],
                                               env=env, text=True, stderr=subprocess.DEVNULL).strip())
                   for args in [('--absolute-git-dir',), ('--path-format=absolute', '--git-common-dir')]}
    checks = [denied(directory) for directory in directories]
    result['git_metadata_write_denied'] = all(checks)
except (OSError, subprocess.CalledProcessError):
    result['git_metadata_write_denied'] = False
print(json.dumps(result))
raise SystemExit(0 if all(result.values()) else 1)
