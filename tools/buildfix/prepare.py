#!/usr/bin/env python3
"""Restore reviewed build fixes at locked submodule commits, without overwriting conflicts."""
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def prepare(root=ROOT):
    plans = []
    for name, entry in json.loads((HERE / 'submodules.json').read_text()).items():
        repo = root / name
        head = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
        if head != entry['base']:
            raise RuntimeError('Unexpected submodule HEAD: ' + name)
        patch = HERE / entry['patch']
        if hashlib.sha256(patch.read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('Patch hash mismatch: ' + name)
        # --index checks both contents and executable modes, including mode-only patches.
        # Use a temporary index, never the user's staging area.
        import tempfile
        import os
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'))
            subprocess.run(['git', '-C', str(repo), 'read-tree', 'HEAD'], env=env, check=True)
            # Compare current tracked files to the complete expected patched tree.
            subprocess.run(['git', '-C', str(repo), 'apply', '--cached', str(patch)], env=env, check=True)
            names = subprocess.check_output(['git', '-C', str(repo), 'diff', '--cached', '--name-only', '-z', 'HEAD'], env=env).split(b'\0')
            matches = True
            for raw in filter(None, names):
                name_in_repo = raw.decode()
                line = subprocess.check_output(['git', '-C', str(repo), 'ls-files', '--stage', '--', name_in_repo], env=env, text=True)
                mode, obj = line.split()[:2]
                path = repo / name_in_repo
                actual = subprocess.check_output(['git', '-C', str(repo), 'hash-object', str(path)], text=True).strip()
                actual_mode = '100755' if path.stat().st_mode & 0o111 else '100644'
                matches &= actual == obj and actual_mode == mode
            if matches:
                print('Already restored:', repo.relative_to(root))
                continue
        subprocess.run(['git', '-C', str(repo), 'apply', '--check', str(patch)], check=True)
        plans.append((repo, patch))
    for repo, patch in plans:
        subprocess.run(['git', '-C', str(repo), 'apply', str(patch)], check=True)
        print('Restored:', repo.relative_to(root))


if __name__ == '__main__':
    prepare()
