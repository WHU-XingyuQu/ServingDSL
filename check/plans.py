"""CPU reference compiler and interpreter for event-local scheduling plans.
Inputs are consecutive immutable snapshots; this is separate from the L40 path.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import argparse
import json
from score import Parser, lower, reads, execute, format_ir, lex

POLICY = Path(__file__).with_name('score.expr').read_text(encoding='utf-8').strip()


@dataclass(frozen=True)
class Group:
    n: int
    docs: tuple
    chosen: tuple  # ordered IDs eligible at this capacity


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


def full_plan(groups):
    return tuple(('EVAL', k) for k in sorted(groups)) + (('SORT', None),)


def rewrite(plan, reusable):
    """Substitute only valid calls. Sorting stays in the plan."""
    return tuple(('REUSE', b) if op == 'EVAL' and b in reusable else (op, b)
                 for op, b in plan)


def render(plan):
    return ''.join(op + ('' if b is None else ' ' + b) + '\n' for op,b in plan)


def ast_text(node):
    if not node.children:
        return node.op.text
    return node.op.text + '(' + ','.join(ast_text(c) for c in node.children) + ')'


class Machine:
    def __init__(self, source, refs):
        self.tree = Parser(source).program()
        self.ir = lower(self.tree)
        self.rule = PlanRule.from_ir(self.ir)
        self.refs = {uid:frozenset(docs) for uid,docs in refs.items()}
        self.cache = {}       # group -> (projected key, score)
        self.index = defaultdict(set)
        self.last_docs = {}
        self.shared = {}      # document -> (global,active)

    def score(self, b, meter):
        docs = []
        if self.rule.domain:
            count = Counter(d for uid in b.chosen for d in self.refs[uid]) if 'cand' in self.rule.fields else {}
            for d in b.docs:
                g,a = self.shared[d]
                docs.append(dict(g=g,a=a,cand=count.get(d,0)))
        return execute(self.ir, b.n, docs, meter=meter)

    def interpret(self, plan, groups):
        values, meter = {}, Counter()
        for op,name in plan:
            if op == 'EVAL':
                values[name] = self.score(groups[name], meter)
            elif op == 'REUSE':
                values[name] = self.cache[name][1]
            elif op == 'SORT':
                # The reference example breaks score ties by group name.
                assert values.keys() == groups.keys()
                order = sorted(values, key=lambda k:(-values[k],k))
                return dict(values=values,order=order,stack_ops=sum(meter.values()))
            else:
                raise ValueError(op)
        raise ValueError('missing SORT')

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


def demo(source=POLICY):
    refs = {1:('x',),2:('x',),3:('y',),4:('y',),5:('y',)}
    groups = {'X':Group(2,('x',),(1,2)),'Y':Group(3,('y',),(3,4,5))}
    vm = Machine(source,refs)
    first = vm.step(groups,{'x':(3,1),'y':(3,0)})
    done = vm.step(groups,{'x':(2,0)})
    reduced = vm.step(dict(groups,Y=Group(3,('y',),(3,4))),{})
    return dict(source=source, tokens=[(t.kind,t.text,t.line,t.col) for t in lex(source)],
                ast=ast_text(vm.tree), ir=format_ir(vm.ir), fields=sorted(vm.rule.fields),
                domain=vm.rule.domain, initial=first, completion=done, smaller_batch=reduced)


def files():
    examples = {s:demo(s) for s in (POLICY,'score = n;','score = mean(1);')}
    r = examples[POLICY]['completion']
    return {'before.ir':r['before'], 'after.ir':r['after'],
            'expressions.json':json.dumps(examples,indent=2,ensure_ascii=False)+'\n'}


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source',default=POLICY,help='program text')
    cli.add_argument('--emit',type=Path,help='export reference examples for the paper')
    args=cli.parse_args()
    if args.emit:
        args.emit.mkdir(exist_ok=True,parents=True)
        for name,body in files().items():
            (args.emit/name).write_bytes(body.encode('utf-8'))
    r=demo(args.source)
    print('Source',r['source'],'\nAST',r['ast'],'\nIR',r['ir'])
    print('Fields',r['fields'],'Domain',r['domain'])
    for label in ('initial','completion','smaller_batch'):
        step=r[label]
        print(label,'\n',step['before'],'=>\n',step['after'],sep='')
        print('full',step['full'],'optimized',step['optimized'])
