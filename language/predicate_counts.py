"""Reproduce the paper's split counts on the original 240 QPS streams.

Record calls to row predicates, not individual comparisons or heap probes.
This script is never used in timing runs. Only --emit writes the derived table.
"""
from pathlib import Path
import argparse
import csv
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'check'))
from replay import PAIRS, make, simulate
from paper_tables import NAMES


def phases(name, mode, trace, archive):
    model = make(name, mode)
    writes = queries = residuals = 0
    if model.plan.residual:
        original = model.late

        def counted(row, env):
            nonlocal residuals
            residuals += 1
            return original(row, env)

        model.late = counted

    # evals counts local tests at update/build and full predicates on scans.
    # The indexed pick path invokes the residual outside that counter.
    for e in trace:
        if e.delta:
            start = model.evals
            model.update(e.delta)
            writes += model.evals - start
        if e.query is not None:
            start = model.evals
            result = model.pick(e.query)
            queries += model.evals - start
            assert result == e.expected
    assert writes + queries == int(archive[mode])
    assert model.probes == int(archive[mode + '_probes'])
    if mode == 'index' and model.plan.residual:
        assert residuals == model.probes
    return writes, queries + residuals


def render():
    with (ROOT / 'artifacts/events.csv').open(encoding='utf8') as f:
        archive = {r['policy']: r for r in csv.DictReader(f) if r['qps'] == '240'}
    lines = []
    for a, b in PAIRS:
        dispatch, evict, _ = simulate(240, a, b)
        for name, events in ((a, dispatch), (b, evict)):
            row = archive[name]
            calls = sum(e.query is not None for e in events)
            assert calls == int(row['calls'])
            full = phases(name, 'full', events, row)
            index = phases(name, 'index', events, row)
            auto = phases(name, 'auto', events, row)
            assert full[0] == 0
            fields = (NAMES[name], calls, full[1], *index, *auto)
            lines.append(' & '.join(map(str, fields)) + r'\\')
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--emit', action='store_true')
    args = cli.parse_args()
    table = Path(__file__).with_suffix('.tex')
    content = render().encode('utf8')
    if args.emit:
        table.write_bytes(content)
    assert table.read_bytes() == content
    print(content.decode('utf8'), end='')
    print('Verified split predicate counts for six 240 QPS streams.')
