"""Controlled write-density experiment for fixed-capacity LRU decisions."""
import argparse, csv, gc, random
from time import perf_counter_ns
from statistics import median
from replay import Event, OUT, ROOT, make, dump, replay

SIZES = (1,4,16,64,128,256)
N = 256
STEPS = 256
MODES = ('full','lazy','auto','special')

def instance(mode):
    m = make('lru','auto' if mode=='lazy' else mode)
    if mode=='lazy': m.cover = False
    return m

def generate(u):
    # Change only u. For every epoch the smaller sample is a prefix of the larger one.
    rng = random.Random(42)
    rows = {k:dict(refs=0,pin=0,born=k,last=k,freq=1) for k in range(N)}
    trace = [Event(rows.copy(),None,())]
    for t in range(STEPS):
        perm = list(range(N))
        rng.shuffle(perm)
        updates = {i:dict(rows[i],last=N+t) for i in perm[:u]}
        rows.update(updates)
        winner = min(range(N),key=lambda i:(rows[i]['last'],i))
        trace.append(Event(updates,dict(victims=1),(winner,)))
    return trace


def check(u,trace):
    a = {}
    for mode in MODES:
        m = instance(mode)
        replay(m,trace,True)
        if mode=='lazy':
            m.verify_index()
            assert m.resets==0
            a['lazy_probes'] = m.probes
        if mode=='auto':
            m.verify_index()
            a.update(evals=m.evals,probes=m.probes,rebuilds=m.rebuilds,resets=m.resets)
            assert m.resets==(256 if u==256 else 0)
            assert m.evals==N+u*STEPS
        if mode=='full': assert m.evals==STEPS*N
    return dict(writes=u,**a)


def measure(u,trace):
    rows = []
    for j in range(-1,8):
        for mode in MODES[j%4:]+MODES[:j%4]:
            m = instance(mode)
            gc.disable()
            try:
                start = perf_counter_ns()
                replay(m,trace)
                dt = perf_counter_ns()-start
            finally: gc.enable()
            if j>=0: rows.append(dict(writes=u,mode=mode,rep=j,ns=dt))
    return rows


def table(info,times):
    lines = []
    assert len(times)==192
    for r in info:
        u = r['writes']
        samples = [[s for s in times if int(s['writes'])==u and s['mode']==mode] for mode in MODES]
        assert all(sorted(int(x['rep']) for x in group)==list(range(8)) for group in samples)
        med = [median(int(x['ns']) for x in group)/1e6 for group in samples]
        lines.append(' & '.join([str(u),str(r['resets'])]+[f'{t:.2f}' for t in med]+[f'{med[0]/med[2]:.2f}'])+r'\\')
    return ('\n'.join(lines)+'\n').encode()


if __name__=='__main__':
    if not __debug__: raise RuntimeError('Run without -O')
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument('--emit',action='store_true')
    opts.add_argument('--measure',action='store_true')
    args = parser.parse_args()
    stats,times = [],[]
    for u in SIZES:
        trace = generate(u)
        stats.append(check(u,trace))
        if args.emit or args.measure: times += measure(u,trace)
    if not times:
        with (OUT/'density-times.csv').open(encoding='utf8') as f: times = list(csv.DictReader(f))
    tab = table(stats,times)
    print(tab.decode())
    for name,contents in [('density.csv',dump(stats)),('density-times.csv',dump(times)),('density.tex',tab)]:
        if args.emit or args.measure:
            directory = OUT if args.emit else ROOT/'tmp'
            directory.mkdir(exist_ok=True)
            (directory/name).write_bytes(contents)
        else: assert (OUT/name).read_bytes()==contents
    print('1536 decision epochs and 192 timing samples checked.')
