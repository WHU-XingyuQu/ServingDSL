"""Display the Section 8 derivation and replay the examples in Sections 9.2 and 10.2."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'check'))
from plans import POLICY, demo
from runtime import physical
from score import execute, format_ir
from selection_tests import D, REQ, KV
from selector import compile_source, schedule


def aggregate(source):
    module = compile_source(source)
    fields = module.rule.fields
    projected = [s for s, include in (('n', 'n' in fields), ('D', module.rule.domain),
                                       ('C', 'cand' in fields)) if include]
    print(source)
    result = demo(source)
    print('AST:', result['ast'])
    print('Stack:', format_ir(module.code))
    print('Fields:', sorted(fields), 'domain:', module.rule.domain,
          'key:', projected, 'shared:', sorted(fields & {'g', 'a'}))
    for name in ('initial', 'completion', 'smaller_batch'):
        event = result[name]
        print(name, 'dirty:', event['dirty'], 'reuse:', event['valid'])
        print('  full:', event['before'].strip().replace('\n', ' | '))
        print('  plan:', event['after'].strip().replace('\n', ' | '))
        print('  stack ops:', event['full']['stack_ops'], '->',
              event['optimized']['stack_ops'], 'values:', event['optimized']['values'],
              'order:', event['optimized']['order'])
    for stage in ('before', 'after'):
        saved = (ROOT / 'artifacts' / (stage + '.ir')).read_text(encoding='utf8')
        assert result['completion'][stage] == saved


def examples():
    for s in ('score = 10000000000000000 + 1 + 1;', 'score = 10000000000000000 + (1 + 1);'):
        code = compile_source(s).code
        print(s, format_ir(code), '->', int(execute(code, 0, [])))
    rules = ('evict where freq <= victims order by last asc take victims;',
             'dispatch take slots;')
    for source in rules:
        q = compile_source(source)
        full = physical(schedule(q, False))
        plan = physical(schedule(q, auto=True))
        if q.action == 'evict':
            steps = [(KV, dict(victims=1)), ({}, dict(victims=3))]
        else:
            steps = [({i: REQ[i] for i in (1, 2, 3)}, D), ({4: REQ[4]}, D),
                     ({4: dict(REQ[4], ready=1)}, D)]
        print(source)
        for rows, args in steps:
            full.update(rows)
            plan.update(rows)
            chosen = plan.pick(args)
            assert full.pick(args) == chosen
            print('  ', plan.guard or 'INDEX', args, '->', chosen)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    aggregate('score = n + 0.5 * mean(g);')
    aggregate(POLICY)
    examples()
