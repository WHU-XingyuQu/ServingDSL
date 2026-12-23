# 核心代码片段

[返回项目](../README.md) · [完整测试用例](tests.md)

以下片段按编译和执行顺序摘自仓库。每段标题链接到对应源文件的行号。可先在根目录执行以下命令，查看从词素、AST 到执行计划的完整输出。

~~~sh
python -B check/selector.py --file policies/lru.dsl
python -B check/selector.py --file check/score.expr
python -B language/derivation.py
~~~

## 1　选择语句的词法与语法分析

扫描器按行列记录词素的位置。递归下降分析器按固定子句顺序匹配输入，用循环解析合取条件，在分号后要求文件结束。

[check/selector.py · L24–42](../check/selector.py#L24-L42)

~~~python
def scan(src):
    i = 0
    line = col = 1
    for match in PAT.finditer(src):
        s = match[0]
        if s[0] not in ' \t\r\n':
            if s in WORDS or s == ';': k = s
            elif s in CMP: k = 'CMP'
            elif s[0] in '0123456789': k = 'INT'
            elif s[0].isascii() and (s[0].isalpha() or s[0]=='_'): k = 'ID'
            else: reject(Token('?',s,line,col),'E01','illegal character '+s)
            i += 1
            t = Token(k,s,line,col)
            if i > 512: reject(t,'E07','token limit 512')
            yield t
        for c in s:
            if c=='\n': line,col = line+1,1
            else: col += 1
    yield Token('EOF','',line,col)
~~~

[check/selector.py · L65–84](../check/selector.py#L65-L84)

~~~python
    def program(self):
        action = self.take('dispatch','evict')
        tests = []
        if self.t.kind=='where':
            self.take('where')
            while True:
                tests.append((self.take('ID'),self.take('CMP'),self.take('ID','INT')))
                if self.t.kind!='and': break
                self.take('and')
        key,desc = None,False
        if self.t.kind=='order':
            self.take('order')
            self.take('by')
            key = self.take('ID')
            desc = self.take('asc','desc').text=='desc'
        self.take('take')
        cap = self.take('ID','INT')
        self.take(';')
        self.take('EOF')
        return Query(action,tuple(tests),key,desc,cap)
~~~

## 2　作用域、类型检查与计划选择

`dispatch` 与 `evict` 各自绑定记录字段和环境参数。`need` 的类型为代价，`slots` 为数量，因此 `dispatch where need <= slots take 1;` 在第 1 行第 24 列报 E08。编译器将依赖环境参数的谓词留到查询时检查，把局部谓词及排序键读到的字段加入维护集合。

[check/selector.py · L150–173](../check/selector.py#L150-L173)

~~~python
def analyze(tree):
    a = tree.verb.text
    row,env = ROWS[a],ENV[a]
    def lookup(t,scope):
        if t.text not in scope: reject(t,'E03','out of scope '+t.text)
        return scope[t.text]
    tests = [Test(*guard) for guard in BASE[a]]
    for x,op,y in tree.predicates:
        typ = lookup(x,row)
        if y.kind=='ID':
            if lookup(y,row|env)!=typ: reject(y,'E08','expected '+typ)
            value = y.text
        else:
            value = literal(y)
            if typ=='flag' and value>1: reject(y,'E08','expected 0 or 1')
        tests.append(Test(x.text,op.text,value))
    if tree.order: lookup(tree.order,row)
    t = tree.limit
    if t.kind=='INT': cap = literal(t)
    else:
        lookup(t,env)
        if t.text!=LIMIT[a]: reject(t,'E09','expected '+LIMIT[a])
        cap = t.text
    return Logical(a,tuple(tests),tree.order.text if tree.order else STABLE[a],tree.desc,cap)
~~~

[check/selector.py · L176–190](../check/selector.py#L176-L190)

~~~python
def schedule(q,indexed=True,*,auto=False):
    """Move only row-local predicates into the maintained index."""
    local,late = [],[]
    for t in q.tests:
        (late if indexed and t.right in ENV[q.action] else local).append(t)
    watch = set(q.key_fields)
    for p in local:
        watch.add(p.left)
        if p.right in ROWS[q.action]: watch.add(p.right)
    guard = ''
    if auto and indexed and q.action=='dispatch':
        guard = 'STREAM IF ORDERED' if q.order=='arrival' and not q.desc else 'SCAN IF PEAK<=8'
    if auto and indexed and q.action=='evict' and not late:
        guard = 'HEAP'
    return Plan(q,tuple(local),tuple(late),frozenset(watch) if indexed else frozenset(),indexed,guard)
~~~

## 3　从 LRU 策略到增量维护函数

引用计数和固定标志决定回收资格，最近访问时间决定主排序键。更新函数只处理本轮写入的块。`born` 和块编号用于稳定地处理并列。下列函数依赖执行环境绑定的 `push` 和 `heapify`。

[policies/lru.dsl · L1–1](../policies/lru.dsl#L1-L1)

~~~text
evict order by last asc take victims;
~~~

[artifacts/lru.before.ir · L1–5](../artifacts/lru.before.ir#L1-L5)

~~~text
SOURCE evict
SCAN
FILTER refs==0 & pin==0
SORT last,born,id
TAKE victims
~~~

[artifacts/lru.after.ir · L1–5](../artifacts/lru.after.ir#L1-L5)

~~~text
SOURCE evict
RESET IF COVERED (min 32)
HEAP refs==0 & pin==0
KEY last,born,id
TAKE victims
~~~

[artifacts/lru.generated.py · L1–23](../artifacts/lru.generated.py#L1-L23)

~~~python
def update(self, delta):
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
            if r['refs'] == 0 and r['pin'] == 0:
                key = (r['last'], r['born'], i)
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
~~~

## 4　从聚合表达式到增量 IR

`lower` 按后序生成栈指令，`reads` 递归收集聚合体中的字段。`mean(1)` 虽不读取字段，空文档序列与非空序列的结果仍不同，因此复用键还必须记录遍历域。

[check/score.py · L85–99](../check/score.py#L85-L99)

~~~python
def lower(node, inside=False):
    t = node.op
    if t.kind == 'ID':
        if t.text not in SYMBOL: reject(t,'E03','unknown '+t.text)
        if SYMBOL[t.text]=='doc' and not inside: reject(t,'E04','outside mean')
        return (('LOAD',t.text),)
    if t.kind == 'NUM':
        value = float(t.text)
        if not isfinite(value): reject(t,'E06','non-finite literal')
        return (('CONST',value),)
    if t.kind == 'mean':
        if inside: reject(t,'E05','nested mean')
        return (('MEAN',lower(node.children[0],True)),)
    left,right = node.children
    return lower(left,inside)+lower(right,inside)+(({'*':'MUL','+':'ADD'}[t.kind],None),)
~~~

[check/score.py · L101–106](../check/score.py#L101-L106)

~~~python
def reads(ir):
    names=set()
    for op,x in ir:
        if op=='LOAD': names.add(x)
        if op=='MEAN': names.update(reads(x))
    return names
~~~

[check/plans.py · L21–33](../check/plans.py#L21-L33)

~~~python
@dataclass(frozen=True)
class PlanRule:
    fields: frozenset
    domain: bool

    @classmethod
    def from_ir(cls, ir):
        return cls(frozenset(reads(ir)), any(op == 'MEAN' for op, _ in ir))

    def key(self, b):
        return (b.n if 'n' in self.fields else None,
                b.docs if self.domain else None,
                b.chosen if 'cand' in self.fields else None)
~~~

[check/plans.py · L40–43](../check/plans.py#L40-L43)

~~~python
def rewrite(plan, reusable):
    """Substitute only valid calls. Sorting stays in the plan."""
    return tuple(('REUSE', b) if op == 'EVAL' and b in reusable else (op, b)
                 for op, b in plan)
~~~

[check/plans.py · L92–124](../check/plans.py#L92-L124)

~~~python
    def step(self, groups, writes):
        """Apply an atomic event, produce two runnable plans and check their results."""
        dirty = set()
        for d,pair in writes.items():
            old = self.shared.get(d)
            for pos,field in enumerate(('g','a')):
                if field in self.rule.fields and (old is None or old[pos] != pair[pos]):
                    dirty.update(self.index.get(d,()))
            self.shared[d] = tuple(pair)
        keys = {k:self.rule.key(b) for k,b in groups.items()}
        valid = {k for k in keys if k in self.cache and k not in dirty and self.cache[k][0] == keys[k]}
        original = full_plan(groups)
        optimized = rewrite(original, valid)
        # Both read the same pre-event cache and post-write state. Commit only afterwards.
        ref = self.interpret(original, groups)
        result = self.interpret(optimized, groups)
        assert ref['values'] == result['values'] and ref['order'] == result['order']
        if self.rule.fields & {'g','a'}:
            for k in self.last_docs.keys() | groups.keys():
                prev = self.last_docs.get(k,())
                now = groups[k].docs if k in groups else ()
                if prev == now:
                    continue
                for d in prev:
                    self.index[d].discard(k)
                    if not self.index[d]:
                        del self.index[d]
                for d in now:
                    self.index[d].add(k)
            self.last_docs = {k:b.docs for k,b in groups.items()}
        self.cache = {k:(keys[k],result['values'][k]) for k in keys}
        return dict(dirty=sorted(dirty),valid=sorted(valid),before=render(original),
                    after=render(optimized),full=ref,optimized=result)
~~~

请求完成时，文档 x 的计数改变，只有 X 组失效。Y 组直接读取缓存的聚合值，两组仍需重新排序。全量与增量计划分别执行 28 条和 14 条栈指令，结果均为 Y 在 X 之前。

[check/score.expr · L1–1](../check/score.expr#L1-L1)

~~~text
score = n + 0.5 * mean(g + 1000000 * a + 100000 * cand);
~~~

[artifacts/before.ir · L1–3](../artifacts/before.ir#L1-L3)

~~~text
EVAL X
EVAL Y
SORT
~~~

[artifacts/after.ir · L1–3](../artifacts/after.ir#L1-L3)

~~~text
EVAL X
REUSE Y
SORT
~~~

## 5　在线调度器中的复用检查

L40 实验在宿主调度器中手工实现固定策略的复用条件。命中要求该组未被标记为脏，且组大小、文档和候选序列与缓存一致。未命中时由宿主计算新值。该适配器依赖宿主引擎，CPU 版可独立运行上面的示例。

[check/incremental.py · L56–94](../check/incremental.py#L56-L94)

~~~python
    def score(self,bucket,*,hot_lane_limit=None):
        q=self.q
        self.total+=1
        if self.plain:
            return self.plain(bucket,hot_lane_limit=hot_lane_limit)
        bid=bucket.bucket_id
        # Admission also rates an ephemeral bucket before it is merged.
        if q.bucket_states.get(bid) is not bucket:
            self.detached+=1
            return self.original(bucket,hot_lane_limit=hot_lane_limit)
        docs=bucket.doc_ids
        capacity=max(1,hot_lane_limit if hot_lane_limit is not None else q.max_running_reqs-q.cold_lane_quota)
        chosen=[]
        for r in bucket.reqs:
            if r.chunked_req is not None and q._remaining_prompt_tokens(r)<=0:continue
            chosen.append(r.uid)
            if len(chosen)==capacity:break
        n=len(bucket.reqs)
        old=self.cache.get(bid)
        if self.verify:
            assert self.weights==(q.lambda_g,q.lambda_a,q.lambda_n,q.alpha,q.beta)
            for r in bucket.reqs:
                assert self.ids.setdefault(r.uid,tuple(r.doc_ids))==tuple(r.doc_ids) and r.input_len>0
        if (old is not None and bid not in self.dirty and n==old[0]
                and docs==old[1] and chosen==old[2]):
            self.hits+=1
            if self.verify:
                assert old[3]==self.original(bucket,hot_lane_limit=hot_lane_limit),('cache hit',bid)
                self.test_hits+=1
            return old[3]
        if old is None or docs!=old[1]:
            self.remove(bid)
            for d in docs:self.docs[d].add(bid)
        elif bid in self.dirty:
            self.invalid+=1
        self.dirty.discard(bid)
        value=self.original(bucket,hot_lane_limit=hot_lane_limit)
        self.cache[bid]=(n,docs,chosen,value)
        return value
~~~
