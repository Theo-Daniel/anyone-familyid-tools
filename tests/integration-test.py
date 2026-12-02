#!/usr/bin/env python3
"""Fixture-only integration checks. No live Anon or systemd commands are used."""
import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.geteuid() == 0, 'Run with sudo to test file ownership')
class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='familyid-fixture-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.root.chmod(0o755)
        self.log = self.root / 'actions.log'
        self.log.touch()
        self.key = self.root / 'Example.secret_family_key'
        self.key.write_bytes(b'fixture only - not a real Anon key')
        self.key.chmod(0o600)
        self.public = self.root / 'Example.public_family_id'
        self.family_id = base64.b64encode(bytes(range(32))).decode().rstrip('=')
        self.public.write_text(self.family_id + '\n')
        self.original = 'Nickname Fixture\nMyFamily $' + 'A' * 40 + '\n'
        self.script = self.root / 'configure-family.sh'
        source = (REPO / self.script.name).read_text()
        # Rewrite the paths in a temporary COPY only; never use live paths.
        for old, new in {
            'CONFIG_ROOT=/etc/anon': f'CONFIG_ROOT={self.root}/etc',
            'DATA_ROOT=/var/lib': f'DATA_ROOT={self.root}/data',
            'BACKUP_ROOT=/var/backups/anon-familyid': f'BACKUP_ROOT={self.root}/backups',
            '/proc/$PID/': f'{self.root}/proc/$PID/',
        }.items():
            assert old in source
            source = source.replace(old, new)
        self.script.write_text(source)
        self.script.chmod(0o700)
        shutil.copy2(REPO / 'apply-family-config.sh', self.root)
        bindir = self.root / 'bin'
        bindir.mkdir()
        self.mock_bin = bindir / 'anon'
        self.mock_bin.write_text('''#!/bin/bash
case "$1" in
 --list-anonrc-options) echo FamilyId; exit 0 ;;
esac
if [[ ${FAIL_VALIDATION:-0} == 1 ]]; then exit 1; fi
[[ $* == *--verify-config* ]]
''')
        (bindir / 'systemctl').write_text('''#!/bin/bash
set -eu
printf '%s\\n' "$*" >> "$FIXTURE_LOG"
case "$1" in
 is-active) exit 0 ;;
 show)
   case "$2" in
     anon@default.service) echo 100 ;;
     anon@relay2.service) echo 102 ;;
     *) exit 1 ;;
   esac ;;
 restart) [[ "$2" != "${FAIL_RESTART:-}" ]] ;;
 stop) [[ "$2" != "${FAIL_STOP:-}" ]] ;;
 start) [[ "$2" != "${FAIL_START:-}" ]] ;;
 *) exit 1 ;;
esac
''')
        (bindir / 'ps').write_text('#!/bin/bash\necho nobody nogroup\n')
        for f in bindir.iterdir():
            f.chmod(0o755)
        self.env = dict(os.environ, PATH=str(bindir) + ':' + os.environ['PATH'], FIXTURE_LOG=str(self.log))
        self.paths = {}
        for name, pid in [('default', 100), ('relay2', 102)]:
            cfg = self.root / 'etc' / ('anonrc' if name == 'default' else f'instances/{name}/anonrc')
            data = self.root / 'data' / ('anon' if name == 'default' else f'anon-instances/{name}')
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(self.original)
            cfg.chmod(0o600)
            keydir = data / 'keys'
            keydir.mkdir(parents=True)
            for path in (data, keydir):
                shutil.chown(path, user='nobody', group='nogroup')
                path.chmod(0o700)
            defaults = cfg.with_suffix('.defaults')
            defaults.write_text(f'DataDirectory {data}\nUser nobody\n')
            proc = self.root / 'proc' / str(pid)
            proc.mkdir(parents=True)
            (proc / 'exe').symlink_to(self.mock_bin)
            (proc / 'cmdline').write_bytes(b'\0'.join(map(os.fsencode, [self.mock_bin, '--defaults-anonrc', defaults, '-f', cfg])) + b'\0')
            self.paths[name] = (cfg, keydir / self.key.name)

    def run_tool(self, mode, *instances, **env):
        proc = subprocess.run([str(self.script), mode, str(self.key), str(self.public), *instances], env=dict(self.env, **env), capture_output=True, text=True)
        return proc

    def assert_clean(self, name):
        cfg, key = self.paths[name]
        self.assertEqual(cfg.read_text(), self.original)
        self.assertFalse(key.exists())

    def assert_configured(self, name):
        cfg, key = self.paths[name]
        self.assertEqual(cfg.read_text(), self.original + '\nFamilyId ' + self.family_id + '\n')
        self.assertEqual(key.read_bytes(), self.key.read_bytes())
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(key.owner(), 'nobody')

    def restarts(self):
        return [x for x in self.log.read_text().splitlines() if x.startswith('restart ')]

    def test_dry_run(self):
        p = self.run_tool('--dry-run', 'default', 'relay2')
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assert_clean('default'); self.assert_clean('relay2')
        self.assertEqual(self.restarts(), [])

    def test_apply_and_repeat(self):
        for _ in range(2):
            p = self.run_tool('--apply', 'default', 'relay2')
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assert_configured('default'); self.assert_configured('relay2')
        self.assertEqual(self.restarts(), ['restart anon@default.service', 'restart anon@relay2.service'])

    def test_validation_failure(self):
        p = self.run_tool('--apply', 'default', 'relay2', FAIL_VALIDATION='1')
        self.assertNotEqual(p.returncode, 0)
        self.assert_clean('default'); self.assert_clean('relay2')
        self.assertEqual(self.restarts(), [])

    def test_restart_failure(self):
        p = self.run_tool('--apply', 'default', 'relay2', FAIL_RESTART='anon@default.service')
        self.assertNotEqual(p.returncode, 0)
        self.assert_clean('default'); self.assert_clean('relay2')
        self.assertEqual(self.restarts(), ['restart anon@default.service'])
        self.assertIn('start anon@default.service', self.log.read_text().splitlines())

    def test_stop_failure(self):
        p = self.run_tool('--apply', 'default', 'relay2', FAIL_RESTART='anon@default.service', FAIL_STOP='anon@default.service')
        self.assertNotEqual(p.returncode, 0)
        self.assert_configured('default'); self.assert_clean('relay2')
        self.assertIn('no automatic rollback performed', p.stderr)

    def test_custom_config_skipped(self):
        cfg, key = self.paths['default']
        cfg.write_text(self.original + 'FamilyKeyDirectory /custom\n')
        p = self.run_tool('--apply', 'default')
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertFalse(key.exists())
        self.assertEqual(self.restarts(), [])

    def test_case_insensitive_existing_id(self):
        cfg, key = self.paths['default']
        cfg.write_text(self.original + 'familyid ' + self.family_id + '\n')
        p = self.run_tool('--apply', 'default')
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertFalse(key.exists())
        self.assertEqual(self.restarts(), [])

if __name__ == '__main__':
    unittest.main(verbosity=2)
