"""Course tests with explicit expectations and a seeded mutation test for each physical plan."""
from pathlib import Path
import argparse
import random
from selector import Parser, scan, schedule, compile_source, Aggregate
from runtime import physical
from heap_backend import emit
from replay import OUT, source, dump

REQ = {1:dict(ready=1,arrival=1,need=5,priority=1),
       2:dict(ready=1,arrival=2,need=2,priority=7),
       3:dict(ready=1,arrival=2,need=1,priority=7),
       4:dict(ready=0,arrival=0,need=1,priority=9)}
KV = {1:dict(refs=1,pin=0,born=1,last=1,freq=1),
      2:dict(refs=0,pin=1,born=2,last=2,freq=1),
      3:dict(refs=0,pin=0,born=3,last=9,freq=1),
      4:dict(refs=0,pin=0,born=4,last=5,freq=3)}
D = dict(slots=2,budget=6)
V = dict(victims=2)
# category, source, expected ordered IDs or line:column code
CASES = [
    ('normal','dispatch take slots;', (1,)),
    ('normal','dispatch order by need asc take slots;', (3,2)),
    ('normal','dispatch order by priority desc take 4;', (2,3)),
    ('normal','dispatch where need < 5 and priority >= 7 take 2;', (2,3)),
    ('normal','evict take victims;', (3,4)),
    ('normal','evict order by last asc take 1;', (4,)),
    ('normal','evict order by freq asc take victims;', (3,4)),
    ('normal','evict where last > born and refs == 0 take 6;', (3,4)),
    ('edge','dispatch take 0;', ()),
    ('edge','evict where pin == 1 take 2;', ()),
    ('edge','dispatch where need <= budget take 1;', (1,)),
    ('edge','dispatch where ready != 0 order by arrival desc take 2;', (2,3)),
    ('edge','evict where refs >= victims take victims;', ()),
    ('edge','dispatch where priority == 7 take slots;', (2,3)),
    ('error','dispatch take @;', '1:15 E01'),
    ('error','evict take 2', '1:13 E02'),
    ('error','evict where refs = 0 take 2;', '1:18 E01'),
    ('error','dispatch order by need take 2;', '1:24 E02'),
    ('error','dispatch where refs == 0 take 1;', '1:16 E03'),
    ('error','evict order by budget asc take 1;', '1:16 E03'),
    ('error','dispatch where need <= slots take 1;', '1:24 E08'),
    ('error','dispatch take budget;', '1:15 E09'),
    ('error','evict where pin == 2 take 1;', '1:20 E08'),
    ('error','dispatch\n  take 2147483648;', '2:8 E06'),
    ('error','dispatchx take 1;', '1:1 E02'),
    ('error','evict take 1; evict take 2;', '1:15 E02'),
]


def runners(src):
    q = compile_source(src)
    return [physical(schedule(q,indexed,auto=auto),dense=dense)
            for indexed,auto,dense in [(False,False,True),(True,False,True),(True,True,True),(True,False,False)]]


def fixed():
    rows = []
    for i,(kind,src,wanted) in enumerate(CASES,1):
        try:
            machines = runners(src)
            data,g = (REQ,D) if src.startswith('dispatch') else (KV,V)
            results = []
            for vm in machines:
                vm.update(data)
                results.append(vm.pick(g))
                vm.verify_index()
            got = results[0]
            assert all(y==got for y in results)
        except ValueError as e: got = ' '.join(str(e).split()[:2])
        assert got==wanted,(i,src,wanted,got)
        rows.append(dict(id=i,kind=kind,program=src,expected=wanted,actual=got))
    assert isinstance(compile_source('score = n;'),Aggregate)
    return dump(rows)


def probe(src,events):
    machines = runners(src)
    for d,e,want in events:
        for vm in machines:
            vm.update(d)
            assert vm.pick(e)==want
            vm.verify_index()
    return machines


def examples():
    x = probe(source('fit'),[(REQ,D,(1,)),({},dict(slots=2,budget=3),(2,3)),
                             ({1:dict(REQ[1],need=2)},dict(slots=2,budget=3),(1,))])
    assert x[1].evals==4                 # threshold & consumption need no index updates
    assert x[2].rebuilds==1              # insertion of ID 4 breaks arrival order
    probe(source('fcfs'),[({1:REQ[1],2:REQ[2]},D,(1,)),({},dict(slots=2,budget=3),()),
                          ({1:None},D,(2,)),({1:REQ[1]},D,(1,))])
    probe(source('lru'),[(KV,V,(4,3)),({4:dict(KV[4],refs=1)},V,(3,)),
                         ({2:dict(KV[2],pin=0)},V,(2,3))])
    # Failed validation must not partially publish an update.
    m = runners(source('lru'))[2]
    m.update(KV)
    try: m.update({4:None,3:dict(KV[3],refs=-1)})
    except ValueError: pass
    else: raise AssertionError
    assert m.pick(V)==(4,3)
    # A dense write forces the same results as per-item reindexing.
    dense = {k:dict(KV[3],last=60-k) for k in range(50)}
    m = probe(source('lru'),[(dense,V,(49,48)),({k:dict(v,pin=k%2) for k,v in dense.items()},V,(48,46))])
    assert m[1].rebuilds==2 and m[3].rebuilds==0
    assert m[2].resets==1
    # A large patch that misses one live key must preserve it. Inactive rows
    # outside a covering update do not prevent a reset of the eligible heap.
    m = probe(source('lru'),[(dense,V,(49,48)),({k:None for k in range(49)},V,(49,))])
    assert m[2].resets==0
    m = probe(source('lru'),[(dense,V,(49,48)),({k:None for k in dense},V,())])
    assert m[2].resets==1
    # A changing global threshold can make late filtering examine all rows.
    d = {k:dict(REQ[1],arrival=k,need=5) for k in range(256)}
    m = probe(source('fit'),[(d,dict(slots=2,budget=4),())])
    assert m[1].probes==256 and m[2].evals==256
    # A deleted ID can return with the same key while an old entry remains in the heap.
    m = probe(source('lru'),[(KV,V,(4,3)),({4:None},V,(3,)),({4:KV[4]},V,(4,3))])
    assert m[2].plan.guard=='HEAP' and m[2].pick(V)==(4,3)
    # Hit reservation must precede the eviction query.
    q = compile_source(source('lru'))
    live = physical(schedule(q,auto=True))
    live.update(KV)
    assert live.pick(dict(victims=1))==(4,)
    live.update({4:dict(KV[4],refs=1)})
    assert live.pick(dict(victims=1))==(3,)


def differential():
    srcs = [source(n) for n in ('fcfs','fit','small','lru','fifo','lfu')] + [
        'dispatch where ready == 1 and priority >= slots order by priority desc take 9;',
        'evict where last >= born and freq > victims order by last desc take 2;']
    report = []
    for src in srcs:
        rng = random.Random(50217)
        systems = runners(src)
        req = src.startswith('dispatch')
        count = 0
        for t in range(1000):
            size = 40 if t%100==0 else rng.randrange(5)
            delta = {}
            for k in rng.sample(range(48),size):
                if rng.random()<0.22: delta[k]=None
                elif req:
                    delta[k]=dict(ready=rng.randrange(2),need=rng.randrange(8),
                                  priority=rng.randrange(6),arrival=rng.randrange(6))
                else:
                    delta[k]=dict(pin=rng.randrange(2),refs=rng.randrange(3),freq=rng.randrange(8),
                                  born=rng.randrange(5),last=rng.randrange(8))
            g = dict(slots=rng.randrange(7),budget=rng.randrange(15)) if req else dict(victims=rng.randrange(6))
            outputs = []
            for m in systems:
                m.update(delta)
                outputs.append(m.pick(g))
                m.verify_index()
            if systems[2].plan.guard=='HEAP': assert systems[2].by_id==systems[1].by_id
            assert len(set(outputs))==1,(src,t,outputs)
            count += 1
        report.append(dict(source=src.strip(),iterations=count,seed=50217,builds=systems[2].rebuilds))
    return dump(report)


def ir_files():
    out = {}
    for name in ('fit','small','lru','fcfs','fifo','lfu'):
        src = source(name)
        q = compile_source(src)
        opt = schedule(q,auto=True)
        if opt.guard=='HEAP': out[name+'.generated.py'] = emit(opt)
        out[name+'.before.ir'] = schedule(q,False).render()
        out[name+'.after.ir'] = schedule(q,auto=True).render()
        out[name+'.txt'] = repr(list(scan(src)))+'\n'+repr(Parser(src).program())+'\n'+repr(q)+'\n'
    return {k:v.encode('utf8') for k,v in out.items()}


if __name__=='__main__':
    if not __debug__: raise RuntimeError('Run without -O')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--emit', action='store_true')
    a = p.parse_args()
    files = {'selection.csv':fixed(),'mutations.csv':differential(),**ir_files()}
    examples()
    for rel,buf in files.items():
        if a.emit: (OUT/rel).write_bytes(buf)
        else: assert (OUT/rel).read_bytes()==buf,rel
    print(len(CASES),'explicit programs, boundary sequences and 8000 mutations passed')
