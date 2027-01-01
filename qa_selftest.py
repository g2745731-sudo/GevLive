"""Non-interactive entry-point check. No desktop access, GUI remains withdrawn. No real input."""
import os
import time
import io
import queue
import threading
from unittest.mock import patch,Mock
from PIL import Image
import actions as ac
import app as main
import install_status as kit
import uia_lookup as uia
from capture import self_test
def run():
    self_test()
    target=ac.Target(100,555,'Synthetic',(40,70,240,170));p={'action':'point','x':.5,'y':.5}
    assert ac.validate_point(p,target,target,100,100,.01)==(140,120)
    for args in [(p,target,target,101,100,.01),(p,target,target,100,102,.01),(p,target,target,100,100,5),(dict(p,x=float('nan')),target,target,100,100,.01)]:
        try:ac.validate_point(*args)
        except ValueError:pass
        else:raise AssertionError('unsafe action accepted')
    a=Image.new('RGB',(140,100),'white');b=Image.new('RGB',(140,100),'black')
    assert ac.frame_matches(a,a,.2,.5) and not ac.frame_matches(a,b,.2,.5)
    rect=Image.new('RGB', a.size,'white');rect.paste('black',(10,32,46,66));assert not ac.frame_matches(a,rect,.2,.5)
    print('PASS: coordinates, destination guards, stale-frame guard, changed-image guard')
    result=uia.proposal({'status':'ok','bounds':[60,90,180,130]},target.rect)
    assert result['action']=='point' and 0<result['x']<1 and 0<result['y']<1
    for bad in ({'status':'none'},{'status':'ambiguous'},{'status':'ok','bounds':[-1,90,180,130]},
                {'status':'ok','bounds':[60,90,float('inf'),130]}):
        try:uia.proposal(bad,target.rect)
        except ValueError:pass
        else:raise AssertionError('unsafe UIA result')
    print('PASS: exact UIA coordinates and rejection of ambiguous/absent/outside controls')
    synthetic_map=uia.map_reply({'status':'ok','items':[
        {'label':'Save','kind':'ControlType.Button','bounds':[60,90,180,130]},
        {'label':'File','kind':'ControlType.MenuItem','bounds':[45,75,80,88]},
        {'label':'PRIVATE PLACEHOLDER','kind':'ControlType.Button','bounds':[60,90,180,130]},
        {'label':'Save','kind':'ControlType.Edit','bounds':[60,90,180,130]},
        {'label':'Copy','kind':'ControlType.Button','bounds':[-1,90,180,130]},
    ],'truncated':False},target.rect)
    assert {c['label'] for c in synthetic_map['controls']}=={'Save','File'}
    save_id=next(c['id'] for c in synthetic_map['controls'] if c['label']=='Save')
    print('PASS: map whitelist and type/geometry filtering; no dynamic private label')

    # Progress from synthetic size manifests: overlapping/old range files count once.
    arch=kit.ARCH[0]; model=kit.WEIGHTS[0][0]; base=model+'.part'
    data={arch:kit.ARCH[2],base:100,base+'.range-0-99':100,
          base+'.range-100-199.partial':60,base+'.range-100-199':100,base+'.range-180-279.partial':50}
    assert kit.downloaded(data)==kit.ARCH[2]+230
    assert kit.downloaded(dict(data,**{model:kit.WEIGHTS[0][1]}))==kit.ARCH[2]+kit.WEIGHTS[0][1]
    # No live cursor movement, keyboard entry or screen capture under any circumstances.
    from tkinter import Tk
    root=Tk();root.withdraw()
    with patch.object(kit,'inspect',return_value={'downloaded':115,'total':230,'ready':False}):
        ui=main.GevLive(root)
    assert ui.install_pct.get()==50 and '50%' in ui.install_text.get()
    with patch.object(ui,'detect_preset') as detect, patch.object(kit,'inspect',return_value={'downloaded':230,'total':230,'ready':False}):
        ui.poll_install();assert not detect.called and not ui.model.get()
    with patch.object(ui,'detect_preset') as detect, patch.object(kit,'inspect',return_value={'downloaded':230,'total':230,'ready':True}):
        ui.poll_install();assert detect.called and ui.stream is None
    print('PASS: local download progress, no double count, readiness only after verified profile; no autostart')
    try:
        assert ui.stream is None and not ui.armed.get() and not ui.observe.get()
        with patch.object(ac,'execute_point',side_effect=AssertionError('Unexpected real input')),patch.object(ac,'windows',side_effect=AssertionError('Unexpected real window enumeration')),patch.object(main.ai,'suggest',return_value={'action':'point','x':.4,'y':.6,'note':'Synthetic local proposal'}) as f:
            ui.start();assert ui.stream.source=='demo';deadline=time.monotonic()+10
            while not ui.frame and time.monotonic()<deadline:root.update();time.sleep(.015)
            assert ui.frame is not None,ui.status.get()
            with patch.object(uia,'lookup',side_effect=AssertionError('Unexpected UIA outside selected window')) as lookup:
                ui.find_control();assert not lookup.called and not ui.pending
            ui.model.set('synthetic-qa');ui.one_step()
            while ui.pending and time.monotonic()<deadline:root.update();time.sleep(.015)
            assert ui.prop and ui.prop['action']=='point' and f.called,ui.advice.get()
            ui.armed.set(True);ui.permit();assert not ui.armed.get()
            ui.semantic.set(True);ui.switch_semantics();assert not ui.semantic.get()
            # Simulate ONLY a synthetic target and semantic data. No real UIA or screen access.
            with patch.object(ac,'target_info',return_value=target),patch.object(uia,'scan',return_value=synthetic_map) as scan,patch.object(main.messagebox,'askokcancel',return_value=True),patch.object(main.messagebox,'askyesno',return_value=True):
                ui.target=target;ui.semantic.set(True);ui.switch_semantics()
                end=time.monotonic()+6
                while ui.map_pending and time.monotonic()<end:root.update();time.sleep(.015)
                assert scan.called and ui.map_controls==synthetic_map['controls'] and ui.semantic.get()
                ui.model.set('synthetic-qa')
                with patch.object(main.ai,'suggest_semantic',return_value={'action':'point','id':save_id,'note':'Text-only mock'}) as sm,patch.object(main.ai,'suggest',side_effect=AssertionError('Unexpected vision')) as vision:
                    ui.one_step();end=time.monotonic()+6
                    while ui.pending and time.monotonic()<end:root.update();time.sleep(.015)
                    assert sm.called and not vision.called and ui.prop and ui.prop.get('_map_revision')==ui.map_rev
                    assert isinstance(sm.call_args.args[2],list) and all(set(c)=={'id','label','kind','bbox'} for c in sm.call_args.args[2])
                # Mock bridge, stale generation cannot set a point. No actual IPC/socket in GUI QA.
                bridge=Mock();bridge.take_proposal.return_value=None
                ui.mcp_bridge=bridge;ui.mcp_enabled.set(True);ui.publish_mcp();assert bridge.publish.called
                before=ui.prop
                bridge.take_proposal.return_value=(save_id,ui.map_rev-1);ui.check_mcp();assert ui.prop is before
                bridge.take_proposal.return_value=(save_id,ui.map_rev);ui.check_mcp();assert ui.prop['_map_revision']==ui.map_rev and not ui.armed.get()
                bridge.take_proposal.return_value=None
                ui.semantic.set(False);ui.switch_semantics();assert bridge.disable.called and not ui.map_controls and ui.mcp_bridge is None and ui.prop is None
                ui.target=None
            print('PASS: semantic mode maps text only, no vision fallback; stale MCP ID refused; map/bridge closed')
            # Cancellation passes a separate Event to the worker before stopping the owned runtime.
            # Neither a model nor the user's desktop is accessed in this check.
            entered=threading.Event();left=threading.Event();cancel_seen=[]
            def slow_model(*args,cancel_event=None,**kwargs):
                cancel_seen.append(cancel_event);entered.set()
                assert cancel_event is not None
                cancel_event.wait(2);left.set()
                return {'action':'point','x':.9,'y':.9,'note':'must be ignored'}
            def exercise_cancel(cancel):
                entered.clear();left.clear()
                with patch.object(main.ai,'suggest',side_effect=slow_model),patch.object(main.ai,'stop_local_model') as unload:
                    ui.one_step();assert entered.wait(2)
                    event=cancel_seen[-1];assert not event.is_set()
                    stopped_after_cancel=[]
                    unload.side_effect=lambda: stopped_after_cancel.append(event.is_set())
                    cancel()
                    assert stopped_after_cancel==[True] and event.is_set() and not ui.pending
                    assert left.wait(2);root.update();ui.messages()
                    assert ui.prop is None,'cancelled result restored action'
            exercise_cancel(ui.model_changed)
            exercise_cancel(ui.stop)
            assert ui.stream is None and ui.frame is None and ui.plan_im is None and not ui.armed.get()
            print('PASS: inference cancelled on model switch / stop; owned runtime cleanup invoked')
            # Stale results from an old request must not resurrect frames/inputs.
            ui.result_q.put(('error',ui.gen-1,ui.ticket-1,'OLD'));ui.messages();assert ui.stream is None and ui.frame is None and 'OLD' not in ui.status.get()
            print('PASS: GUI: starts stopped -> synthetic moving video -> mock model proposal -> stop/clear; input blocked in demo')
    finally:ui.close()
    return 0
