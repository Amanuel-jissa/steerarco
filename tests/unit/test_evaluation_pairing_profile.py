"""Packaged client profile selection is routing, never a grant of authority."""
import json
import subprocess
import sys
from uuid import uuid4

import pytest

from steerarco.enrollment import Enrollment


@pytest.mark.parametrize('profile,evaluation', [(None,False), ('evaluation-v2',True)])
def test_installed_zipapp_selects_the_redeemed_profile_without_extra_flags(tmp_path, profile, evaluation):
    artifact=tmp_path/'agent.pyz'; artifact.write_bytes(Enrollment(None).artifact_bytes())
    credential=tmp_path/'agent.json'
    record={'server_url':'http://127.0.0.1:8900','token':'synthetic-not-used'}
    if profile: record['api_profile']=profile
    credential.write_text(json.dumps(record));credential.chmod(0o600)
    result=subprocess.run([sys.executable,str(artifact),'mcp','--credential-file',str(credential)],
        input=json.dumps({'jsonrpc':'2.0','id':1,'method':'tools/list'})+'\n',capture_output=True,text=True,timeout=15,check=True)
    names={t['name'] for t in json.loads(result.stdout)['result']['tools']}
    assert ('steerarco_propose' in names) is evaluation
    assert ('steerarco_propose_task' in names) is not evaluation
    assert not names.intersection({'approve','publish','steerarco_publish','steerarco_approve'})


@pytest.mark.parametrize('profile,extra', [('unknown', []), ('evaluation-v2',['--root',str(uuid4())])])
def test_invalid_profile_or_legacy_root_binding_cannot_silently_select_other_tools(tmp_path, profile, extra):
    credential=tmp_path/'agent.json'
    credential.write_text(json.dumps({'server_url':'http://127.0.0.1:8900','token':'synthetic-not-used','api_profile':profile}));credential.chmod(0o600)
    result=subprocess.run([sys.executable,'-m','steerarco.agents.mcp','--credential-file',str(credential),*extra],
                          input='',capture_output=True,text=True,timeout=15)
    assert result.returncode==1 and 'INVALID_MCP_CONFIGURATION' in result.stderr
