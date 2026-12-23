"""Independent program cases and seeded snapshot checks for the course report."""
import random
from pathlib import Path
from collections import Counter
import argparse
import csv
import io
from plans import Group,Machine,POLICY,demo,files
from score import Parser,lower,execute

ROOT = Path(__file__).resolve().parents[1]
# Each row supplies an entire program and its expected result, independent of the others.
CASES = [
 ('normal','score = 2+3*4;',14),
 ('normal','score = (2+3)*4;',20),
 ('normal','score = 0.5*n;',1),
 ('normal','score = mean(g+a);',4),
 ('normal','score = mean(cand);',2),
 ('normal','score = mean(n*g);',6),
 ('normal',POLICY,600003.5),
 ('normal','score = n + 0.5 * mean(g);',3.5),
 ('edge','score = mean(1);',0),
 ('edge','score = n+mean(a);',2),
 ('edge','score = 0;',0),
 ('edge','score = mean(g);',3),
 ('error','score = @;','1:9 E01'),
 ('error','score = n','1:10 E02'),
 ('error','score = mean(g;','1:15 E02'),
 ('error','score = mean2;','1:9 E03'),
 ('error','score = g;','1:9 E04'),
 ('error','score = mean(mean(g));','1:14 E05'),
 ('error','score =\n  z;','2:3 E03'),
 ('error','score = n; n','1:12 E02'),
 ('error','score = 1.;','1:10 E01'),
 ('error','score = '+'9'*310+' * 0;','1:9 E06'),
 ('error','score = '+'('*400+'n'+')'*400+';','1:73 E07'),
 ('error','score = '+'+'.join(['1']*256)+';','1:519 E07'),
]
def tests():
    assert len({s for _,s,_ in CASES})==len(CASES)
    result=[]
    for i,(kind,source,want) in enumerate(CASES,1):
        docs=[dict(g=3,a=1,cand=2)]
        if i in (9,10):
            docs=[]
        if i==12:
            docs=[dict(g=4,a=0,cand=1),dict(g=2,a=0,cand=1)]
        try:
            got=execute(lower(Parser(source).program()),2,docs)
        except ValueError as exc:
            got=' '.join(str(exc).split()[:2])
        assert got==want,(i,got,want)
        result.append([i,kind,source,2,repr(docs),want,got])
    return result

# Synthetic events isolate compiler behavior. These are not workload traces.
def experiment():
    streams = [POLICY,'score = n;','score = mean(1);','score = mean(g);',
               'score = mean(a);','score = mean(cand);']
    profiles=[(),('x',),('y',),('x','y'),('y','x'),('y','z')]
    names='ABCDEFGH'
    refs={(b,p,i):docs for b in names for p,docs in enumerate(profiles) for i in range(4)}
    machines=[Machine(s,refs) for s in streams]
    stats=[Counter() for _ in streams]
    state={b:[j%6,1+j%4] for j,b in enumerate(names)}
    rng=random.Random(42)
    active=dict(x=1,y=1,z=0)
    last={}
    capacity=2
    for t in range(1000):
        b=rng.choice(names)
        mode=t%5
        if mode==0:
            capacity=rng.randrange(1,5)
        elif mode==1:
            state[b][0]=rng.randrange(len(profiles))
        elif mode==2:
            state[b][1]=rng.randrange(5)
        elif mode==3:
            active[rng.choice('xyz')]=rng.randrange(4)
        else:
            state[b][1]=0 if state[b][1] else 2
        groups={b:Group(n, profiles[p],tuple((b,p,j) for j in range(min(capacity,n))))
                    for b,(p,n) in state.items() if n}
        counts={d:(active[d]+sum(v.n for v in groups.values() if d in v.docs),active[d]) for d in active}
        writes={d:v for d,v in counts.items() if last.get(d)!=v}
        last=counts
        for j,vm in enumerate(machines):
            step=vm.step(groups,writes)
            got=step['optimized']['values']
            for key,group in groups.items():
                def avg(fn):
                    return sum(fn(d) for d in group.docs)/len(group.docs) if group.docs else 0
                # Independent formula oracle for these profiles: all chosen requests in
                # one group have the group's full ordered document list.
                expected=[group.n+0.5*avg(lambda d:counts[d][0]+1000000*counts[d][1]+100000*len(group.chosen)),
                          group.n,int(bool(group.docs)),avg(lambda d:counts[d][0]),
                          avg(lambda d:counts[d][1]),len(group.chosen) if group.docs else 0][j]
                assert got[key]==expected,(t,j,key,expected,got[key])
            stats[j].update(events=1,calls=len(groups),reused=len(step['valid']),
                            full_ops=step['full']['stack_ops'],optimized_ops=step['optimized']['stack_ops'])
    return [[s,r['events'],r['calls'],r['reused'],r['full_ops'],r['optimized_ops']] for s,r in zip(streams,stats)]

def table(head,rows):
    buf=io.StringIO(newline='')
    w=csv.writer(buf,lineterminator='\n')
    w.writerow(head.split());w.writerows(rows)
    return buf.getvalue()

def check(emit=False):
    result=files()
    fixed=demo()
    assert fixed['completion']['optimized']['values']=={'X':100003.,'Y':150004.5}
    assert fixed['initial']['full']['order']==['X','Y']
    assert fixed['completion']['optimized']['order']==['Y','X']
    assert fixed['completion']['optimized']['stack_ops']==14
    assert fixed['completion']['full']['stack_ops']==28
    assert fixed['smaller_batch']['optimized']['values']['Y']==100004.5
    assert demo('score = n;')['completion']['valid']==['X','Y']
    rows=tests()
    result['cases.csv']=table('id kind program n documents expected actual',rows)
    print(len(rows),'distinct programs passed')
    metrics=experiment()
    result['differential.csv']=table('program events calls reused full_stack_ops optimized_stack_ops',metrics)
    print(result['differential.csv'])
    for name,body in result.items():
        p=ROOT/'artifacts'/name
        if emit:
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(body.encode('utf-8'))
        else:
            assert p.read_bytes()==body.encode('utf-8'),name
    print('Artifact generation complete' if emit else 'All five compiler artifacts match.')

if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--emit',action='store_true')
    check(parser.parse_args().emit)
