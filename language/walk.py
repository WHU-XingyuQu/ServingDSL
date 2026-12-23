"""Replay the examples of sections 2-7 against the unmodified selector compiler."""
from pathlib import Path
from dataclasses import asdict
import argparse
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0,str(ROOT/'check'))
from selector import scan, Parser, compile_source, schedule
from runtime import physical
from heap_backend import emit
from selection_tests import REQ, KV

def read(name):
    return (ROOT/'policies'/(name+'.dsl')).read_text(encoding='utf8')

D, E = read('fit'),read('lru')
sources = {
    'D0':read('fcfs'),
    'D':D,
    'Dlt':D.replace('<=','<'),
    'Dn':D.replace('take','order by need asc take'),
    'E':E,
    'Ev':E.replace('order','where freq <= victims order'),
    'Ep':'evict where pin == 1 take victims;\n',
}
budgets = (3,5,6)
answers = {
    'D0':[(),(1,),(1,)], 'D':[(2,3),(1,),(1,)],
    'Dlt':[(2,3),(2,3),(1,)], 'Dn':[(3,2),(3,2),(3,2)],
    'E':[(4,),(4,3),(3,)], 'Ev':[(3,),(3,),(3,)], 'Ep':[(),(),()]
}
bad = {
    'evict where refs = 0 take 2;':'1:18 E01 illegal character =',
    'dispatch order by need take 2;':'1:24 E02 expected asc or desc',
    'dispatch where refs == 0 take 1;':'1:16 E03 out of scope refs',
    'dispatch where need <= slots take 1;':'1:24 E08 expected cost',
    'dispatch take budget;':'1:15 E09 expected slots',
}

def render(ids):
    return '$('+','.join(map(str,ids))+')$' if ids else r'$\langle\,\rangle$'

def build():
    # Same field values as the original fixed tests. Keep arrival order for the fast path.
    rq = {i:REQ[i] for i in (4,1,2,3)}
    traces = {'requests':rq,'blocks':KV,'examples':{},'errors':{}}
    files = {}
    for name,src in sources.items():
        q = compile_source(src)
        tokens = list(scan(src))
        tree = Parser(src).program()
        full = schedule(q,False)
        auto = schedule(q,auto=True)
        entry = dict(source=src,tokens=[asdict(x) for x in tokens],ast=asdict(tree),
                     logical=asdict(q),index_fields=sorted(auto.watch),
                     full=full.render(),optimized=auto.render(),calls=[])
        traces['examples'][name] = entry
        if name in ('D','E'):
            label = {'D':'fit','E':'lru'}[name]
            for suffix,v in [('before.ir',full.render()),('after.ir',auto.render())]:
                assert (ROOT/'artifacts'/(label+'.'+suffix)).read_text(encoding='utf8')==v
        if name=='E':
            assert emit(auto)==(ROOT/'artifacts/lru.generated.py').read_text(encoding='utf8')
        models = [physical(plan) for plan in (full,schedule(q),auto)]
        if q.action=='dispatch':
            events = [(rq if j==0 else {},dict(slots=2,budget=b)) for j,b in enumerate(budgets)]
        else:
            events = [(KV,dict(victims=1)),({},dict(victims=2)),
                      ({4:dict(KV[4],refs=1)},dict(victims=1))]
        for (writes,g),expected in zip(events,answers[name],strict=True):
            values = []
            for vm in models:
                vm.update(writes)
                values.append(vm.pick(g))
                vm.verify_index()
            assert values==[expected]*3,(name,expected,values)
            entry['calls'].append(dict(writes=writes,env=g,output=values[-1]))
        print(name,src.strip())
        if name in ('D','E'):
            print('TOKENS',' '.join(f'{t.kind}({t.text})@{t.line}:{t.col}' for t in tokens))
            print(tree)
            print(q)
            print(full.render()+'->\n'+auto.render(),end='')
        print('RESULTS',[x['output'] for x in entry['calls']])
    for src,msg in bad.items():
        try: compile_source(src)
        except ValueError as error:
            assert str(error)==msg,(src,error)
            traces['errors'][src]=str(error)
        else: raise AssertionError(src)
        print(src,'->',msg)
    table = []
    for j,b in enumerate(budgets):
        ids = [traces['examples'][name]['calls'][j]['output'] for name in ('D0','D','Dlt','Dn')]
        table.append(' & '.join([str(b)]+[render(x) for x in ids])+r'\\')
    files['results.tex'] = '\n'.join(table)+'\n'
    files['trace.json'] = json.dumps(traces,indent=2,ensure_ascii=False)+'\n'
    return files

if __name__=='__main__':
    if not __debug__: raise RuntimeError('Run with assertions enabled.')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--emit',action='store_true',help='refresh only the files in language/')
    args = p.parse_args()
    for file,src in build().items():
        data = src.encode('utf8')
        if args.emit: (HERE/file).write_bytes(data)
        else: assert (HERE/file).read_bytes()==data,file
    print('Seven policies, 21 decisions across three plans and five diagnostics verified.')
