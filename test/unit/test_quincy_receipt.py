"""Exercise receipt rejection without contacting GitHub or a registry."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = 'ghcr.io/canonical/ceph@sha256:' + '32442c4197931ddf4336c572632d33657c4ee5d18ed5a38240cd8db68ac1da2c'
TAG = 'rock/quincy/17.2.9/amd64/20261212T093654718Z'
SHA = '0bce2a5de7d085404891bf71e81dd247e32b48c1'


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.assets = {name: name.encode() for name in
                       ('kubectl.txt', 'packages.tsv', 'sbom.spdx.json')}
        self.release = {'tagName': TAG, 'isDraft': False, 'isPrerelease': True,
                        'targetCommitish': SHA,
                        'body': f'Image revision: `ghcr.io/canonical/ceph:17.2.9-amd64-20261212T093654718Z`\nPull by digest: `{IMAGE}`\nactions/runs/48958125113/attempts/1',
                        'assets': [{'name': n, 'state': 'uploaded', 'digest': 'sha256:' + hashlib.sha256(v).hexdigest()} for n, v in self.assets.items()]}
        self.run = {'status': 'completed', 'conclusion': 'success', 'event': 'push',
                    'head_sha': SHA, 'head_branch': 'stable/quincy',
                    'path': '.github/workflows/publish_edge.yaml', 'run_attempt': 1}
        self.jobs = {'jobs': [{'name': n, 'status': 'completed', 'conclusion': 'success'} for n in
                              ('Stage and qualify a permanent Quincy revision', 'admit', 'publish_receipt')]}
        gh = self.bin / 'gh'
        gh.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
root = pathlib.Path(os.environ['FIXTURES'])
a = sys.argv[1:]
if a[:2] == ['release', 'view']: print((root/'release.json').read_text())
elif a[0] == 'api': print((root/('jobs.json' if '/jobs?' in a[1] else 'run.json')).read_text())
elif a[:2] == ['run', 'view']:
    d = 'sha256:32442c4197931ddf4336c572632d33657c4ee5d18ed5a38240cd8db68ac1da2c'
    print('Inventory the tested image DIGEST: ' + d)
    print('Prepare inventory release DIGEST: ' + d)
elif a[1] == 'download':
    dst = pathlib.Path(a[a.index('--dir') + 1]); dst.mkdir(parents=True, exist_ok=True)
    src = root/('release' if a[0] == 'release' else 'artifact')
    for f in src.iterdir(): (dst/f.name).write_bytes(f.read_bytes())
else: sys.exit(2)
''')
        gh.chmod(0o755)
        # The script's registry check is separately unit-tested by test_rook_smoke.
        python = self.bin / 'python3'
        python.write_text('#!/bin/sh\nprintf "17.2.9\\n"\n')
        python.chmod(0o755)
        # gh's env-based interpreter must not resolve to the stub.
        gh.write_text(gh.read_text().replace('#!/usr/bin/env python3', '#!/usr/bin/python3'))

    def execute(self):
        for name, value in [('release', self.release), ('run', self.run), ('jobs', self.jobs)]:
            (self.root / f'{name}.json').write_text(json.dumps(value))
        for directory in ('release', 'artifact'):
            path = self.root / directory
            path.mkdir(exist_ok=True)
            for name, value in self.assets.items():
                (path / name).write_bytes(value if directory == 'release' else
                                           getattr(self, 'artifact_' + name.replace('.', '_'), value))
        env = dict(os.environ, FIXTURES=str(self.root), PATH=str(self.bin) + ':' + os.environ['PATH'])
        return subprocess.run(['bash', 'scripts/verify-quincy-receipt', str(self.root / 'out')],
                              cwd=ROOT, env=env, capture_output=True, text=True)

    def test_valid_receipt_passes(self):
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'out/image').read_text().strip(), IMAGE)

    def test_bad_run_or_receipt_fails(self):
        self.run['conclusion'] = 'failure'
        self.assertNotEqual(self.execute().returncode, 0)
        self.run['conclusion'] = 'success'
        self.release['body'] = self.release['body'].replace(IMAGE, IMAGE[:-1] + '0')
        self.assertNotEqual(self.execute().returncode, 0)

    def test_changed_inventory_fails(self):
        self.artifact_packages_tsv = b'changed'
        self.assertNotEqual(self.execute().returncode, 0)


if __name__ == '__main__':
    unittest.main()
