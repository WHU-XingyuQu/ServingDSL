"""Physical operators for pure selectors. Inputs are complete row replacements or deletions."""
from bisect import bisect_left
from selector import CMP, ROWS, ENV, LIMIT, Plan, schedule, compile_source

def validate(values,schema):
    if values.keys()!=schema.keys(): raise ValueError('schema mismatch')
    for k,typ in schema.items():
        v = values[k]
        if type(v) is not int or v<0 or (typ=='flag' and v>1):
            raise ValueError('invalid '+k)


def compile_tests(tests,schema):
    out = []
    for p in tests:
        op = CMP[p.op]
        if isinstance(p.right,int):
            f = lambda row,g,k=p.left,v=p.right,c=op: c(row[k],v)
        elif p.right in schema:
            f = lambda row,g,k=p.left,r=p.right,c=op: c(row[k],row[r])
        else:
            f = lambda row,g,k=p.left,r=p.right,c=op: c(row[k],g[r])
        out.append(f)
    if len(out)==1: return out[0]
    def check(row,g):
        for op in out:
            if not op(row,g): return False
        return True
    return check


def physical(plan,*,dense=True,checked=True):
    if plan.guard=='HEAP':
        from heap_backend import BlockHeap
        return BlockHeap(plan,checked=checked)
    return Engine(plan,dense=dense,checked=checked)


class Engine:
    """One single-writer table per plan. update() and pick() are distinct barriers."""
    def __init__(self,plan:Plan,*,dense=True,checked=True):
        if plan.guard=='HEAP': raise ValueError('use physical() to instantiate a heap plan')
        self.plan = plan
        self.q = plan.query
        self.rows = {}
        self.index = []                 # sorted eligible (order,stable,id) tuples
        self.by_id = {}                 # old tuple for exact deletion
        self.local = compile_tests(plan.local,ROWS[self.q.action])
        self.late = compile_tests(plan.residual,ROWS[self.q.action])
        self.guard = plan.guard
        self.all_tests = compile_tests(self.q.tests,ROWS[self.q.action])
        self.dense = dense
        self.checked = checked
        self.evals = self.probes = self.rebuilds = self.moved = 0

    def build(self):
        self.by_id = {i:self.q.key(i,r) for i,r in self.rows.items() if self.local(r,None)}
        self.index = sorted(self.by_id.values())
        self.evals += len(self.rows)
        self.rebuilds += 1

    def update(self,delta):
        """Input dictionary maps ID to a new record or None. Caller retains no mutable aliases."""
        if self.checked:
            for i,r in delta.items():
                if type(i) is not int or i<0: raise ValueError('invalid object id')
                if r is not None: validate(r,ROWS[self.q.action])
        rows = self.rows
        if self.guard:
            streaming = self.guard=='STREAM IF ORDERED'
            valid = True
            for i,r in delta.items():
                if r is None:
                    rows.pop(i,None)
                    continue
                if streaming and valid and rows:
                    if i in rows:
                        valid = r['arrival']==rows[i]['arrival']
                    else:
                        tail = next(reversed(rows))
                        valid = (rows[tail]['arrival'],tail)<(r['arrival'],i)
                rows[i] = r.copy()
            if not valid or (not streaming and len(rows)>8):
                self.guard = ''
                self.build()
            return
        # Cross-over heuristic, not required for correctness.
        bulk = self.plan.indexed and self.dense and 2*len(delta)>max(32,len(rows))
        if bulk or not self.plan.indexed:
            for i,r in delta.items():
                if r is None: rows.pop(i,None)
                else: rows[i] = r.copy()
            if bulk: self.build()
            return
        for i,r in delta.items():
            old = rows.get(i)
            if r is None:
                if old is None: continue
                del rows[i]
            else:
                rows[i] = r.copy()
                if old is not None and all(old[k]==r[k] for k in self.plan.watch):
                    continue
            prior = self.by_id.get(i)
            new = None
            if r is not None:
                self.evals += 1
                if self.local(r,None): new = self.q.key(i,r)
            if prior == new: continue
            if prior is not None:
                j = bisect_left(self.index,prior)
                if self.index[j]!=prior: raise RuntimeError('inconsistent index')
                self.moved += len(self.index)-j-1
                self.index.pop(j)
                del self.by_id[i]
            if new is not None:
                j = bisect_left(self.index,new)
                self.moved += len(self.index)-j
                self.index.insert(j,new)
                self.by_id[i] = new

    def pick(self,env):
        q = self.q
        if self.checked: validate(env,ENV[q.action])
        cap = env[LIMIT[q.action]]
        if isinstance(q.limit,int): cap = min(q.limit,cap)
        if not cap: return ()
        if self.guard=='STREAM IF ORDERED':
            chosen = []
            budget = env['budget']
            for i,r in self.rows.items():
                self.evals += 1
                if not self.all_tests(r,env): continue
                self.probes += 1
                if r['need']>budget: break
                budget -= r['need']
                chosen.append(i)
                if len(chosen)==cap: break
            return tuple(chosen)
        if self.guard:
            self.evals += len(self.rows)
            keys = sorted(q.key(i,r) for i,r in self.rows.items() if self.all_tests(r,env))
        elif self.plan.indexed:
            keys = self.index
        else:
            self.evals += len(self.rows)
            keys = sorted(q.key(i,r) for i,r in self.rows.items() if self.local(r,env))
        budget = env.get('budget')
        chosen = []
        for _,_,i in keys:
            self.probes += 1
            r = self.rows[i]
            if not self.guard and self.plan.residual and not self.late(r,env): continue
            if budget is not None:
                if r['need']>budget: break       # prefix stops, no implicit backfill
                budget -= r['need']
            chosen.append(i)
            if len(chosen)==cap: break
        return tuple(chosen)

    def verify_index(self):
        if self.guard=='STREAM IF ORDERED':
            assert list(self.rows)==sorted(self.rows,key=lambda i:(self.rows[i]['arrival'],i))
        elif self.guard:
            assert len(self.rows)<=8
        elif self.plan.indexed:
            wanted = {i:self.q.key(i,r) for i,r in self.rows.items() if self.local(r,None)}
            assert self.by_id==wanted and self.index==sorted(wanted.values())


def engines(src):
    q = compile_source(src)
    return [Engine(schedule(q,indexed)) for indexed in (False,True)]
