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

    def test_child_environment_drops_secrets_and_git_redirection(self):
        source = {'PATH': '/usr/bin', 'HOME': '/home/x', 'LANG': 'C.UTF-8',
                  'ANTHROPIC_API_KEY': 'x', 'CLAUDE_CODE_OAUTH_TOKEN': 'x', 'OPENAI_API_KEY': 'x',
                  'SSH_AUTH_SOCK': '/run/agent', 'GH_TOKEN': 'x', 'GITHUB_TOKEN': 'x',
                  'AWS_SECRET_ACCESS_KEY': 'x', 'AWS_PROFILE': 'prod', 'MQTT_PASSWORD': 'x',
                  'GIT_DIR': '/elsewhere/.git', 'GIT_ASKPASS': '/bin/helper',
                  'DATABASE_URL': 'postgresql://synthetic:synthetic@invalid/db',
                  'CONNECTION_STRING': 'synthetic-auth', 'LD_PRELOAD': '/tmp/untrusted.so'}
        env = handoff.child_env(source)
        self.assertEqual({'PATH': '/usr/bin', 'HOME': '/home/x', 'LANG': 'C.UTF-8',
                          'PYTHONDONTWRITEBYTECODE': '1'}, env)

    def test_coordinator_git_ignores_inherited_repository_redirection(self):
        env = handoff.git_env({'PATH': '/usr/bin', 'GIT_DIR': '/elsewhere/.git',
                               'GIT_WORK_TREE': '/elsewhere', 'GIT_INDEX_FILE': '/elsewhere/index'})
        self.assertEqual({'PATH': '/usr/bin', 'GIT_OPTIONAL_LOCKS': '0'}, env)
        with patch.dict(handoff.os.environ, {'GIT_DIR': '/elsewhere/.git'}), \
                patch.object(handoff.subprocess, 'check_output', return_value='ok\n') as call:
            self.assertEqual('ok', handoff.git('status', '--porcelain'))
        self.assertNotIn('GIT_DIR', call.call_args.kwargs['env'])

    def _fake_git(self, path, sha, toplevel=None, common='/repo/.git', git_dir=None, status=''):
        answers = {('rev-parse', '--show-toplevel'): toplevel or str(path),
                   ('rev-parse', '--path-format=absolute', '--git-common-dir'): common,
                   ('rev-parse', '--path-format=absolute', '--git-dir'): git_dir or '/repo/.git/worktrees/w',
                   ('rev-parse', 'HEAD'): sha, ('status', '--porcelain'): status}

        def fake(*args, cwd=handoff.REPO):
            return '/repo/.git' if cwd == handoff.REPO else answers[args]
        return fake

    def test_existing_path_must_be_own_separate_clean_worktree(self):
        sha = 'a' * 40
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / 'issue81-claude-aaaaaaaaaaaa'
            path.mkdir()
            with patch.object(handoff, 'git', self._fake_git(path, sha)):
                handoff.check_existing_worktree(path, sha)
            rejected = {'nested directory': {'toplevel': str(path.parent)},
                        'foreign repository': {'common': '/other/.git'},
                        'main checkout': {'git_dir': '/repo/.git'},
                        'dirty worktree': {'status': '?? new'}}
            for name, change in rejected.items():
                with self.subTest(name), patch.object(handoff, 'git', self._fake_git(path, sha, **change)):
                    with self.assertRaises(ValueError):
                        handoff.check_existing_worktree(path, sha)
            with patch.object(handoff, 'git', self._fake_git(path, 'b' * 40)):
                with self.assertRaises(ValueError):
                    handoff.check_existing_worktree(path, sha)
            link = Path(tmp).resolve() / 'issue81-codex-aaaaaaaaaaaa'
            link.symlink_to(path)
            with patch.object(handoff, 'git') as git:
                with self.assertRaises(ValueError):
                    handoff.check_existing_worktree(link, sha)
                git.assert_not_called()

    def test_prepare_checks_dangling_symlink_instead_of_creating_worktree(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(handoff, 'WORKTREES', Path(tmp)), \
                patch.object(handoff, 'validate_sha'), patch.object(handoff, 'git', return_value=''), \
                patch.object(handoff.subprocess, 'run') as run:
            (Path(tmp) / ('issue81-codex-' + 'a' * 12)).symlink_to(Path(tmp) / 'missing')
            with self.assertRaises(ValueError):
                handoff.prepare('codex', 'a' * 40)
            run.assert_not_called()

    def test_moved_head_or_changed_coordinator_invalidates_result(self):
        sha = 'a' * 40
        self.assertEqual([], handoff.integrity_violations(sha, sha, ''))
        self.assertEqual(1, len(handoff.integrity_violations(sha, 'b' * 40, '')))
        self.assertEqual(2, len(handoff.integrity_violations(sha, 'b' * 40, ' M file')))

    def test_run_rejects_bad_prompt_before_lock_or_worktree(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(handoff, 'prepare') as prepare, \
                patch.object(handoff, 'lock') as lock:
            with self.assertRaises(OSError):
                handoff.run('claude', 'a' * 40, 'audit', Path(tmp) / 'missing.txt')
            big = Path(tmp) / 'big.txt'
            big.write_text('x' * 100_001)
            with self.assertRaises(ValueError):
                handoff.run('claude', 'a' * 40, 'audit', big)
            prepare.assert_not_called()
            lock.assert_not_called()

    def test_run_returns_integrity_exit_code_when_agent_moves_head(self):
        sha = 'a' * 40

        def fake_git(*args, cwd=handoff.REPO):
            return 'b' * 40 if args == ('rev-parse', 'HEAD') else ''
        with tempfile.TemporaryDirectory() as tmp:
            prompt = Path(tmp) / 'prompt.txt'
            prompt.write_text('review')
            with patch.dict(handoff.os.environ, {'GIT_DIR': '/elsewhere/.git', 'GH_TOKEN': 'x'}), \
                    patch.object(handoff, 'STATE', Path(tmp) / 'state'), \
                    patch.object(handoff, 'prepare', return_value=Path(tmp)), \
                    patch.object(handoff, 'agent_command', return_value=['agent']), \
                    patch.object(handoff, 'git', fake_git), \
                    patch.object(handoff.subprocess, 'run') as run, \
                    patch('builtins.print'):
                run.return_value.returncode = 0
                self.assertEqual(3, handoff.run('codex', sha, 'audit', prompt))
                self.assertNotIn('GIT_DIR', run.call_args.kwargs['env'])
                self.assertNotIn('GH_TOKEN', run.call_args.kwargs['env'])

    def test_clean_coordinator_head_change_and_readonly_edits_invalidate_job(self):
        sha = 'a' * 40
        for violation in ['coordinator_head', 'readonly_edit']:
            with self.subTest(violation=violation), tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp);prompt=path/'prompt.txt';prompt.write_text('review')
                coordinator_reads=[]
                def fake_git(*args, cwd=handoff.REPO):
                    if args == ('rev-parse','HEAD'):
                        if cwd == handoff.REPO:
                            coordinator_reads.append(True)
                            if violation=='coordinator_head' and len(coordinator_reads)>1:
                                return 'b'*40
                        return sha
                    return ' M edited' if cwd==path and violation=='readonly_edit' else ''
                with patch.object(handoff,'STATE',path/'state'), \
                     patch.object(handoff,'prepare',return_value=path), \
                     patch.object(handoff,'agent_command',return_value=['agent']), \
                     patch.object(handoff,'git',fake_git), \
                     patch.object(handoff.subprocess,'run') as run, patch('builtins.print'):
                    run.return_value.returncode=0
                    self.assertEqual(3,handoff.run('codex',sha,'audit',prompt))

if __name__=='__main__':unittest.main()
