"""End-to-end stdio + CLI using synthetic RAM-only isolated session, zero screen/input."""
import json,os,secrets,subprocess,sys,threading,time
from pathlib import Path
os.environ['GEVLIVE_SYNTHETIC_NAMESPACE']=secrets.token_hex(12)
from mcp_bridge import GuiBridge
import gevlive_wire as wire
ROOT=Path(__file__).resolve().parent
P=[sys.executable,'-B']
if len(sys.argv)==3 and sys.argv[1]=='--portable':
    PORTABLE=Path(sys.argv[2]).resolve(strict=True)
    if PORTABLE.is_dir() or PORTABLE.suffix.lower()!='.exe':
        raise SystemExit('Expected path to the portable executable')
    CLI=[str(PORTABLE),'--cli'];MCP=[str(PORTABLE),'--mcp']
elif len(sys.argv)==1:
    CLI=[*P,str(ROOT/'gevlive_cli.py')];MCP=[*P,str(ROOT/'gevlive_mcp.py')]
else:
    raise SystemExit('Usage: qa_mcp.py [--portable path-to-GevLive.exe]')
# Deliberately execute from a different working directory; CLI/MCP must not
# find modules/assets via current directory.
TEST_CWD=ROOT.parent
def start(cmd,**kw):
    env=os.environ.copy()
    if len(sys.argv)>1:
        # Do not rely on installed Python or any user-site tool in PATH.
        env.pop('PYTHONHOME',None);env.pop('PYTHONPATH',None);env.pop('PYTHONSTARTUP',None)
        base=Path(os.environ['SystemRoot'])
        env['PATH']=os.pathsep.join([str(base/'System32'),str(base)])
    return subprocess.run(cmd,cwd=TEST_CWD,env=env,capture_output=True,timeout=20,**kw)

def cli(*args):
    p=start([*CLI,*args])
    x=json.loads(p.stdout)
    assert p.returncode==(0 if x.get('ok') else 2) and not p.stderr,(p.returncode,p.stderr)
    return x
def rpc(*reqs):
    data=b''.join((json.dumps(s,separators=(',',':'))+'\n').encode() for s in reqs)
    p=start(MCP,input=data)
    assert p.returncode==0 and not p.stderr,(p.returncode,p.stderr)
    return [json.loads(s) for s in p.stdout.splitlines()]
def q(i,method,params=None):
    v={'jsonrpc':'2.0','method':method,'params':params or {}}
    if i is not None:v['id']=i
    return v
def mcall(name,arguments):
    return json.loads(rpc(q(1,'initialize',{'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'qa','version':'1'}}),
        q(None,'notifications/initialized'),q(2,'tools/call',{'name':name,'arguments':arguments}))[-1]['result']['content'][0]['text'])
fresh=GuiBridge()
def run():
    a=[{'id':'c1','label':'Save','kind':'button','bbox':[.2,.3,.5,.6],'value':'PRIVATE_SENTINEL'},
       {'id':'c2','label':'PRIVATE_SENTINEL','kind':'button','bbox':[.1,.2,.3,.5]}]
    assert not cli('map')['ok']
    init=q(1,'initialize',{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'qa','version':'1'}})
    res=rpc(init,q(None,'notifications/initialized'),q(2,'tools/list'),q(3,'ping'))
    assert res[0]['result']['protocolVersion']=='2025-06-18' and len(res[1]['result']['tools'])==6 and res[2]['result']=={}
    assert not mcall('gevlive_read_map',{})['ok']
    fresh.enable()
    other=GuiBridge()
    try:
        other.enable()
    except OSError:pass
    else:other.disable();raise AssertionError('Duplicate session allowed')
    assert not cli('map')['ok']
    fresh.publish(a,9)
    from unittest.mock import patch
    from gevlive_schema import client_result
    ticket=wire.get_ticket()
    with patch.object(wire,'get_ticket',return_value={**ticket,'token':'0'*64}):
        assert wire.request('map',{})=={'ok':False,'error':'Not authorized'}
    assert 'PRIVATE_SENTINEL' not in json.dumps(client_result({'ok':True,'generation':'1'*16,'controls':a,'url':'PRIVATE_SENTINEL'},'map'))
    clean=cli('map');assert clean.get('ok'),clean
    g=clean['generation']
    assert len(clean['controls'])==1 and 'PRIVATE_SENTINEL' not in json.dumps(clean)
    assert not mcall('gevlive_propose',{'generation':g,'id':'c20'})['ok'];fresh.publish(a,9)
    assert not mcall('gevlive_propose',{'generation':g,'id':'c1','x':1})['ok'];fresh.publish(a,9)
    assert cli('propose','--generation',g,'--id','c1')['executed'] is False
    assert fresh.take_proposal()==('c1',9) and fresh.take_proposal() is None
    fresh.publish(a,9); assert mcall('gevlive_read_map',{})==clean
    assert cli('watch','--after-generation',g,'--timeout','1')['changed'] is False
    t=threading.Timer(.7,lambda:fresh.publish([dict(a[0],bbox=[0.,0.,.2,.2])],10));t.start()
    changed=mcall('gevlive_wait_for_change',{'generation':g,'timeout':5});t.join()
    assert changed.get('ok') and changed['generation']!=g and changed['controls'][0]['bbox']==[0.,0.,.2,.2],changed
    assert not cli('propose','--generation',g,'--id','c1')['ok']
    fresh.publish([dict(a[0],bbox=[0.,0.,.2,.2])],10)
    g=changed['generation'];assert mcall('gevlive_propose',{'generation':g,'id':'c1'})['executed'] is False
    assert fresh.take_proposal()==('c1',10)
    from unittest.mock import patch
    with patch.object(fresh,'updated',time.monotonic()-30):
        assert not cli('map')['ok']
    fresh.clear();assert fresh.take_proposal() is None and not cli('map')['ok']
    run_v2(a)
    fresh.publish(a,10);g=cli('map')['generation']
    t=threading.Timer(.7,fresh.disable);t.start()
    stopped=cli('watch','--after-generation',g,'--timeout','5');t.join()
    assert not stopped['ok'] and not mcall('gevlive_read_map',{})['ok']
    try:wire.get_ticket()
    except OSError:pass
    else:raise AssertionError('Ticket lingered after stop')
    print('Launcher: '+('portable executable' if len(sys.argv)>1 else 'source scripts')+'; different cwd.')
    print('PASS: MCP stdio initialize/list/tools; CLI map/propose/watch; verified filter, stale/unknown, timeout, change, revocation; mock controls only, no input.')

def synthetic_worker(take,handler,wait=7):
    # This *never* talks to a real UI. It substitutes a trusted/denied target and
    # deterministic result, proving the wire/consent/state-machine restrictions.
    deadline=time.monotonic()+wait
    while time.monotonic()<deadline:
        r=take()
        if r:
            handler(r);return
        time.sleep(.02)
def in_worker(take,handler,call):
    errors=[]
    def work():
        try:synthetic_worker(take,handler)
        except Exception as e:errors.append(e)
    t=threading.Thread(target=work,daemon=True);t.start()
    try:result=call()
    finally:t.join(8)
    if errors:raise errors[0]
    return result
def run_v2(a):
    from unittest.mock import patch
    from calculator_contract import normalize_expression
    assert cli('state')['mode']=='review'
    assert not cli('calculate','2+3')['ok']
    assert not mcall('gevlive_calculate',{'expression':'2+3'})['ok']
    assert not cli('invoke','--id','c1','--generation','1'*16)['ok']
    assert not mcall('gevlive_calculate',{'expression':'2+3','hwnd':123})['ok']
    for expr in ('2+2;whoami','a+b','3.2+8','1+2\n','1 + 2','1++2','1=2','123456789+2','1+2+3+4+5+6+7','１+２','0/0=;','1+2==','1' * 49):
        try:normalize_expression(expr)
        except ValueError:pass
        else:raise AssertionError('Invalid expression was accepted')
    # GUI grant (mock only). Calculator permission independent of sparse map.
    fresh.enable_calculator();assert cli('state')['mode']=='calculator'
    fresh.clear();assert not cli('map')['ok']
    assert not cli('calculate','echo')['ok']
    def calc_ok(req):
        assert req['expression']=='2*3=' and fresh.calculation_active(req['id'])
        fresh.complete_calculation(req['id'],result='6')
    result=in_worker(fresh.take_calculation,calc_ok,lambda:cli('calculate','2×3'))
    assert result=={'ok':True,'status':'calculator_completed','result':'6'},result
    def target_rejected(req):
        # The real GUI's selected-HWND authorization must be checked independently.
        fresh.complete_calculation(req['id'],error=True)
    out=in_worker(fresh.take_calculation,target_rejected,lambda:mcall('gevlive_calculate',{'expression':'1+1'}))
    assert not out['ok']
    out=in_worker(fresh.take_calculation,lambda r:fresh.complete_calculation(r['id'],result='private document content'),
                  lambda:cli('calculate','1+2'))
    assert not out['ok'] and 'private' not in json.dumps(out)
    def revoked(r):
        fresh.disable_calculator()
        assert not fresh.calculation_active(r['id'])
        fresh.complete_calculation(r['id'],result='2')
    out=in_worker(fresh.take_calculation,revoked,lambda:cli('calculate','1+1'))
    assert not out['ok']
    fresh.enable_calculator()
    with patch.object(fresh,'calc_until',time.monotonic()-1):
        assert not cli('calculate','1+1')['ok']
    fresh.enable_routine()
    # Known harmless navigation labels from UIA; everything else remains review.
    b=[dict(a[0],id='c1',label='Save'),dict(a[0],id='c3',label='Zoom In',bbox=[.1,.2,.3,.4]),
       dict(a[0],id='c4',label='Preview',kind='tab',bbox=[.4,.5,.6,.7])]
    fresh.publish(b,30)
    state=cli('state');assert state['mode']=='routine' and state['fresh']
    assert [c['routine_eligible'] for c in state['controls']]==[False,True,True],state
    gen=state['generation']
    assert not cli('invoke','--id','c1','--generation',gen)['ok']
    fresh.publish(b,30)
    assert not mcall('gevlive_invoke',{'id':'c3','generation':gen,'x':.5})['ok']
    def nav_ok(r):
        assert r['control_id']=='c3' and r['generation']==30 and r['label']=='Zoom In' and fresh.invocation_active(r['id'])
        fresh.complete_invocation(r['id'],success=True)
    fresh.publish(b,30)
    out=in_worker(fresh.take_invocation,nav_ok,lambda:cli('invoke','--id','c3','--generation',gen))
    assert out=={'ok':True,'status':'routine_completed'},out
    # Routine does not grant any calculator permission.
    assert not cli('calculate','1+1')['ok']
    fresh.publish(b,31);new=cli('map')['generation']
    assert new!=gen and not cli('invoke','--id','c3','--generation',gen)['ok']
    def changed(r):
        fresh.publish(b,32)
        assert not fresh.invocation_active(r['id'])
        fresh.complete_invocation(r['id'],success=True)
    out=in_worker(fresh.take_invocation,changed,lambda:mcall('gevlive_invoke',{'id':'c4','generation':new}))
    assert not out['ok']
    new=cli('map')['generation']
    def routine_revoked(r):
        fresh.disable_routine();assert not fresh.routine_active() and not fresh.invocation_active(r['id'])
    out=in_worker(fresh.take_invocation,routine_revoked,lambda:cli('invoke','--id','c3','--generation',new))
    assert not out['ok']
    fresh.enable_routine()
    with patch.object(fresh,'routine_until',time.monotonic()-1):
        assert not cli('invoke','--id','c3','--generation',new)['ok']
    assert cli('state')['mode']=='review'
    fresh.clear()
    print('PASS v2: arithmetic whitelist, Calc mock target denial/execution/result/revocation/expiry; routine eligibility, stale map, scope, revoked/expired; no real UIA calls.')

try:run()
finally:fresh.disable()
