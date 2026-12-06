"""Checks for the local handoff coordinator's authorization boundaries."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('handoff',Path(__file__).resolve().parents[1]/'handoff.py')
handoff=importlib.util.module_from_spec(spec);spec.loader.exec_module(handoff)

class HandoffTests(unittest.TestCase):
    def test_abbreviated_or_option_sha_never_runs_git(self):
        for sha in ['HEAD','--help','abc123','A'*40]:
            with self.subTest(sha=sha),patch.object(handoff,'git') as git:
                with self.assertRaises(ValueError):handoff.validate_sha(sha)
                git.assert_not_called()

    def test_dirty_coordinator_stops_before_worktree_creation(self):
        with patch.object(handoff,'validate_sha'),patch.object(handoff,'git',return_value=' M tracked'),patch.object(handoff.subprocess,'run') as run:
            with self.assertRaises(ValueError):handoff.prepare('claude','a'*40)
            run.assert_not_called()

    def test_repo_lease_rejects_overlapping_agent_job(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(handoff,'STATE',Path(tmp)):
            with handoff.lock():
                with self.assertRaises(ValueError):
                    with handoff.lock():pass
            with handoff.lock():pass

    def test_codex_uses_sandbox_and_no_approval_escape(self):
        command=handoff.agent_command('codex',Path('/tmp/test'),'audit-fix')
        self.assertIn('workspace-write',command)
        self.assertIn('approval_policy="never"',command)
        self.assertIn('sandbox_workspace_write.network_access=false',command)
        self.assertFalse(any('danger' in arg for arg in command))

if __name__=='__main__':unittest.main()
