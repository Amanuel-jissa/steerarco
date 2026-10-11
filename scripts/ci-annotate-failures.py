#!/usr/bin/env python3
"""Turn failed acceptance evidence into GitHub Actions error annotations.

Run logs and artifacts are not always reachable by the people (or tools)
reviewing a pull request. Annotations are shown directly on the run and the PR,
so a failure can be diagnosed without downloading evidence. Output contains test
names, assertion text and log tails only; the acceptance suites never log
credentials, and nothing here reads environment secrets.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 3000  # Characters per annotation; GitHub truncates long messages anyway.
MAX_ANNOTATIONS = 9  # GitHub shows at most 10 error annotations per step.


def escape(value: str) -> str:
    return value.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')


def annotate(title: str, message: str) -> None:
    message = message.strip() or '(no output captured)'
    if len(message) > LIMIT:
        message = '...' + message[-LIMIT:]
    print('::error title=' + escape(title).replace(',', '%2C').replace(':', '%3A') + '::' + escape(message))


def junit_failures(path: Path) -> list[tuple[str, str]]:
    found = []
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return found
    for case in root.iter('testcase'):
        for kind in ('failure', 'error'):
            item = case.find(kind)
            if item is not None:
                name = case.attrib.get('classname', '') + '::' + case.attrib.get('name', '')
                found.append((name, (item.attrib.get('message', '') + '\n' + (item.text or ''))[-LIMIT:]))
    return found


def browser_failures(path: Path) -> list[tuple[str, str]]:
    found = []
    try:
        report = json.loads(path.read_text())
    except (OSError, ValueError):
        return found

    def walk(suite):
        for spec in suite.get('specs', []):
            for test in spec.get('tests', []):
                for result in test.get('results', []):
                    if result.get('status') not in ('passed', 'skipped'):
                        error = result.get('error') or {}
                        found.append((spec.get('title', 'browser test'), error.get('message', result.get('status', ''))))
        for child in suite.get('suites', []):
            walk(child)
    for suite in report.get('suites', []):
        walk(suite)
    return found


def main(argv: list[str]) -> int:
    evidence = Path(argv[1]) if len(argv) > 1 else ROOT / 'docs/evidence/phase1-run'
    emitted = 0
    try:
        results = json.loads((evidence / 'results.json').read_text())
    except (OSError, ValueError):
        annotate('Acceptance evidence missing', 'No results.json under ' + str(evidence))
        return 0
    for step in results.get('steps', []):
        if step.get('status') != 'FAIL' or emitted >= MAX_ANNOTATIONS:
            continue
        details = []
        if step['name'] == 'implementation-unit':
            details = junit_failures(evidence / 'unit.xml')
        elif step['name'] == 'implementation-integration':
            details = junit_failures(evidence / 'integration.xml')
        elif step['name'] == 'browser-workflow':
            details = browser_failures(ROOT / 'reports/browser-results.json')
        for name, message in details:
            if emitted >= MAX_ANNOTATIONS:
                break
            annotate(step['name'] + ': ' + name, message)
            emitted += 1
        if not details:
            try:
                tail = (evidence / step.get('trace', '')).read_text(errors='replace').splitlines()[-60:]
            except OSError:
                tail = []
            annotate(step['name'] + ' failed', '\n'.join(tail))
            emitted += 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
