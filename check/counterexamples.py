"""Reproduce the diagnostic cases in Section 10 without a GPU or a policy edit."""
import example
from plans import Group, Machine, demo
from score import Parser,lower,reads


def diagnose():
    # Substitute the offline scorer only for the duration of the example.
    old = example.IR
    try:
        example.IR = lower(Parser('score = n;').program())
        _,dirty,_,stats=example.demonstrate()
        assert reads(example.IR)=={'n'} and dirty==['x'] and stats['reused']==1
    finally:
        example.IR=old
    proj=demo('score = n;')['completion']
    assert proj['optimized']['values']=={'X':2,'Y':3} and proj['valid']==['X','Y']
    print('n only: fixed invalidation reused 1, projected plan reused',len(proj['valid']))

    full=demo()
    before,after=full['completion'],full['smaller_batch']
    delta=before['optimized']['values']['Y']-after['optimized']['values']['Y']
    assert not after['dirty'] and after['valid']==['X'] and delta==50000
    print('capacity 3 -> 2: shared dirty set empty, Y changes by',delta)

    vm=Machine('score = mean(1);',{})
    s0=vm.step({'B':Group(1,(),())},{})
    s1=vm.step({'B':Group(1,('x',),())},{'x':(1,0)})
    assert vm.rule.domain and not vm.rule.fields and not s1['valid']
    assert s0['optimized']['values']['B']==0 and s1['optimized']['values']['B']==1
    print('mean(1): empty read set, domain changed, result 0 -> 1')

    vm=Machine('score = mean(cand);',{1:('x',),2:('x',)})
    start=vm.step({'B':Group(2,('x',),(1,2))},{'x':(2,0)})
    end=vm.step({'B':Group(2,('x',),(2,1))},{})
    assert not end['valid'] and start['full']['values']==end['full']['values']
    print('permuted IDs: same score, conservative re-evaluation')


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run with assertions enabled')
    diagnose()
