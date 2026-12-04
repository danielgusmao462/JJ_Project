"""Verifica o deploy com Docker simulado, sem acessar containers ou dados reais."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('deploy-local.sh')


class DeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        docker = root / 'docker'
        docker.write_text('''#!/bin/bash
printf '%s\\n' "$*" >> "$CALL_LOG"
if [[ "${FAIL_PULL:-}" == 1 && "$1" == pull ]]; then exit 1; fi
''')
        docker.chmod(0o755)
        env_file = root / 'app.env'
        env_file.write_text('LLM_API_KEY=\n')
        self.log = root / 'calls'
        self.env = {
            **os.environ, 'PATH': str(root) + ':' + os.environ['PATH'],
            'CALL_LOG': str(self.log), 'DEPLOY_ENV_FILE': str(env_file),
            'DEPLOY_PROJECT_NAME': 'existing-project',
            'DEPLOY_IMAGE': 'ghcr.io/example/app@sha256:' + 'a' * 64,
        }

    def run_deploy(self):
        return subprocess.run(['bash', str(SCRIPT)], env=self.env, capture_output=True)

    def test_pull_precedes_update_and_preserves_project(self):
        self.assertEqual(self.run_deploy().returncode, 0)
        calls = self.log.read_text().splitlines()
        self.assertIn('config --quiet', calls[0])
        self.assertEqual(calls[1], 'pull ' + self.env['DEPLOY_IMAGE'])
        self.assertIn('--project-name existing-project', calls[3])
        self.assertIn('up --detach --no-build --pull never --wait', calls[3])
        self.assertFalse(any('down' in call or 'prune' in call for call in calls))

    def test_failed_pull_never_updates_service(self):
        self.env['FAIL_PULL'] = '1'
        self.assertNotEqual(self.run_deploy().returncode, 0)
        self.assertEqual(len(self.log.read_text().splitlines()), 2)

    def test_missing_env_file_fails_before_docker(self):
        self.env['DEPLOY_ENV_FILE'] = '/missing/app.env'
        self.assertNotEqual(self.run_deploy().returncode, 0)
        self.assertFalse(self.log.exists())

    def test_invalid_project_fails_before_docker(self):
        self.env['DEPLOY_PROJECT_NAME'] = 'invalid project'
        self.assertNotEqual(self.run_deploy().returncode, 0)
        self.assertFalse(self.log.exists())


if __name__ == '__main__':
    unittest.main()
