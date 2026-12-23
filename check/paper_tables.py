"""Rebuild the two paper tables from the archived, paired replay inputs."""
from collections import defaultdict
from pathlib import Path
from statistics import median
import argparse, csv
from replay import OUT

def csvrows(f):
    with (OUT/f).open(encoding='utf8') as fh: return list(csv.DictReader(fh))

NAMES = dict(fcfs='FCFS', lru='LRU', small='短项', fifo='FIFO',fit='过滤',lfu='LFU')
def render():
    data = defaultdict(dict)
    for r in csvrows('timings.csv'):
        key = (r['qps'],r['policy'],r['mode'])
        assert r['rep'] not in data[key]
        data[key][r['rep']] = int(r['ns'])
    assert len(data)==90 and all(set(v)==set(map(str,range(10))) for v in data.values())
    events = csvrows('events.csv')
    assert sum(int(r['calls']) for r in events)==24673
    assert len(events)==18 and len({(r['qps'],r['policy']) for r in events})==18
    work,timing = [],[]
    for r in events:
        q,name = r['qps'],r['policy']
        if q=='240':
            work.append(' & '.join([NAMES[name]]+[r[x] for x in ('calls','full','index','auto')])+r'\\')
        if name=='fcfs' and q!='45': timing.append(r'\midrule')
        t = [median(data[q,name,k].values())/1e6 for k in ('full','index','auto','special')]
        timing.append(' & '.join([q if name=='fcfs' else '',NAMES[name]]+[f'{v:.3f}' for v in t])+r'\\')
    return {'cpu.tex':timing,'work.tex':work}

if __name__=='__main__':
    if not __debug__: raise RuntimeError('Run without -O')
    p = argparse.ArgumentParser()
    p.add_argument('--emit',action='store_true')
    opts = p.parse_args()
    for f,rows in render().items():
        b = ('\n'.join(rows)+'\n').encode('utf8')
        if opts.emit: (OUT/f).write_bytes(b)
        else: assert (OUT/f).read_bytes()==b
    print('900 raw measurements, 18 decision streams and both generated tables verified.')
