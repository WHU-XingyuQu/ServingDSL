"""Generate the block-local specialization. Only checked names/operators and ints are emitted."""
from heapq import heappush, heappop, heapify
from functools import lru_cache
from selector import ROWS, CMP


def emit(plan):
    q = plan.query
    if q.action!='evict' or plan.guard!='HEAP' or plan.residual or plan.local!=q.tests:
        raise ValueError('not a block-local plan')
    def field(x):
        if type(x) is not str or x not in ROWS['evict']: raise ValueError('bad field')
        return 'r['+repr(x)+']'
    def test(p):
        if type(p.op) is not str or p.op not in CMP: raise ValueError('bad comparison')
        right = str(p.right) if type(p.right) is int else field(p.right)
        return field(p.left)+' '+p.op+' '+right
    predicate = ' and '.join(test(p) for p in plan.local)
    order = ('-' if q.desc else '')+field(q.order)
    # Mutable state consists only of keys. A new tuple object doubles as a version tag.
    return f"""def update(self, delta):
    heap, live = self.heap, self.by_id
    if (len(delta) >= 32 and self.cover
            and live and live.keys() <= delta.keys()):
        heap.clear()
        live.clear()
        self.resets += 1
    tested = 0
    for i, r in delta.items():
        if r is not None:
            tested += 1
            if {predicate}:
                key = ({order}, r['born'], i)
                if live.get(i) != key:
                    live[i] = key
                    push(heap, key)
                continue
        live.pop(i, None)
    self.evals += tested
    if len(heap) > 2*len(live)+32:
        heap[:] = live.values()
        heapify(heap)
        self.rebuilds += 1
"""


@lru_cache(maxsize=128)
def specialize(plan):
    namespace = {'__builtins__':{},'push':heappush,'heapify':heapify,'len':len}
    exec(compile(emit(plan),'<evict>','exec'),namespace)
    return namespace['update']


class BlockHeap:
    def __init__(self,plan,checked=True):
        from runtime import validate
        self.validate = validate
        self.plan = plan
        self.checked = checked
        self.heap,self.by_id = [],{}
        self.evals = self.probes = self.rebuilds = self.moved = 0
        self.cover, self.resets = True, 0
        self.apply = specialize(plan)
        if not checked: self.update = self.apply.__get__(self)

    def update(self,delta):
        for i,r in delta.items():
            if type(i) is not int or i<0: raise ValueError('invalid object id')
            if r is not None: self.validate(r,ROWS['evict'])
        self.apply(self,delta)

    def pick(self,env):
        if self.checked: self.validate(env,{'victims':'count'})
        k = env['victims']
        limit = self.plan.query.limit
        if type(limit) is int: k = min(k,limit)
        if not k: return ()
        heap,live = self.heap,self.by_id
        # Fast path for one victim. A read does not release the block.
        if k==1:
            while heap:
                t = heap[0]
                self.probes += 1
                if live.get(t[2]) is t: return (t[2],)
                heappop(heap)
            return ()
        out = []
        while heap and len(out)<k:
            t = heappop(heap)
            self.probes += 1
            if live.get(t[2]) is t: out.append(t)
        for t in out: heappush(heap,t)
        return tuple(t[2] for t in out)

    def verify_index(self):
        keys = [t for t in self.heap if self.by_id.get(t[2]) is t]
        assert sorted(keys)==sorted(self.by_id.values())
        assert len(self.heap)<=2*len(self.by_id)+32
        assert all(self.heap[(j-1)//2]<=self.heap[j] for j in range(1,len(self.heap)))
