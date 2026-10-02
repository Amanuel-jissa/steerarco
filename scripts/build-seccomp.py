#!/usr/bin/env python3
"""Narrow the vendored Docker deny-by-default profile for store processes."""
import copy
import json
from pathlib import Path
root = Path(__file__).resolve().parents[1] / 'deploy' / 'seccomp'
base = json.loads((root / 'docker-default.json').read_text())
mutation = {'chmod','fchmod','fchmodat','fchmodat2','chown','chown32','fchown','fchown32','fchownat','lchown','lchown32','rename','renameat','renameat2','truncate','truncate64','ftruncate','ftruncate64','link','linkat','symlink','symlinkat','mknod','mknodat'}
for kind in ['writer','janitor']:
    profile = copy.deepcopy(base)
    blocked = mutation | ({'unlink','unlinkat','rmdir'} if kind == 'writer' else {'mkdir','mkdirat','creat','openat2','fallocate','io_setup','io_submit','io_uring_setup','pwrite64','pwritev','pwritev2'})
    rules=[]
    for rule in profile['syscalls']:
        rule['names'] = [name for name in rule['names'] if name not in blocked]
        if rule['names']: rules.append(rule)
    # runc itself opens a write-only startup FIFO before exec. The janitor's
    # additional write-open filter is therefore stacked by janitor_sandbox.py
    # after interpreter startup, before any janitor work or credentials are read.
    profile['syscalls']=rules
    (root / f'{kind}.json').write_text(json.dumps(profile,indent=2)+'\n')
