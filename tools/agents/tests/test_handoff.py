"""Offline authorization, provenance and handoff regression tests; no agent/network."""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('handoff', Path(__file__).resolve().parents[1]/'handoff.py')
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root/'repo'
        self.repo.mkdir()
        def run(*args):
            return subprocess.check_output(['git', *args], cwd=self.repo, text=True).strip()
        self.git = run
        run('init', '-q', '-b', 'fix/task')
        run('config', 'user.name', 'Test')
        run('config', 'user.email', 'synthetic@example.invalid')
        (self.repo/'allowed.txt').write_text('base\n')
        run('add', '.')
        run('commit', '-qm', 'base')
        self.sha = run('rev-parse', 'HEAD')
        for key, value in {'REPO': self.repo, 'BASELINE': self.sha, 'REPOSITORY': 'example/project',
                           'ISSUE': 52, 'PR': 84, 'BRANCH': 'fix/task', 'SCOPE': ('allowed.txt',),
                           'STATE': self.root/'state', 'WORKTREES': self.root/'worktrees'}.items():
            p = patch.object(h, key, value); p.start(); self.addCleanup(p.stop)

    def test_invalid_shas_stop_before_git(self):
        for value in ['HEAD', '--help', 'abc', 'A'*40]:
            with self.subTest(value=value), patch.object(h, 'git') as call:
                with self.assertRaises(ValueError): h.validate_sha(value)
                call.assert_not_called()

    def test_baseline_must_be_full_and_ancestor(self):
        with patch.object(h, 'BASELINE', 'HEAD'):
            with self.assertRaises(ValueError): h.validate_sha(self.sha)
        self.git('checkout', '-q', '--orphan', 'unrelated')
        self.git('commit', '-qm', 'unrelated')
        other = self.git('rev-parse', 'HEAD')
        self.git('checkout', '-q', 'fix/task')
        with patch.object(h, 'BASELINE', other), patch.object(h, 'verify_remote'):
            with self.assertRaises(subprocess.CalledProcessError): h.validate_sha(self.sha)

    def test_wrong_local_branch_or_head_stops(self):
        with patch.object(h, 'BRANCH', 'fix/other'), patch.object(h, 'verify_remote') as remote:
            with self.assertRaises(ValueError): h.validate_sha(self.sha)
            remote.assert_not_called()
        (self.repo/'allowed.txt').write_text('new\n')
        self.git('commit', '-qam', 'new')
        with patch.object(h, 'verify_remote'):
            with self.assertRaises(ValueError): h.validate_sha(self.sha)

    def test_both_remote_refs_must_match(self):
        refs = f'{self.sha}\trefs/heads/fix/task\n{self.sha}\trefs/pull/84/head'
        with patch.object(h, 'git', return_value=refs): h.verify_remote(self.sha)
        for output in [refs.splitlines()[0], refs.replace(self.sha, 'b'*40, 1), '']:
            with patch.object(h, 'git', return_value=output):
                with self.assertRaises(ValueError): h.verify_remote(self.sha)

    def test_prepare_dirty_stops(self):
        (self.repo/'allowed.txt').write_text('dirty')
        with patch.object(h, 'verify_remote'):
            with self.assertRaises(ValueError): h.prepare('claude', self.sha)
        self.assertFalse(h.WORKTREES.exists())

    def test_lease_overlap_and_release(self):
        with h.lock() as fd:
            self.assertIsInstance(fd, int)
            with self.assertRaises(ValueError):
                with h.lock(): pass
        with h.lock(): pass

    def test_task_worktrees_have_distinct_identity(self):
        a = h.review_path('claude', self.sha)
        with patch.object(h, 'ISSUE', 81): b = h.review_path('claude', self.sha)
        with patch.object(h, 'BRANCH', 'fix/other'): c = h.review_path('claude', self.sha)
        with patch.object(h, 'REPOSITORY', 'other/project'): d = h.review_path('claude', self.sha)
        self.assertEqual(len({a,b,c,d,h.review_path('codex',self.sha)}),5)
        self.assertIn(self.sha,a.name)

    def test_existing_worktree_clean_exact_and_same_repo_only(self):
        with patch.object(h, 'verify_remote'):
            path = h.prepare('claude', self.sha)
            self.assertEqual(h.prepare('claude', self.sha), path)
            (path/'allowed.txt').write_text('dirty')
            with self.assertRaises(ValueError): h.prepare('claude', self.sha)
        with self.assertRaises(ValueError): h.check_existing_worktree(self.repo, self.sha)
        link=self.root/'link';link.symlink_to(path)
        with self.assertRaises(ValueError): h.check_existing_worktree(link,self.sha)
        foreign=self.root/'foreign';foreign.mkdir()
        subprocess.run(['git','init','-q',str(foreign)],check=True)
        with self.assertRaises(ValueError): h.check_existing_worktree(foreign,self.sha)

    def test_snapshot_detects_changed_dirty_other_checkout(self):
        path=self.root/'other'
        self.git('worktree','add','-q','--detach',str(path),self.sha)
        (path/'allowed.txt').write_text('old dirty')
        before=h.checkout_snapshot()
        (path/'allowed.txt').write_text('new dirty')
        self.assertNotEqual(before,h.checkout_snapshot())

    def test_changed_paths_scope_and_rename(self):
        (self.repo/'allowed.txt').rename(self.repo/'outside.txt')
        self.assertEqual(h.changed_paths(self.repo),['allowed.txt','outside.txt'])
        self.assertTrue(h.in_scope('allowed.txt'))
        self.assertFalse(h.in_scope('outside.txt'))

    def test_environment_is_allowlist(self):
        source={'PATH':'/usr/bin','HOME':'/home/user','GH_TOKEN':'secret','OPENAI_API_KEY':'secret',
                'ANTHROPIC_API_KEY':'secret','CLAUDE_CODE_OAUTH_TOKEN':'secret','SSH_AUTH_SOCK':'x',
                'DATABASE_URL':'secret','LD_PRELOAD':'x','GIT_DIR':'/evil','HTTPS_PROXY':'secret'}
        self.assertEqual(h.child_env(source),{'PATH':'/usr/bin','HOME':'/home/user','PYTHONDONTWRITEBYTECODE':'1'})
        self.assertNotIn('GIT_DIR',h.git_env(source))

    def test_codex_security_flags_unchanged(self):
        cmd=h.agent_command('codex',self.repo,'audit-fix')
        for arg in ['workspace-write','approval_policy="never"','sandbox_workspace_write.network_access=false','--ignore-user-config']:
            self.assertIn(arg,cmd)
        self.assertFalse(any('danger' in x for x in cmd))

    def test_claude_dynamic_denials_and_fail_closed_policy(self):
        template=Path(__file__).resolve().parents[1]/'claude-settings.json'
        with patch.object(h,'verify_remote'):
            path=h.prepare('claude',self.sha)
        with patch.object(h,'SETTINGS',template):
            cmd=h.agent_command('claude',path,'audit')
        settings=json.loads(cmd[cmd.index('--settings')+1])
        self.assertIn(str(self.repo),settings['sandbox']['filesystem']['denyWrite'])
        self.assertIn(str(path),settings['sandbox']['filesystem']['denyWrite'])
        self.assertIn('--restricted',cmd)
        for mutate in [lambda s:s['sandbox'].update(enabled=False),
                       lambda s:s['sandbox']['network'].update(allowLocalBinding=True),
                       lambda s:s['sandbox']['filesystem'].update(denyRead=[])]:
            settings=json.loads(template.read_text());mutate(settings)
            f=self.root/'settings.json';f.write_text(json.dumps(settings))
            with patch.object(h,'SETTINGS',f):
                with self.assertRaises(ValueError): h.agent_command('claude',self.repo,'audit-fix')

    def test_run_records_context_lease_and_out_of_scope_failure(self):
        prompt=self.root/'prompt';prompt.write_text('synthetic review')
        real_run=subprocess.run
        def child(*args,**kwargs):
            if args[0][0]=='git': return real_run(*args,**kwargs)
            self.assertTrue(kwargs['pass_fds'])
            (kwargs['cwd']/'outside.txt').write_text('wrong scope')
            return subprocess.CompletedProcess(args[0],0)
        with patch.object(h,'verify_remote'):
            path=h.prepare('codex',self.sha)
        with patch.object(h,'verify_remote'),patch.object(h,'prepare',return_value=path),patch.object(h,'agent_command',return_value=['synthetic']),patch.object(h.subprocess,'run',side_effect=child),patch('builtins.print'):
            self.assertEqual(h.run('codex',self.sha,'audit-fix',prompt),3)
        result=json.loads(next(h.STATE.glob('*/result.json')).read_text())
        self.assertEqual(result['issue'],52)
        self.assertEqual(result['baseline'],self.sha)
        self.assertIn('review edits exceed the authorized file scope',result['integrity_violations'])

    def test_final_integrity_failures_are_not_approval(self):
        prompt=self.root/'prompt';prompt.write_text('synthetic review')
        with patch.object(h,'verify_remote'):
            path=h.prepare('codex',self.sha)
        for defect in ['readonly_edit','author_head','review_head','remote_drift']:
            with self.subTest(defect=defect):
                subprocess.run(['git','checkout','-q',self.sha,'--','allowed.txt'],cwd=path,check=True)
                subprocess.run(['git','checkout','-q','--detach',self.sha],cwd=path,check=True)
                self.git('reset','-q','--hard',self.sha)
                real_run=subprocess.run
                def child(*args,**kwargs):
                    if args[0][0]=='git': return real_run(*args,**kwargs)
                    if defect=='readonly_edit': (path/'allowed.txt').write_text('edit')
                    if defect=='author_head': self.git('commit','--allow-empty','-qm','moved')
                    if defect=='review_head': real_run(['git','-c','user.name=Test','-c','user.email=test@example.invalid','commit','--allow-empty','-qm','moved'],cwd=path,check=True)
                    return subprocess.CompletedProcess(args[0],0)
                def remote(sha):
                    if defect=='remote_drift': raise ValueError('moved')
                with patch.object(h,'verify_remote',side_effect=remote),patch.object(h,'prepare',return_value=path),patch.object(h,'agent_command',return_value=['synthetic']),patch.object(h.subprocess,'run',side_effect=child),patch('builtins.print'):
                    self.assertEqual(h.run('codex',self.sha,'audit',prompt),3)

    def test_explicit_task_context_rejects_wrong_repository_and_scope(self):
        self.git('remote','add','origin','https://github.com/example/project.git')
        args=SimpleNamespace(sha=self.sha,baseline=self.sha,repository='example/project',
                             repo=self.repo,issue=52,pr=84,branch='fix/task',mode='audit-fix',
                             scope_path=['allowed.txt'],test_python=Path('/opt/ems-dev/toolchains/foundation/bin/python'))
        # Keep tests in /tmp; production code still restricts the path to /opt/ems-dev.
        with patch.object(Path,'is_relative_to',return_value=True):
            h.configure_task(args)
            self.assertEqual(h.ISSUE,52)
            for field,value in [('repository','wrong/project'),('baseline','HEAD'),('scope_path',['../secret']),('scope_path',[]),('branch','main'),('issue',0),('test_python',Path('/bin/sh'))]:
                old=getattr(args,field);setattr(args,field,value)
                with self.subTest(field=field),self.assertRaises(ValueError): h.configure_task(args)
                setattr(args,field,old)
        with self.assertRaises(ValueError): h.configure_task(args)

    def test_origin_host_is_github_or_resolved_ssh_alias(self):
        h.validate_origin_host('https://github.com/example/project.git')
        with patch.object(h.subprocess, 'check_output', return_value='hostname github.com\nuser git\n') as ssh:
            h.validate_origin_host('git@github-project:example/project.git')
            self.assertEqual(ssh.call_args.args[0], ['ssh', '-G', 'git@github-project'])
        for origin in ['https://mirror.example/example/project.git',
                       'https://github.com.evil/example/project.git',
                       'https://github.com@evil/example/project.git',
                       'file:///tmp/repo', 'git@-G:example/project.git']:
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                h.validate_origin_host(origin)
        with patch.object(h.subprocess, 'check_output', return_value='hostname mirror.example\n'):
            with self.assertRaises(ValueError):
                h.validate_origin_host('git@github-project:example/project.git')

    def test_policy_rejects_grants_unknown_keys_and_removed_denials(self):
        template=Path(__file__).resolve().parents[1]/'claude-settings.json'
        mutations = [
            lambda s:s['sandbox']['filesystem'].update(allowWrite=['~/.local/bin']),
            lambda s:s['sandbox']['filesystem'].update(allowRead=['~/.ssh']),
            lambda s:s['sandbox'].update(enableWeakerNestedSandbox=True),
            lambda s:s['sandbox']['network'].update(allowUnixSockets=['/tmp/socket']),
            lambda s:s['sandbox']['network'].update(allowedDomains=['*']),
            lambda s:s['permissions'].update(allow=['Bash(*)']),
            lambda s:s['permissions'].update(additionalDirectories=['/']),
            lambda s:s['permissions']['deny'].remove('Bash(git push *)'),
            lambda s:s.update(hooks={}),
            lambda s:s.update(mcpServers={}),
            lambda s:s['sandbox'].update(enabled=1),
        ]
        for mutate in mutations:
            settings=json.loads(template.read_text());mutate(settings)
            f=self.root/'policy.json';f.write_text(json.dumps(settings))
            with self.subTest(settings=settings), patch.object(h,'SETTINGS',f):
                with self.assertRaises(ValueError): h.agent_command('claude', self.repo, 'audit-fix')
        # Additional restrictions are safe; required entries may not be removed.
        settings=json.loads(template.read_text())
        settings['permissions']['deny'].append('Read(//extra/**)')
        settings['sandbox']['filesystem']['denyWrite'].append('/extra')
        f.write_text(json.dumps(settings))
        with patch.object(h,'SETTINGS',f):
            h.agent_command('claude', self.repo, 'audit-fix')

    def test_wrong_https_host_rejected_before_task_configuration(self):
        self.git('remote','add','origin','https://mirror.example/example/project.git')
        args=SimpleNamespace(sha=self.sha,baseline=self.sha,repository='example/project',
                             repo=self.repo,issue=52,pr=84,branch='fix/task',mode='audit-fix',
                             scope_path=['allowed.txt'],test_python=Path('/opt/ems-dev/toolchains/foundation/bin/python'))
        with patch.object(Path,'is_relative_to',return_value=True):
            with self.assertRaises(ValueError): h.configure_task(args)

    def test_followup_request_needs_no_out_of_scope_file(self):
        prompt=self.root/'prompt';prompt.write_text('Request a follow-up from the other agent.')
        with patch.object(h,'verify_remote'):
            path=h.prepare('codex',self.sha)
        real_run=subprocess.run
        def child(*args, **kwargs):
            if args[0][0]=='git': return real_run(*args,**kwargs)
            instructions=kwargs['input']
            # Reproduce the old instruction's conflict: a compliant child writes
            # its requested handoff file, which then invalidates the scoped job.
            if 'as HANDOFF.json in this worktree' in instructions:
                (kwargs['cwd']/'HANDOFF.json').write_text('{"target_agent":"claude"}')
            else:
                self.assertIn('handoff in the final response',instructions)
            return subprocess.CompletedProcess(args[0],0)
        with patch.object(h,'verify_remote'),patch.object(h,'prepare',return_value=path),patch.object(h,'agent_command',return_value=['synthetic']),patch.object(h.subprocess,'run',side_effect=child),patch('builtins.print'):
            self.assertEqual(h.run('codex',self.sha,'audit-fix',prompt),0)
        result=json.loads(next(h.STATE.glob('*/result.json')).read_text())
        self.assertEqual(result['changed_paths'],[])
        self.assertEqual(result['integrity_violations'],[])

    def test_invalid_prompt_never_creates_job(self):
        with patch.object(h,'lock') as lock:
            with self.assertRaises(OSError): h.run('claude',self.sha,'audit',self.root/'missing')
            f=self.root/'large';f.write_text('x'*100001)
            with self.assertRaises(ValueError): h.run('claude',self.sha,'audit',f)
            lock.assert_not_called()


if __name__=='__main__': unittest.main()
