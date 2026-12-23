"""Trace-driven, closed-loop CPU model. No inference or GPU timing is performed here."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from heapq import nsmallest, heappush, heappop, heapify
from hashlib import sha256
from time import perf_counter_ns
import argparse, csv, gc, io, platform, sys

from selector import compile_source, schedule
from runtime import physical

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT/'artifacts'
INPUT = ROOT/'data/arrivals.csv'
INPUT_SHA = '651e80b043b6f9711da65a367b2565305cbfecd3afbdfc2c988631f7be479648'
PAIRS = [('fcfs','lru'),('small','fifo'),('fit','lfu')]


def source(name):
    return (ROOT/'policies'/(name+'.dsl')).read_text(encoding='utf8')


def dump(rows):
    s = io.StringIO(newline='')
    w = csv.DictWriter(s,fieldnames=list(rows[0]),lineterminator='\n')
    w.writeheader()
    w.writerows(rows)
    return s.getvalue().encode('utf8')


class Hand:
    """Specialized baselines for these traces, independent of parser and compiled predicates."""
    def __init__(self,name):
        self.name = name
        self.rows = {}

    def update(self,delta):
        for i,r in delta.items():
            if r is None: self.rows.pop(i)
            else: self.rows[i] = r.copy()

    def pick(self,g):
        rows = self.rows
        if 'slots' in g:
            # Every generated request is ready. Insertion order is (arrival,id).
            ids = rows
            if self.name=='small':
                ids = nsmallest(g['slots'],rows,key=lambda i:(rows[i]['need'],i))
            taken = []
            remaining = g['budget']
            for i in ids:
                n = rows[i]['need']
                if self.name=='fit' and n>g['budget']: continue
                if n>remaining: break
                taken.append(i)
                remaining -= n
                if len(taken)==g['slots']: break
            return tuple(taken)
        key = {'lru':'last','lfu':'freq','fifo':'born'}[self.name]
        valid = (i for i,r in rows.items() if not r['pin'] and r['refs']==0)
        return tuple(nsmallest(g['victims'],valid,key=lambda i:(rows[i][key],rows[i]['born'],i)))


class Heap:
    """Trace-specialized contender. Lazy deletion with bounded heap size."""
    def __init__(self,name):
        self.current = {}
        self.heap = []
        self.seq = 0
        self.req = name=='small'
        self.field = {'small':'need','lru':'last','lfu':'freq','fifo':'born'}[name]

    def update(self,delta):
        for i,r in delta.items():
            if r is None:
                self.current.pop(i,None)
                continue
            if not self.req and (r['pin'] or r['refs']):
                self.current.pop(i,None)
                continue
            self.seq += 1
            key = (r[self.field],r['arrival' if self.req else 'born'],i,self.seq)
            self.current[i] = key
            heappush(self.heap,key)
        if len(self.heap)>2*len(self.current)+32:
            self.heap = list(self.current.values())
            heapify(self.heap)

    def pick(self,g):
        cap = g['slots' if self.req else 'victims']
        rem = g.get('budget')
        taken = []
        if not self.req and cap==1:
            while self.heap:
                top = self.heap[0]
                if self.current.get(top[2])==top: return (top[2],)
                heappop(self.heap)
            return ()
        while len(taken)<cap and self.heap:
            item = self.heap[0]
            i = item[2]
            if self.current.get(i)!=item:
                heappop(self.heap)
                continue
            if self.req:
                if item[0]>rem: break
                rem -= item[0]
            taken.append(heappop(self.heap))
        for item in taken: heappush(self.heap,item)
        return tuple(k[2] for k in taken)


@dataclass(frozen=True)
class Event:
    delta: dict
    query: dict | None
    expected: tuple


class Trace:
    def __init__(self,name):
        self.ref = Hand(name)
        self.entries = []

    def record(self,delta,g=None):
        if not delta and g is None: return ()
        self.ref.update(delta)
        y = self.ref.pick(g) if g is not None else ()
        self.entries.append(Event(delta,g,y))
        return y


def simulate(rate,dispatch,evict,capacity=64,*,driver=Trace):
    """One slot per logical prefix. This models pressure, not a physical KV layout."""
    assert sha256(INPUT.read_bytes()).hexdigest()==INPUT_SHA
    with INPUT.open(encoding='utf8') as f:
        work = [(int(r['ns'+str(rate)]),int(r['prefix']),(int(r['end_tokens'])+511)//512)
                for r in csv.DictReader(f)]
    assert len(work)==2048 and all(x[0]<y[0] for x,y in zip(work,work[1:]))
    assert all(0<n<=8 for _,_,n in work)
    rq,kv = driver(dispatch),driver(evict)
    waiting,blocks = rq.ref.rows,kv.ref.rows
    end = defaultdict(list)
    clock = admitted = cursor = pressure = hits = evicted = peak = 0
    while admitted<len(work) or end:
        assert clock<12000
        # Release active references before considering admissions.
        done = Counter(end.pop(clock,()))
        kv.record({k:dict(blocks[k],refs=blocks[k]['refs']-n) for k,n in done.items()})
        arrival = {}
        while cursor<len(work) and work[cursor][0]<=10_000_000*clock:
            ts,_,need = work[cursor]
            arrival[cursor] = dict(ready=1,arrival=ts,need=need,priority=0)
            cursor += 1
        if not waiting and not arrival:
            clock += 1
            continue
        peak = max(peak,len(waiting)+len(arrival))
        # Every fourth tick has a smaller prefill budget. Each request fits at least once in four ticks.
        budget = 6 if clock%4==0 else 12
        ids = rq.record(arrival,dict(slots=2,budget=budget))
        assert len(ids)<=2 and sum(work[i][2] for i in ids)<=budget
        rq.record({i:None for i in ids})
        admitted += len(ids)
        if ids:
            wanted = Counter(work[i][1] for i in ids)
            resident = {k:dict(blocks[k],refs=blocks[k]['refs']+n,last=clock,freq=blocks[k]['freq']+n)
                        for k,n in wanted.items() if k in blocks}
            hits += sum(wanted[k] for k in resident)
            new = {k:dict(refs=n,pin=0,last=clock,born=clock,freq=n)
                   for k,n in wanted.items() if k not in blocks}
            deficit = max(0,len(blocks)+len(new)-capacity)
            # Acquire hit references before the victim lookup, remove before installing misses.
            victims = kv.record(resident,dict(victims=deficit) if deficit else None)
            assert len(victims)==deficit and all(not blocks[k]['refs'] and not blocks[k]['pin']
                                                and k not in wanted for k in victims)
            pressure += bool(deficit)
            evicted += deficit
            kv.record({k:None for k in victims})
            kv.record(new)
            end[clock+4].extend(work[i][1] for i in ids)
        assert len(blocks)<=capacity
        active = Counter(k for bucket in end.values() for k in bucket)
        assert all(blocks[k]['refs']==n for k,n in active.items())
        assert all(r['refs']==active[k] for k,r in blocks.items())
        clock += 1
    assert admitted==cursor==2048 and not waiting and not any(v['refs'] for v in blocks.values())
    summary = dict(qps=rate,rq=dispatch,kv=evict,peak=peak,pressure=pressure,evicted=evicted,hits=hits)
    return rq.entries,kv.entries,summary


def make(name,mode):
    if mode=='hand': return Hand(name)
    if mode=='special':
        return Hand(name) if name in ('fcfs','fit') else Heap(name)
    return physical(schedule(compile_source(source(name)),mode!='full',auto=mode=='auto'),checked=False)


def replay(model,trace,check=False):
    for event in trace:
        if event.delta: model.update(event.delta)
        if event.query is not None:
            answer = model.pick(event.query)
            if check: assert answer==event.expected, (event,answer)


def verify_trace(name,trace):
    result = {}
    replay(make(name,'special'),trace,True)
    for mode in ('full','index','auto'):
        model = make(name,mode)
        replay(model,trace,True)
        model.verify_index()
        result[mode] = model.evals
        result[mode+'_probes'] = model.probes
        if mode=='index':
            result['shifted'] = model.moved
            result['dense'] = model.rebuilds
        if mode=='auto': result['auto_builds'] = model.rebuilds
    return dict(calls=sum(e.query is not None for e in trace),**result)


def measure(rate,name,trace,rounds):
    # Rotate whole-trace runs. No oracle, parsing, schema validation or I/O inside the timed region.
    modes = ['hand','full','index','auto','special']
    times = []
    for j in range(-1,rounds):
        order = modes[j%3:]+modes[:j%3]
        for mode in order:
            model = make(name,mode)
            gc.disable()
            try:
                t0 = perf_counter_ns()
                replay(model,trace)
                elapsed = perf_counter_ns()-t0
            finally: gc.enable()
            if j>=0: times.append(dict(qps=rate,policy=name,rep=j,mode=mode,ns=elapsed))
    return times


def summary_times(rows):
    d = defaultdict(list)
    for row in rows:
        d[(int(row['qps']),row['policy'],row['mode'])].append(int(row['ns']))
    out = []
    for (q,name,mode) in d:
        if mode=='index':
            med = [median(d[q,name,m])/1e6 for m in ('hand','full','index','auto','special')]
            assert len({len(d[q,name,m]) for m in ('hand','full','index','auto','special')})==1
            out.append(dict(qps=q,policy=name,hand_ms='%.3f'%med[0],full_ms='%.3f'%med[1],
                            index_ms='%.3f'%med[2],auto_ms='%.3f'%med[3],special_ms='%.3f'%med[4],ratio='%.2f'%(med[1]/med[3])))
    return out


def main(emit=False,rounds=0):
    audit,stats,times = [],[],[]
    for rate in (45,90,240):
        for a,b in PAIRS:
            rq,kv,s = simulate(rate,a,b)
            stats.append(s)
            for name,trace in ((a,rq),(b,kv)):
                r = verify_trace(name,trace)
                print(rate,name,r,flush=True)
                audit.append(dict(qps=rate,policy=name,**r))
                if rounds: times += measure(rate,name,trace,rounds)
    for dest,rows in [('events.csv',audit), ('simulation.csv',stats)]:
        if emit: (OUT/dest).write_bytes(dump(rows))
        else: assert (OUT/dest).read_bytes()==dump(rows),dest
    if rounds:
        folder = OUT if emit else ROOT/'tmp'
        folder.mkdir(exist_ok=True)
        (folder/'timings.csv').write_bytes(dump(times))
        (folder/'medians.csv').write_bytes(dump(summary_times(times)))
    else:
        with (OUT/'timings.csv').open(encoding='utf8') as f: saved = list(csv.DictReader(f))
        assert (OUT/'medians.csv').read_bytes()==dump(summary_times(saved))
    print('All',sum(r['calls'] for r in audit),'decisions matched the independent policies.')
    print(platform.python_version(),sys.platform)


if __name__=='__main__':
    if not __debug__: raise RuntimeError('Run without -O')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--emit',action='store_true')
    p.add_argument('--rounds',type=int,default=0)
    a = p.parse_args()
    main(a.emit,a.rounds)
