"""GevLive read/propose adapter. Local MCP STDIO only, no external dependencies."""
import json, re, sys
from gevlive_wire import request, change_after, wait_action
from calculator_contract import normalize_expression

PROTOCOLS=('2025-11-25','2025-06-18','2025-03-26','2024-11-05')
ID={'type':'string','pattern':'^c([1-9]|[12][0-9]|3[0-2])$'}
GEN={'type':'string','pattern':'^[0-9a-f]{16}$'}
SEC={'type':'integer','minimum':1,'maximum':15,'default':10}
def tool(name,desc,props,required,ro=True):
    return {'name':name,'description':desc,'inputSchema':{'type':'object','properties':props,'required':required,'additionalProperties':False},
            'annotations':{'readOnlyHint':ro,'destructiveHint':False,'idempotentHint':ro,'openWorldHint':False}}

TOOLS=[
    tool('gevlive_state','Read whether the local user enabled review, Calculator, or routine scope and optionally the fresh safe map; no window titles, apps, raw desktop or text fields.',{},[]),
    tool('gevlive_read_map','Only read allowlisted command labels and relative bounds from the current user-shared window. No document, title, text fields, or images.',{},[]),
    tool('gevlive_wait_for_change','After reading a map, wait for a different generation, sharing revocation, or timeout. Unchanged returns changed=false. Never a signal that a proposal was approved.',{'generation':GEN,'timeout':SEC},['generation']),
    tool('gevlive_calculate','Calculator-only arithmetic. Available only after local user grants a temporary session for a verified visible Windows Calculator instance. Expression is digits and + - * / (or − × ÷), optional trailing =. Standard Calculator left-to-right. Never opens or selects a window; never supplies generic input. Do not automatically retry.',{'expression':{'type':'string','minLength':3,'maxLength':48}},['expression'],False),
    tool('gevlive_invoke','Only routine_eligible Zoom or actual Tab controls on the current fresh map, after local user grants a temporary routine session for the active verified window. Not a general click. Other actions need gevlive_propose and human approval. No arbitrary coords, text or keys. Do not automatically retry.',{'id':ID,'generation':GEN},['id','generation'],False),
    tool('gevlive_propose','Display one suggested control by ID from this exact generation. Does not click. Wait for a person to review/arm and use F8 on the target. Do not resend while waiting.',{'id':ID,'generation':GEN},['id','generation'],False),
]
def dispatch(name,args):
    if not isinstance(args,dict):return {'ok':False,'error':'Invalid arguments'}
    if name=='gevlive_state' and args=={}:return request('state',{})
    if name=='gevlive_read_map' and args=={}:return request('map',{})
    if name=='gevlive_wait_for_change' and set(args) in ({'generation'},{'generation','timeout'}):
        return change_after(args.get('generation'),args.get('timeout',10))
    if name=='gevlive_calculate' and set(args)=={'expression'}:
        try:expr=normalize_expression(args['expression'])
        except ValueError:return {'ok':False,'error':'Invalid arithmetic expression'}
        return wait_action('calc',{'expression':expr})
    if name in ('gevlive_propose','gevlive_invoke') and set(args)=={'id','generation'}:
        if (isinstance(args['id'],str) and re.fullmatch(ID['pattern'],args['id'])
            and isinstance(args['generation'],str) and re.fullmatch(GEN['pattern'],args['generation'])):
            return request('propose',args) if name=='gevlive_propose' else wait_action('routine',args)
    return {'ok':False,'error':'Invalid tool or arguments'}

def serve(ins,outs):
    init=False;ready=False
    def emit(obj):outs.write(json.dumps(obj,ensure_ascii=True,separators=(',',':')).encode('ascii')+b'\n');outs.flush()
    def fail(i,c,m):emit({'jsonrpc':'2.0','id':i,'error':{'code':c,'message':m}})
    while True:
        raw=ins.readline(65537)
        if not raw:return
        if len(raw)>65536:
            # Close rather than misinterpreting the fragments as another message.
            fail(None,-32700,'Message too large');return
        try:q=json.loads(raw)
        except (ValueError,UnicodeError,RecursionError):fail(None,-32700,'Parse error');continue
        if not isinstance(q,dict) or q.get('jsonrpc')!='2.0' or not isinstance(q.get('method'),str):
            fail(None,-32600,'Invalid request');continue
        m=q['method'];i=q.get('id');p=q.get('params',{})
        if 'id' not in q:
            if m=='notifications/initialized' and init:ready=True
            continue
        if type(i) not in (int,str):fail(None,-32600,'Invalid request identifier');continue
        if not isinstance(p,dict):fail(i,-32602,'Invalid parameters');continue
        if m=='ping':v={}
        elif m=='initialize':
            if init:fail(i,-32600,'Already initialized');continue
            client=p.get('protocolVersion')
            if not isinstance(client,str):fail(i,-32602,'Missing protocolVersion');continue
            v={'protocolVersion':client if client in PROTOCOLS else PROTOCOLS[0],
               'capabilities':{'tools':{}},'serverInfo':{'name':'gevlive','version':'2.0.0'}};init=True
        elif not ready:fail(i,-32002,'Initialize first');continue
        elif m=='tools/list':v={'tools':TOOLS}
        elif m=='tools/call':
            if p.get('name') not in [t['name'] for t in TOOLS]:fail(i,-32602,'Unknown tool');continue
            val=dispatch(p['name'],p.get('arguments',{}))
            v={'content':[{'type':'text','text':json.dumps(val,ensure_ascii=False,separators=(',',':'))}],'isError':not val.get('ok')}
        else:fail(i,-32601,'Method not found');continue
        emit({'jsonrpc':'2.0','id':i,'result':v})

if __name__=='__main__':
    try:serve(sys.stdin.buffer,sys.stdout.buffer)
    except (BrokenPipeError,KeyboardInterrupt):pass
