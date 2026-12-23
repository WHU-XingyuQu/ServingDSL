"""Replay the four-slot teaching example in section 9.3 (no GPU or timing)."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "check"))
from run import Committed
from selection_tests import CASES, D, KV, REQ, V
from selector import compile_source, schedule

DISPATCH = CASES[1][1]  # Table 5, program 02
EVICT = CASES[5][1]     # Table 5, program 06
PREFIX = {3: 4, 2: 5}   # Additional request -> prefix mapping for this example
CAPACITY = 4
TICK, HOLD = 10, 4


def run(mode):
    def machine(src):
        plan = schedule(compile_source(src), mode != "full", auto=mode == "auto")
        return Committed(plan)

    rq, kv = machine(DISPATCH), machine(EVICT)
    batch = rq.record(REQ, D)
    assert batch == (3, 2) and sum(REQ[i]["need"] for i in batch) == 3
    rq.record({i: None for i in batch})
    assert set(rq.ref.rows) == {1, 4}

    # The independent test observes the original snapshot, without a batch.
    def snapshot(**fields):
        single = machine(EVICT)
        single.record(KV)
        if fields:
            single.record({4: dict(KV[4], **fields)})
        out = single.machine.pick(V)
        single.machine.verify_index()
        return out

    before = snapshot()
    # Section 10.3: isolate eligibility from the change in LRU order.
    controls = (before, snapshot(last=TICK), snapshot(refs=1))
    assert controls == ((4,), (3,), (3,))

    kv.record(KV)
    blocks, vm = kv.ref.rows, kv.machine
    states = []

    def save(name, tick=TICK):
        vm.verify_index()
        assert len(blocks) <= CAPACITY
        assert blocks[1] == KV[1] and blocks[2] == KV[2]
        states.append((tick, name, {i: dict(row) for i, row in sorted(blocks.items())}))

    save("initial")
    wanted = tuple(PREFIX[i] for i in batch)
    hits = tuple(i for i in wanted if i in blocks)
    missing = tuple(i for i in wanted if i not in blocks)
    assert hits == (4,) and missing == (5,)
    deficit = max(0, len(blocks) + len(missing) - CAPACITY)
    assert deficit == 1

    # Count only the hit update and victim search with an initialized pool.
    start, probes = vm.evals, vm.probes
    kv.record({i: dict(blocks[i], refs=blocks[i]["refs"]+1,
                       last=TICK, freq=blocks[i]["freq"]+1) for i in hits})
    save("reserve")
    victims = kv.record({}, dict(victims=deficit))
    work = vm.evals - start, vm.probes - probes
    assert victims == (3,) and not set(victims).intersection(wanted)
    assert all(blocks[i]["refs"] == blocks[i]["pin"] == 0 for i in victims)
    kv.record({i: None for i in victims})
    kv.record({i: dict(refs=1, pin=0, born=TICK, last=TICK, freq=1) for i in missing})
    assert set(blocks) == {1, 2, 4, 5} and all(blocks[i]["refs"] == 1 for i in wanted)
    save("installed")

    # Four ticks later the two references expire, while the blocks stay resident.
    kv.record({i: dict(blocks[i], refs=blocks[i]["refs"]-1) for i in wanted})
    save("released", TICK + HOLD)
    assert all(blocks[i]["refs"] == 0 for i in wanted)
    assert set(blocks) == {1, 2, 4, 5}
    return (batch, controls, hits, missing, victims, states), work


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    replay = {mode: run(mode) for mode in ("full", "index", "auto")}
    trace, full = replay["full"]
    assert all(result == trace for result, _ in replay.values())
    auto = replay["auto"][1]
    assert full[0] == 4 and auto == (1, 2)
    batch, controls, hits, missing, victims, states = trace
    print(DISPATCH, "->", batch)
    print(EVICT, "on initial / last-only / refs-only snapshots ->", controls)
    print("hits", hits, "missing", missing, "evict after protection", victims)
    for tick, name, state in states:
        print(tick, name, "  ".join(f"B{i} refs={r['refs']} pin={r['pin']} last={r['last']}"
                                    for i, r in state.items()))
    print("Eligibility checks (reserve through selection): full", full[0],
          "auto", auto[0], "heap probes", auto[1])
    print("Full, indexed and automatic plans agree.")
