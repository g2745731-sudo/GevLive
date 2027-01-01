"""Optional GevLive GUI bridge. No screen reads, input APIs, shell, or network."""
from __future__ import annotations
import hmac, json, math, os, re, secrets, threading, time
import gevlive_wire as wire

from gevlive_schema import clean,routine_allowed
from calculator_contract import normalize_expression, normalize_result, CONSENT_SECONDS, REQUEST_SECONDS
TTL=12.
def err(s):return {'ok':False,'error':s}

class GuiBridge:
    def __init__(self):
        self.lock=threading.RLock();self.ticket=None;self.stop=None;self.thread=None
        self.calc_until=0.;self.calc_remaining=0;self.calc=None;self.routine_until=0.;self.routine_remaining=0;self.inv=None;self.event=None;self.endpoint=None;self.valid=False;self.controls=[];self.rev=None;self.seq='';self.updated=0.;self.pending=None;self.last=0.
    def _wake(self):
        if self.event:
            wire.signal(self.event);wire.close(self.event);self.event=None
    def _clear(self):
        self._invalidate_invocation();self._wake()
        self.controls=[];self.rev=None;self.seq='';self.updated=0.;self.pending=None
    def clear(self):
        with self.lock:self._clear()
    def enable(self):
        if os.name!='nt':raise OSError('Local bridge requires Windows')
        with self.lock:
            if self.valid:return
            self._clear()
            token=secrets.token_hex(32);endpoint=secrets.token_hex(16)
            handle=wire.listen(endpoint)
            try:
                self.ticket=wire.Ticket(token,endpoint);self.endpoint=endpoint
                self.stop=threading.Event()
                self.thread=threading.Thread(target=self._serve,args=(handle,token,self.stop),daemon=True)
                self.valid=True;self.thread.start()
            except Exception:
                self.valid=False;wire.close(handle)
                if self.ticket:self.ticket.dispose();self.ticket=None
                raise OSError('Could not open local sharing session') from None
    def disable(self):
        with self.lock:
            self.valid=False;self._clear();self._revoke_calculator();self._revoke_routine()
            if self.stop:self.stop.set()
            if self.ticket:self.ticket.dispose();self.ticket=None
            t=self.thread;self.thread=None
        if t and t.is_alive():t.join(.25)
    def publish(self,controls,generation):
        filtered=clean(controls)
        with self.lock:
            if not self.valid:return
            if not filtered or type(generation)!=int or generation<0:self._clear();return
            # A short opaque generation prevents reuse across windows, restarts or stale periods.
            if (self.rev!=generation or self.controls!=filtered or time.monotonic()-self.updated>TTL):
                self._invalidate_invocation();self._wake();self.seq=secrets.token_hex(8); self.pending=None
                self.event=wire.mk_event(None,True,False,wire.event_name(self.endpoint,self.seq))
                if not self.event:self._clear();return
            self.controls=filtered;self.rev=generation;self.updated=time.monotonic()
    def take_proposal(self):
        with self.lock:
            p=self.pending;self.pending=None
            return (p[0],self.rev) if p and self.valid and p[1]==self.seq and time.monotonic()-self.updated<=TTL and time.monotonic()-p[2]<=TTL else None

    # Called ONLY by the GUI after checking the actual visible selected Windows
    # Calculator target and obtaining explicit, scoped, local consent.
    def enable_calculator(self):
        with self.lock:
            if not self.valid or not self.stop or self.stop.is_set():
                raise ValueError('Local sharing is not active')
            self._revoke_calculator();self._revoke_routine()
            self.calc_until=time.monotonic()+CONSENT_SECONDS
            self.calc_remaining=8
    def _revoke_calculator(self):
        self.calc_until=0.;self.calc_remaining=0;self.calc=None
    def disable_calculator(self):
        with self.lock:self._revoke_calculator()
    def _calc_scope(self):
        if not self.valid or time.monotonic()>=self.calc_until:
            self._revoke_calculator();return False
        if self.calc and self.calc['state'] in ('queued','running') and time.monotonic()>=self.calc['deadline']:
            self.calc['state']='failed'
        return True
    def calculator_active(self):
        with self.lock:
            return bool(self._calc_scope() and (self.calc_remaining>0 or (self.calc and self.calc['state'] in ('queued','running'))))
    def take_calculation(self):
        with self.lock:
            if not self._calc_scope() or not self.calc or self.calc['state']!='queued':return None
            self.calc['state']='running'
            return {'id':self.calc['id'],'expression':self.calc['expression']}
    def calculation_active(self,req_id):
        with self.lock:
            return bool(self._calc_scope() and self.calc and self.calc['id']==req_id and self.calc['state']=='running')
    def complete_calculation(self,req_id,result=None,error=None):
        with self.lock:
            if not self.calculation_active(req_id):return
            if error:
                self.calc['state']='failed';return
            try:value=normalize_result(result)
            except ValueError:
                self.calc['state']='failed';return
            self.calc.update(state='done',result=value)

    def _handle_calc(self,op,args):
        if op=='calc_submit':
            if not isinstance(args,dict) or set(args)!={'expression'}:return err('Invalid arithmetic expression')
            try:expression=normalize_expression(args['expression'])
            except ValueError:return err('Invalid arithmetic expression')
            if not self._calc_scope() or self.calc_remaining<=0:return err('Calculator session is not authorized or has expired')
            if self.calc and self.calc['state'] in ('queued','running'):return err('Calculator request already pending')
            self.calc_remaining-=1
            req_id=secrets.token_hex(16)
            self.calc={'id':req_id,'expression':expression,'state':'queued','deadline':min(self.calc_until,time.monotonic()+REQUEST_SECONDS)}
            return {'ok':True,'status':'calculator_pending','id':req_id}
        if op=='calc_status':
            if not isinstance(args,dict) or set(args)!={'id'}:return err('Invalid calculator request')
            if not self._calc_scope():return err('Calculator session is not authorized or has expired')
            if not self.calc or self.calc['id']!=args['id']:return err('Invalid calculator request')
            if self.calc['state']=='done':
                return {'ok':True,'status':'calculator_completed','result':self.calc['result']}
            if self.calc['state']=='failed':return err('Calculator request stopped or failed')
            return {'ok':True,'status':'calculator_pending','id':self.calc['id']}
        return err('Unknown operation or arguments')


    # Routine approval is a separate GUI decision and never granted by IPC.
    def enable_routine(self):
        with self.lock:
            if not self.valid or not self.stop or self.stop.is_set():raise ValueError('Local sharing is not active')
            self._revoke_routine();self._revoke_calculator();self.pending=None
            self.routine_until=time.monotonic()+CONSENT_SECONDS;self.routine_remaining=12
    def _revoke_routine(self):
        self.routine_until=0.;self.routine_remaining=0;self.inv=None
    def disable_routine(self):
        with self.lock:self._revoke_routine()
    def _invalidate_invocation(self):
        if self.inv and self.inv['state'] in ('queued','running'):
            self.inv['state']='failed'
    def _routine_scope(self):
        if not self.valid or time.monotonic()>=self.routine_until:
            self._revoke_routine();return False
        if self.inv and self.inv['state'] in ('queued','running'):
            if (time.monotonic()>=self.inv['deadline'] or self.inv['seq']!=self.seq
              or self.inv['generation']!=self.rev or not self.controls
              or time.monotonic()-self.updated>TTL):
                self.inv['state']='failed'
        return True
    def routine_active(self):
        with self.lock:
            return bool(self._routine_scope() and (self.routine_remaining>0 or (self.inv and self.inv['state'] in ('queued','running'))))
    def take_invocation(self):
        with self.lock:
            if not self._routine_scope() or not self.inv or self.inv['state']!='queued':return None
            self.inv['state']='running'
            return {'id':self.inv['id'],'control_id':self.inv['control']['id'],'generation':self.inv['generation'],
                    'label':self.inv['control']['label'],'kind':self.inv['control']['kind'],'bbox':list(self.inv['control']['bbox'])}
    def invocation_active(self,req_id):
        with self.lock:
            return bool(self._routine_scope() and self.inv and self.inv['id']==req_id and self.inv['state']=='running')
    def complete_invocation(self,req_id,success=False):
        with self.lock:
            if not self.invocation_active(req_id):return
            self.inv['state']='done' if success is True else 'failed'
    def _handle_inv(self,op,args):
        if op=='routine_submit':
            if not self._routine_scope() or self.routine_remaining<=0:return err('Routine session is not authorized or has expired')
            if not isinstance(args,dict) or set(args)!={'id','generation'}:return err('Invalid routine request')
            if not self.controls or time.monotonic()-self.updated>TTL:return err('No fresh shareable controls in the selected window')
            if args['generation']!=self.seq:return err('Stale map: read the current map')
            control=next((c for c in self.controls if c['id']==args['id']),None)
            if control is None:return err('Unknown control')
            if not routine_allowed(control):return err('Control requires human approval')
            if self.inv and self.inv['state'] in ('queued','running'):return err('Routine request already pending')
            self.routine_remaining-=1
            req_id=secrets.token_hex(16)
            self.inv={'id':req_id,'control':dict(control,bbox=list(control['bbox'])),
                'seq':self.seq,'generation':self.rev,'state':'queued','deadline':min(self.routine_until,time.monotonic()+REQUEST_SECONDS)}
            return {'ok':True,'status':'routine_pending','id':req_id}
        if op=='routine_status':
            if not isinstance(args,dict) or set(args)!={'id'}:return err('Invalid routine request')
            if not self._routine_scope():return err('Routine session is not authorized or has expired')
            if not self.inv or self.inv['id']!=args['id']:return err('Invalid routine request')
            if self.inv['state']=='done':return {'ok':True,'status':'routine_completed'}
            if self.inv['state']=='failed':return err('Routine outcome not confirmed')
            return {'ok':True,'status':'routine_pending','id':self.inv['id']}
        return err('Unknown operation or arguments')

    def _handle(self,q,token,stop):
        if not isinstance(q,dict) or set(q)!={'key','op','args'}:return err('Invalid request')
        k=q['key']
        if not isinstance(k,str) or not re.fullmatch('[a-f0-9]{64}',k) or not hmac.compare_digest(k,token):return err('Not authorized')
        args=q['args'];op=q['op']
        with self.lock:
            if not self.valid or stop.is_set():return err('Session is off')
            if op=='state' and args=={}:
                fresh=bool(self.controls and time.monotonic()-self.updated<=TTL)
                return {'ok':True,'mode':'calculator' if self.calculator_active() else ('routine' if self.routine_active() else 'review'),
                        'fresh':fresh,'generation':self.seq if fresh else None,'controls':self.controls if fresh else []}
            if op in ('calc_submit','calc_status'):return self._handle_calc(op,args)
            if op in ('routine_submit','routine_status'):return self._handle_inv(op,args)
            if not self.controls or time.monotonic()-self.updated>TTL:return err('No fresh shareable controls in the selected window')
            if op=='map' and args=={}:
                return {'ok':True,'generation':self.seq,'coordinates':'window-relative [left,top,right,bottom], 0..1','controls':self.controls}
            if op!='propose' or not isinstance(args,dict) or set(args)!={'id','generation'}:return err('Unknown operation or arguments')
            if args['generation']!=self.seq:return err('Stale map: read the current map')
            if not any(c['id']==args['id'] for c in self.controls):return err('Unknown control')
            if self.pending or time.monotonic()-self.last<1.5:return err('Local review pending or too many proposals')
            self.last=time.monotonic();self.pending=(args['id'],self.seq,self.last)
            return {'ok':True,'status':'awaiting_local_review','executed':False}
    def _serve(self,h,token,stop):
        try:
            while not stop.is_set():
                if not wire.next_connection(h):stop.wait(.015);continue
                try:
                    q=json.loads(wire.read(h,time.monotonic()+.55,stop))
                    out=self._handle(q,token,stop)
                    wire.write(h,wire.pack(out))
                    # Give client a bounded chance to receive response before DisconnectNamedPipe.
                    wire.read(h,time.monotonic()+.4,stop)
                except (OSError,ValueError,TypeError,RecursionError):pass
                finally:wire.disc(h)
        except OSError:pass
        finally:wire.close(h)
