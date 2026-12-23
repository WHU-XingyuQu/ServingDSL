"""A small, offline checker for the scoring formula in the report. Standard library only."""
from dataclasses import dataclass
import re
from math import isfinite

@dataclass(frozen=True)
class Token:
    kind: str
    text: str
    line: int
    col: int

@dataclass(frozen=True)
class Node:
    op: Token
    children: tuple = ()

def reject(token, code, message):
    raise ValueError(f'{token.line}:{token.col} {code} {message}')

PATTERN = re.compile(r'[ \t\r\n]+|[a-zA-Z_][a-zA-Z_0-9]*|[0-9]+(?:\.[0-9]+)?|[=+*();]|.', re.S)
SYMBOL = {'n':'bucket','g':'doc','a':'doc','cand':'doc'}

def lex(text):
    line = col = 1
    ntokens = 0
    for piece in PATTERN.finditer(text):
        s = piece.group()
        if s[0] not in ' \t\r\n':
            if s in ('mean','score') or s in '=+*();': kind = s
            elif s[0].isascii() and (s[0].isalpha() or s[0]=='_'): kind = 'ID'
            elif s[0] in '0123456789': kind = 'NUM'
            else: reject(Token('?',s,line,col),'E01','illegal character '+s)
            ntokens += 1
            if ntokens > 512: reject(Token(kind,s,line,col),'E07','token limit 512')
            yield Token(kind,s,line,col)
        for ch in s:
            if ch == '\n': line,col = line+1,1
            else: col += 1
    yield Token('EOF','',line,col)

class Parser:
    def __init__(self, text):
        self.depth = 0
        self.tokens = iter(lex(text))
        self.t = next(self.tokens)

    def take(self, expected):
        v = self.t
        if v.kind != expected: reject(v,'E02','expected '+expected)
        if expected != 'EOF': self.t = next(self.tokens)
        return v

    def program(self):
        self.take('score')
        self.take('=')
        e = self.expr()
        self.take(';')
        self.take('EOF')
        return e

    def expr(self):
        e = self.term()
        while self.t.kind == '+': e = Node(self.take('+'),(e,self.term()))
        return e

    def term(self):
        e = self.atom()
        while self.t.kind == '*': e = Node(self.take('*'),(e,self.atom()))
        return e

    def atom(self):
        if self.t.kind in ('ID','NUM'): return Node(self.take(self.t.kind))
        if self.t.kind in ('mean','('):
            fun = self.take('mean') if self.t.kind=='mean' else None
            op = self.take('(')
            self.depth += 1
            if self.depth > 64: reject(op,'E07','nesting limit 64')
            inner = self.expr()
            self.take(')')
            self.depth -= 1
            return Node(fun,(inner,)) if fun else inner
        reject(self.t,'E02','expected expression')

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

def reads(ir):
    names=set()
    for op,x in ir:
        if op=='LOAD': names.add(x)
        if op=='MEAN': names.update(reads(x))
    return names

def execute(ir,n,docs,doc=None,meter=None):
    stack=[]
    for op,x in ir:
        if meter is not None: meter[op] += 1
        if op=='CONST': stack.append(x)
        elif op=='LOAD': stack.append(float(n if x=='n' else doc[x]))
        elif op=='MEAN':
            stack.append(sum(execute(x,n,docs,d,meter) for d in docs)/len(docs) if docs else 0.0)
        else:
            right,left=stack.pop(),stack.pop()
            stack.append(left+right if op=='ADD' else left*right)
        if not isfinite(stack[-1]): raise ValueError('E06 non-finite result at '+op)
    assert len(stack)==1
    return stack[0]

def format_ir(ir):
    def render(op,x):
        if op=='MEAN':return 'MEAN { '+format_ir(x)+' }'
        if op=='CONST':return f'{op} {int(x) if x.is_integer() else x}'
        return op if x is None else f'{op} {x}'
    return ' '.join(render(op,x) for op,x in ir)
