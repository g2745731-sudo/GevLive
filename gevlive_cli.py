"""GevLive command line: emits one UTF-8 JSON result; exit 0 on success."""
import argparse,json,sys
from gevlive_mcp import dispatch

def main():
    p=argparse.ArgumentParser(description='Read shared command map / suggest an ID; never clicks directly')
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('state',help='read consent mode and optional fresh map')
    sub.add_parser('map',help='read the current allowlisted map')
    w=sub.add_parser('watch',aliases=['observe'],help='wait for map change, 1..15 seconds')
    w.add_argument('--after-generation',dest='generation',required=True);w.add_argument('--timeout',type=int,default=10)
    a=sub.add_parser('propose',help='suggest one ID to the local user for manual review')
    a.add_argument('--id',required=True);a.add_argument('--generation',required=True)
    c=sub.add_parser('calculate',help='limited expression in an explicitly authorized Windows Calculator session')
    c.add_argument('expression')
    i=sub.add_parser('invoke',help='one eligible routine UIA control in the authorized active window')
    i.add_argument('--id',required=True);i.add_argument('--generation',required=True)
    ns=vars(p.parse_args());cmd=ns.pop('command')
    out=dispatch({'state':'gevlive_state','observe':'gevlive_wait_for_change','map':'gevlive_read_map','watch':'gevlive_wait_for_change','propose':'gevlive_propose','calculate':'gevlive_calculate','invoke':'gevlive_invoke'}[cmd],ns)
    sys.stdout.buffer.write((json.dumps(out,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8'))
    return 0 if out.get('ok') else 2
if __name__=='__main__':raise SystemExit(main())
