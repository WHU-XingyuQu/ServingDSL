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
                key = (r['freq'], r['born'], i)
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
