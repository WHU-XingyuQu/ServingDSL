"""Run a pair of compiled policies in the CPU simulator, committing their decisions."""
from pathlib import Path
import argparse
from types import SimpleNamespace

from replay import simulate, PAIRS, source, Event, ROOT
from selector import compile_source, schedule, Logical
from runtime import physical


def compile_policy(text,action):
    q = compile_source(text)
    if not isinstance(q,Logical) or q.action!=action:
        raise ValueError('expected a '+action+' selection')
    return schedule(q,auto=True)


class Committed:
    """Host owns the complete rows. Only the compiled selector can choose IDs."""
    def __init__(self,plan):
        self.plan = plan
        self.machine = physical(plan)
        self.ref = SimpleNamespace(rows={})
        self.entries = []
        self.stalled = 0

    def record(self,delta,g=None):
        if not delta and g is None: return ()
        if delta: self.machine.update(delta)
        for i,r in delta.items():
            if r is None: del self.ref.rows[i]
            else: self.ref.rows[i] = r.copy()
        result = () if g is None else self.machine.pick(g)
        if g is not None:
            if len(set(result))!=len(result): raise RuntimeError('duplicate output')
            if 'victims' in g and len(result)!=g['victims']:
                raise ValueError('insufficient eligible blocks for this batch')
            if 'slots' in g:
                self.stalled = 0 if result else self.stalled+1
                if self.stalled>=5000: raise ValueError('no dispatch progress for 5000 ticks')
        self.entries.append(Event(delta,g,result))
        return result


def run(rate,a,b,verbose=False):
    plans = {'dispatch':compile_policy(a,'dispatch'),'evict':compile_policy(b,'evict')}
    if verbose:
        for p in plans.values(): print(p.render())
    return simulate(rate,'dispatch','evict',driver=lambda action:Committed(plans[action]))


def first_difference(actual,expected,label):
    for t,(given,ref) in enumerate(zip(actual,expected)):
        if given!=ref: raise AssertionError((label,t,given,ref))
    assert len(actual)==len(expected),label


def check():
    count,events = 0,0
    for rate in (45,90,240):
        for a,b in PAIRS:
            rq,kv,stats = run(rate,source(a),source(b))
            ref_rq,ref_kv,want = simulate(rate,a,b)
            first_difference(rq,ref_rq,a)
            first_difference(kv,ref_kv,b)
            assert dict(stats,rq=a,kv=b)==want
            print(rate,a,b,'peak',want['peak'],'evictions',want['evicted'],'hits',want['hits'])
            count += sum(e.query is not None for e in rq+kv)
            events += len(rq)+len(kv)
    assert count==24673
    print(count,'compiled decisions drove',events,'host operations, all matched.')


if __name__=='__main__':
    if not __debug__: raise RuntimeError('Run without -O')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dispatch',type=Path,default=ROOT/'policies/fcfs.dsl')
    p.add_argument('--evict',type=Path,default=ROOT/'policies/lru.dsl')
    p.add_argument('--rate',choices=[45,90,240],type=int,default=240)
    p.add_argument('--check',action='store_true',help='run the nine fixed pairs and compare committed events')
    args = p.parse_args()
    try:
        if args.check: check()
        else:
            rq,kv,stats = run(args.rate,args.dispatch.read_text(encoding='utf8'),args.evict.read_text(encoding='utf8'),True)
            for kind,events in [('dispatch',rq),('evict',kv)]:
                calls = [(e.query,e.expected) for e in events if e.query is not None]
                print(kind,'queries',len(calls),'first three',calls[:3])
            print('2048 simulated requests',stats)
    except (ValueError,OSError) as e: p.exit(1,str(e)+'\n')
