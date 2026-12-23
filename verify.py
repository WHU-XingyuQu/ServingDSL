"""Check the supplied aggregate data, tables, and diagrams. Python 3.10+."""
import re
import subprocess
import sys
from pathlib import Path
from statistics import median

from plot import data, generate

ROOT = Path(__file__).resolve().parent


def compact(s):
    return re.sub(r'\s+', '', s).replace(r'\,','').replace(r'\%','%').replace('$','')


paper = compact(''.join(p.read_text(encoding='utf-8') for p in sorted((ROOT/'sections').glob('*.tex'))))


def row(*cells):
    text = '&'.join(str(v) for v in cells)
    assert compact(text) in paper, text


def values(*items):
    for value in items:
        assert str(value) in paper, value


def check_initial():
    first = {r['run']:r for r in data('initial')}
    long = first['longT/0']
    assert (long['n'], long['short']) == ('2048','2034')
    values(round(float(long['wall_s']), 2), round(float(long['rebuild_ms'])/1000, 2),
           round(float(long['rebuild_on_complete_ms'])/1000, 2),
           f"{float(long['rebuild_pct']):.2f}%")
    for i in (1,2):
        item = first[f'sweepT/{i}']
        values(item['backlog'], item['rebuild_n'], f"{float(item['reclaim_ms']):.2f}",
               round(1000*float(item['rebuild_ms'])/int(item['rebuild_n']), 1))
    tracks = [r for r in data('audit_breakdown') if r['run']=='shadowT/2']
    event = next(r for r in tracks if r['axis']=='event' and r['group']=='completion')
    scores,misses,n = (int(event[k]) for k in ('scores','miss','states'))
    values(n, scores, misses, round(scores/n,1), round(misses/n,1), f"{100*(1-misses/scores):.2f}%")
    groups = [r for r in tracks if r['axis']=='buckets']
    assert len(groups)==4
    for r in groups:
        row(r['states'], f"{100*int(r['reused'])/int(r['scores']):.2f}%",
            f"{100*(1-float(r['inc_ms'])/float(r['full_ms'])):.2f}%")


def check_live():
    live = {r['run']:r for r in data('runs')}
    paired = [p for p in data('pairs') if p['arm']=='I']
    def pair(tag,mode='light'):
        (p,) = [r for r in paired if r['tag']==tag and r['mode']==mode]
        return p
    for p in paired:
        a,b = live[p['a']],live[p['b']]
        assert a['arm']=='A' and b['arm']=='I'
        for k in ['gpu','n','target','workload','stimulus','mode','kv_gib','steps','setup_n']:
            assert a[k] == b[k], (k, p['a'], p['b'])
        for name,key,kind in [('gain_pct','wall_s',0),('combined_gain_pct','combined_s',0),
                              ('ttft99_drop_pct','ttft99_s',1)]:
            x,y = float(a[key]),float(b[key])
            pct = (1-y/x if kind else x/y-1)*100
            assert abs(float(p[name])-pct)<1e-5, (p['a'],pct,p[name])
    for key in ('selZ/1','selZ/2','selN/1','selN/2'):
        values(f"{float(live[key]['rebuild_pct']):.2f}%")
    cold,warm = pair('cold'),pair('warm1k')
    for metric,suffix in [('token_hit_pct','%'),('forward_s',''),('rebuild_s',''),('wall_s','')]:
        row(*(f"{float(live[p['a']][metric]):.2f}{suffix}" for p in (cold,warm)))
    row(*(f"{float(p['B_wall_s']):.2f}" for p in (cold,warm)))
    row(*(f"{float(p['gain_pct']):.2f}%" for p in (cold,warm)))
    values(f"{float(warm['combined_gain_pct']):.2f}%")
    a,b = live['fixed/0'],live['fixed/1']
    assert a['prefill_sha']==b['prefill_sha'] and a['prefill_n']==b['prefill_n']=='119'
    assert a['output_sha']==b['output_sha']
    for k in ('rebuild_s','gap_s','forward_s','wall_s'):
        x,y = float(a[k]),float(b[k])
        row(f'{x:.3f}',f'{y:.3f}',f'{x-y:.3f}')
    values(b['scorer_calls'],b['reused'],f"{float(a['rebuild_pct']):.2f}%",
           f"{float(b['rebuild_pct']):.2f}%",f"{float(pair('fixed','bare')['gain_pct']):.2f}%")
    for rate in (45,90,240):
        group = [p for p in paired if float(p['target'])==rate]
        def med(key):
            return median(float(p[key]) for p in group)
        row(rate,len(group),f"{med('A_throughput'):.2f}",f"{med('B_throughput'):.2f}",
            f"{med('A_ttft99_s'):.3f}",f"{med('B_ttft99_s'):.3f}")
        if rate==240:
            assert len(group)==4 and sum(int(r['changed_outputs']) for r in group)==10
            assert {(r['gpu'],r['order']) for r in group}=={(g,o) for g in '01' for o in ('AI','IA')}
            for p in group:
                values(f"{float(p['gain_pct']):.2f}%")
            for k in ('gain_pct','combined_gain_pct','ttft99_drop_pct'):
                values(f'{med(k):.2f}%')
                print('240 QPS',k,f'{med(k):.2f}%')
    v = [r for r in live.values() if r['arm']=='V']
    assert len(v)==4
    values(sum(int(r['verified_hits']) for r in v),sum(int(r['verified_orders']) for r in v))
    p = pair('anchor')
    assert float(p['gain_pct'])<0
    values(f"{-float(p['gain_pct']):.2f}%", f"{float(p['A_throughput']):.2f}",
           f"{float(p['B_throughput']):.2f}")
    assert [r['different_responses'] for r in data('anchor_stability')[:2]]==['45','47']
    same = [int(r['changed_outputs']) for r in data('same_gpu_repeats') if r['same_implementation']=='True']
    assert sorted(same)==[1,1,2,2]


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run Python without -O')
    for f in ('example','tests'):
        subprocess.run([sys.executable,'-B',f'check/{f}.py'],cwd=ROOT,check=True)
    check_initial()
    check_live()
    for name,src in generate():
        assert (ROOT/'figures'/(name+'.tex')).read_text(encoding='utf-8')==src
    print('Aggregate checks and both figures passed.')
