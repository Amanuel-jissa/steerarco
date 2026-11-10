"""Supervise the three local simulator processes; stop all children on exit."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--directory',type=Path,required=True);args=parser.parse_args()
    directory=args.directory.resolve()
    from .restore import require_unfenced
    require_unfenced(directory)
    manifest=json.loads((directory/'manifest.json').read_text())
    if manifest.get('profile')!='SIMULATOR': raise SystemExit('SIMULATOR profile required')
    children=[];stopping=False
    def stop(*_):
        nonlocal stopping
        stopping=True
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    try:
        for role in ('broker','api','authority'):
            children.append(subprocess.Popen([sys.executable,'-m','steerarco.evaluation.server','--config',str(directory/(role+'.json'))]))
        print('SIMULATOR operator: '+manifest['operator_url']+'; agent API: '+manifest['agent_url'],flush=True)
        print('Synthetic credentials: '+manifest['credentials_file']+'; Ctrl-C stops every child.',flush=True)
        while not stopping:
            if any(p.poll() is not None for p in children): raise RuntimeError('A service exited; all services are being stopped')
            time.sleep(.2)
    finally:
        for child in children:
            if child.poll() is None: child.terminate()
        for child in children:
            try: child.wait(timeout=10)
            except subprocess.TimeoutExpired: child.kill();child.wait(timeout=5)


if __name__=='__main__':main()
