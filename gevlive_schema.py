"""Defensive allowlist shared by GUI and client. Never reads UI by itself."""
import math,re
from uia_lookup import SAFE_LABELS
from calculator_contract import normalize_result
SAFE=frozenset(SAFE_LABELS)
KINDS={'button','split_button','menu','tab'}
def clean(controls):
    if not isinstance(controls,(list,tuple)) or len(controls)>32:return []
    result=[];ids=set()
    for item in controls:
        if not isinstance(item,dict):continue
        i=item.get('id'); label=item.get('label'); kind=item.get('kind'); b=item.get('bbox')
        if not isinstance(i,str) or not re.fullmatch(r'c(?:[1-9]|[12][0-9]|3[0-2])',i) or i in ids:continue
        if not isinstance(label,str) or label not in SAFE or not isinstance(kind,str) or kind not in KINDS:continue
        if not isinstance(b,(tuple,list)) or len(b)!=4 or not all(type(x) in (int,float) and math.isfinite(x) and 0<=x<=1 for x in b):continue
        b=[round(float(x),3) for x in b]
        if not (b[0]<b[2] and b[1]<b[3]):continue
        ids.add(i);result.append({'id':i,'label':label,'kind':kind,'bbox':b})
    return result

# Very narrow UIA routine vocabulary. Keep other controls on the review-and-F8 path.
# This is a necessary filter, not authorization: GUI must separately check the target
# and actual current control, process, scope, and provider.
ROUTINE={
    'button':frozenset({'Zoom In','Zoom Out','Увеличить масштаб','Уменьшить масштаб'}),
    'split_button':frozenset(),
    'menu':frozenset(),
    'tab':frozenset({'View','Preview','Timeline','Effects','Audio','Video','Color','Filters',
                     'Вид','Предпросмотр','Таймлайн','Эффекты','Аудио','Видео','Цвет','Фильтры'}),
}
def routine_allowed(item):
    return isinstance(item,dict) and isinstance(item.get('kind'),str) and isinstance(item.get('label'),str) and item['label'] in ROUTINE.get(item['kind'],())

ERRORS={'Invalid request','Not authorized','Session is off','No fresh shareable controls in the selected window','Unknown operation or arguments','Stale map: read the current map','Unknown control','Local review pending or too many proposals',
        'Invalid arithmetic expression','Calculator session is not authorized or has expired','Calculator request already pending','Invalid calculator request','Calculator request stopped or failed',
        'Routine session is not authorized or has expired','Routine request already pending','Invalid routine request','Routine outcome not confirmed','Control requires human approval'}
def client_result(value,op):
    if not isinstance(value,dict) or type(value.get('ok'))!=bool:raise ValueError('Invalid response')
    if not value['ok']:
        m=value.get('error')
        return {'ok':False,'error':m if isinstance(m,str) and m in ERRORS else 'Invalid response from local session'}
    if op=='propose' and value.get('status')=='awaiting_local_review' and value.get('executed') is False:
        return {'ok':True,'status':'awaiting_local_review','executed':False}
    for name,stem in (('calc','calculator'),('routine','routine')):
        if op in (name+'_submit',name+'_status'):
            ident=value.get('id');status=value.get('status')
            if status==stem+'_pending' and isinstance(ident,str) and re.fullmatch('[a-f0-9]{32}',ident):
                return {'ok':True,'status':status,'id':ident}
            if op==name+'_status' and status==stem+'_completed':
                if name=='calc':return {'ok':True,'status':status,'result':normalize_result(value.get('result'))}
                return {'ok':True,'status':status}
            raise ValueError('Invalid response')
    if op=='state':
        label=value.get('mode');fresh=value.get('fresh')
        if label not in ('calculator','routine','review') or type(fresh)!=bool:raise ValueError('Invalid response')
        controls=clean(value.get('controls'));g=value.get('generation')
        if fresh and isinstance(g,str) and re.fullmatch('[a-f0-9]{16}',g) and controls:
            return {'ok':True,'mode':label,'fresh':True,'generation':g,'controls':[dict(c,routine_eligible=routine_allowed(c)) for c in controls]}
        if not fresh:return {'ok':True,'mode':label,'fresh':False,'generation':None,'controls':[]}
        raise ValueError('Invalid response')
    g=value.get('generation');controls=clean(value.get('controls'))
    if op=='map' and isinstance(g,str) and re.fullmatch('[a-f0-9]{16}',g) and controls:
        return {'ok':True,'generation':g,'coordinates':'window-relative [left,top,right,bottom], 0..1',
                'controls':[dict(c,routine_eligible=routine_allowed(c)) for c in controls]}
    raise ValueError('Invalid response')
