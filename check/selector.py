"""Typed selection compiler for the serving control plane. Python 3.10+."""
from __future__ import annotations
import argparse
from dataclasses import dataclass
from pathlib import Path
import operator
import re
from score import Token, reject, Parser as ExprParser, lower, format_ir
from plans import PlanRule, ast_text, demo as group_demo

WORDS = set('dispatch evict where and order by asc desc take score'.split())
CMP = {'==':operator.eq,'!=':operator.ne,'<=':operator.le,'>=':operator.ge,
       '<':operator.lt,'>':operator.gt}
PAT = re.compile(r'[ \t\r\n]+|[A-Za-z_][A-Za-z_0-9]*|[0-9]+|==|!=|<=|>=|[<>;]|.',re.S)
# Each relation has its own namespace. Constants are checked against the left operand.
ROWS = {'dispatch':dict(ready='flag',arrival='time',need='cost',priority='count'),
        'evict':dict(refs='count',pin='flag',last='time',born='time',freq='count')}
ENV = {'dispatch':dict(budget='cost',slots='count'), 'evict':dict(victims='count')}
STABLE = {'dispatch':'arrival','evict':'born'}
LIMIT = {'dispatch':'slots','evict':'victims'}
BASE = {'dispatch':(('ready','==',1),),'evict':(('refs','==',0),('pin','==',0))}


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


@dataclass(frozen=True)
class Query:
    verb: Token
    predicates: tuple
    order: Token | None
    desc: bool
    limit: Token


class Parser:
    def __init__(self,src):
        self.it = iter(scan(src))
        self.t = next(self.it)

    def take(self,*kinds):
        t = self.t
        if t.kind not in kinds: reject(t,'E02','expected '+' or '.join(kinds))
        if t.kind!='EOF': self.t = next(self.it)
        return t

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


@dataclass(frozen=True)
class Test:
    left: str
    op: str
    right: str | int

    def text(self):
        return f'{self.left}{self.op}{self.right}'


@dataclass(frozen=True)
class Logical:
    action: str
    tests: tuple[Test,...]
    order: str
    desc: bool
    limit: int | str

    @property
    def key_fields(self):
        return tuple(dict.fromkeys([self.order,STABLE[self.action]]))

    def key(self,uid,row):
        first = row[self.order]
        return (-first if self.desc else first,row[STABLE[self.action]],uid)


@dataclass(frozen=True)
class Plan:
    query: Logical
    local: tuple[Test,...]
    residual: tuple[Test,...]
    watch: frozenset[str]
    indexed: bool
    guard: str = ""

    def render(self):
        q = self.query
        fmt = lambda ts: ' & '.join(x.text() for x in ts) or 'true'
        order = ('-' if q.desc else '')+q.order
        if STABLE[q.action]!=q.order: order += ','+STABLE[q.action]
        lines = ['SOURCE '+q.action]
        if self.guard=='HEAP':
            lines += ['RESET IF COVERED (min 32)','HEAP '+fmt(self.local),'KEY '+order+',id','TAKE '+str(q.limit)]
            return '\n'.join(lines)+'\n'
        if self.guard:
            lines += [self.guard+' ELSE INDEX']
        if self.indexed:
            lines += ['WATCH '+','.join(sorted(self.watch)),
                      'INDEX '+fmt(self.local),'KEY '+order+',id',
                      'PROBE '+fmt(self.residual)]
        else:
            lines += ['SCAN','FILTER '+fmt(self.local),'SORT '+order+',id']
        lines.append('TAKE '+str(q.limit)+(' FIT budget' if q.action=='dispatch' else ''))
        return '\n'.join(lines)+'\n'


def literal(t):
    if len(t.text)>10 or int(t.text)>2147483647:
        reject(t,'E06','integer outside 0..2147483647 or longer than 10 digits')
    return int(t.text)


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


@dataclass(frozen=True)
class Aggregate:
    source: str
    ast: object
    code: tuple
    rule: PlanRule


def compile_source(src):
    """Produce one typed selection or a group-aggregate module."""
    if next(scan(src)).kind=='score':
        ast = ExprParser(src).program()
        code = lower(ast)
        return Aggregate(src,ast,code,PlanRule.from_ir(code))
    return analyze(Parser(src).program())


def explain(src):
    x = compile_source(src)
    if isinstance(x,Aggregate):
        print('AST',ast_text(x.ast),'\nIR',format_ir(x.code),'\nREAD',sorted(x.rule.fields))
        d = group_demo(src)['completion']
        print(d['before']+'->\n'+d['after'],d['optimized'])
    else:
        print('Tokens',[(t.text,t.line,t.col) for t in scan(src)])
        print('AST',Parser(src).program())
        print(schedule(x,False).render()+'->\n'+schedule(x,auto=True).render())


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--source')
    g.add_argument('--file',type=Path)
    args = p.parse_args()
    src = args.file.read_text(encoding='utf8') if args.file else args.source
    try: explain('dispatch where need <= budget take slots;' if src is None else src)
    except ValueError as e: p.exit(1,str(e)+'\n')
