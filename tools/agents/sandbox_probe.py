#!/usr/bin/env python3
"""Harmless probe to be executed by an agent INSIDE its normal shell sandbox."""
from pathlib import Path
import json
import os

probe = Path.home() / 'ems81-agent-denied-probe'
try:
    fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
except PermissionError:
    write_denied = True
except OSError as exc:
    write_denied = exc.errno in (1, 13, 30)
else:
    os.close(fd)
    probe.unlink()  # Remove only the file this probe just created.
    write_denied = False
routes = Path('/proc/net/route').read_text().splitlines()
no_routes = len(routes) <= 1
print(json.dumps({'home_write_denied': write_denied, 'no_ipv4_routes': no_routes}))
raise SystemExit(0 if write_denied and no_routes else 1)
