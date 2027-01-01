"""Synthetic GUI + real local MCP/CLI integration. No user window, model or input."""
from __future__ import annotations
import os,secrets,sys,subprocess,json,time
from pathlib import Path
from unittest.mock import patch
os.environ['GEVLIVE_SYNTHETIC_NAMESPACE']=secrets.token_hex(12)
import app as main
import actions as act
import uia_lookup as uia
import gevlive_wire as wire

ROOT=Path(__file__).resolve().parent
def cli(*args):
    p=subprocess.run([sys.executable,'-B',str(ROOT/'gevlive_cli.py'),*args],capture_output=True,timeout=8)
    assert not p.stderr
    result=json.loads(p.stdout)
    assert p.returncode==(0 if result.get('ok') else 2)
    return result
def rpc(name,args):
    qs=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'synthetic-qa','version':'1'}}},
        {'jsonrpc':'2.0','method':'notifications/initialized','params':{}},
        {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':name,'arguments':args}}]
    data=b''.join((json.dumps(s)+'\n').encode() for s in qs)
    p=subprocess.run([sys.executable,'-B',str(ROOT/'gevlive_mcp.py')],input=data,capture_output=True,timeout=8)
    assert p.returncode==0 and not p.stderr
    return json.loads(json.loads(p.stdout.splitlines()[-1])['result']['content'][0]['text'])
def until(root,predicate,timeout=6):
    end=time.monotonic()+timeout
    while not predicate() and time.monotonic()<end:root.update();time.sleep(.015)
    assert predicate(),'Synthetic GUI timeout'
def run():
    from tkinter import Tk
    root=Tk();root.withdraw();ui=main.GevLive(root)
    target=act.Target(100,555,'Synthetic target',(40,70,240,170))
    controls=[{'id':'c1','label':'Save','kind':'button','bbox':[.1,.15,.45,.75]}]
    try:
        assert not cli('map')['ok'] and ui.mcp_bridge is None
        with patch.object(act,'target_info',return_value=target),patch.object(act,'windows',side_effect=AssertionError('No real windows')), \
                patch.object(act,'execute_point',side_effect=AssertionError('No real input')), \
                patch.object(uia,'scan',return_value={'controls':controls,'truncated':False}), \
                patch.object(main.messagebox,'askokcancel',return_value=True),patch.object(main.messagebox,'askyesno',return_value=True), \
                patch.object(main.ai,'suggest',side_effect=AssertionError('No model call')) as vision, \
                patch.object(main.ai,'suggest_semantic',side_effect=AssertionError('No model call')) as semantic:
            ui.start();assert ui.stream.source=='demo';until(root,lambda:ui.frame is not None)
            # Fake HWND and map inject only synthetic values; UI bridge itself is real.
            ui.target=target;ui.semantic.set(True);ui.switch_semantics()
            until(root,lambda:ui.map_controls==controls)
            assert not cli('map')['ok'],'Map leaked before explicit MCP consent'
            ui.mcp_enabled.set(True);ui.switch_mcp()
            assert ui.mcp_bridge and ui.mcp_enabled.get()
            current=rpc('gevlive_read_map',{})
            assert current['ok'] and current['controls']==controls
            assert not rpc('gevlive_propose',{'generation':'old','id':'c1'})['ok']
            # CLI sends one valid proposal. GUI will hold a marker, not system input.
            sent=cli('propose','--generation',current['generation'],'--id','c1')
            assert sent['ok'] and sent['executed'] is False
            ui.check_mcp()
            assert ui.prop and ui.prop['action']=='point' and ui.prop['_map_revision']==ui.map_rev
            assert ui.plan_target==target and not ui.armed.get() and ui.arm_key is None
            assert not vision.called and not semantic.called
            ui.semantic.set(False);ui.switch_semantics()
            assert not ui.mcp_enabled.get() and ui.mcp_bridge is None and not ui.map_controls and ui.prop is None
            assert not rpc('gevlive_read_map',{})['ok']
            try:wire.get_ticket()
            except OSError:pass
            else:raise AssertionError('MCP ticket still available')
            ui.target=None;ui.stop()
        print('PASS: real GUI -> named pipe -> MCP map / CLI proposal -> local marker; no model or input; permission revocation')
    finally:ui.close()
if __name__=='__main__':run()
