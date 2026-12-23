"""Small deterministic checks for the example in the appendix."""
from example import IR,demonstrate
from score import Parser,lex,lower,reads,execute

def run(s):
    return execute(lower(Parser(s).program()),2,[dict(g=3,a=1,cand=2)])

def check():
    result=demonstrate()
    accepted=[
        ('precedence',run('score = 2+3*4;'),14),
        ('parentheses',run('score = (2+3)*4;'),20),
        ('decimal',run('score = 0.5*n;'),1),
        ('average',run('score = mean(g+a);'),4),
        ('formula',execute(IR,2,[dict(g=3,a=1,cand=2)]),600003.5),
        ('dependencies',sorted(reads(IR)),['a','cand','g','n']),
        ('empty',execute(IR,2,[]),2),
        ('identifier',[(t.kind,t.text) for t in lex('mean2')][0],('ID','mean2')),
        ('two-docs',execute(IR,2,[dict(g=4,a=0,cand=1),dict(g=2,a=0,cand=1)]),50003.5),
        ('dirty',result[1],['x']),
        ('orders',(result[0][1],result[2][1]),(['x','y'],['y','x'])),
        ('hit',result[3]['verified_hits'],1)]
    invalid=[
        ('score = @;', '1:9 E01'),
        ('score = n', '1:10 E02'),
        ('score = mean(g;', '1:15 E02'),
        ('score = x;', '1:9 E03'),
        ('score = g;', '1:9 E04'),
        ('score = mean(mean(g));','1:14 E05'),
        ('score =\n  z;', '2:3 E03'),
        ('score = n; n','1:12 E02')]
    for i,(name,value,expected) in enumerate(accepted,1):
        assert value==expected,(name,value,expected)
        print(f'{i:02}',name,'OK',value)
    for i,(src,expected) in enumerate(invalid,len(accepted)+1):
        try:run(src)
        except ValueError as e:
            assert str(e).startswith(expected+' '),(src,str(e),expected)
            print(f'{i:02}',repr(src),'OK',e)
        else:raise AssertionError(src)
    print(f'{len(accepted)+len(invalid)} checks passed')

if __name__=='__main__':
    if not __debug__:raise RuntimeError('enable assertions')
    check()
