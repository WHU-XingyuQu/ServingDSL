"""Incremental bucket maintenance for the scheduler.

A score reads only the fixed policy coefficients, bucket size and ordered doc
IDs, selected hot-lane requests' document sets, and global / active counters.
The candidate next-count is local: q._doc_priority ignores state.next_count
when its candidate_next_counts argument is a Counter (including an empty one).
The scheduler notifies all changes to global or active immediately after admission,
dispatch and completion. No eviction or scheduling rule is replaced.
"""
from collections import defaultdict
from audit import Incremental

class Policy:
    def __init__(self,q,verify=False,plain=False):
        self.q=q
        self.verify=verify
        self.original=q._bucket_score_for_bucket
        self.baseline_rebuild=q._rebuild_serving_queue
        self.weights=(q.lambda_g,q.lambda_a,q.lambda_n,q.alpha,q.beta)
        self.ids={}
        self.rebuilds=self.tests=self.test_hits=0
        self.total=self.hits=self.invalid=self.peak=self.detached=0
        self.cache={}
        self.docs=defaultdict(set)
        self.dirty=set()
        self.plain=Incremental(q) if plain else None
        if not plain:
            q.register_doc_state_listener(self.changed)
        q._bucket_score_for_bucket=self.score
        old_drop=q._drop_bucket
        def drop(bid):
            self.remove(bid)
            return old_drop(bid)
        q._drop_bucket=drop
        q._rebuild_serving_queue=self.rebuild

    def remove(self,bid):
        if self.plain:
            self.plain.memo.pop(bid,None)
            return
        v=self.cache.pop(bid,None)
        if v is not None:
            for doc in v[1]:
                x=self.docs[doc]
                x.discard(bid)
                if not x:del self.docs[doc]
        self.dirty.discard(bid)

    def changed(self,previous,epoch):
        # Changes to next_count/front_rank alone cannot affect this scorer.
        for d,prior in previous.items():
            now=self.q.doc_states[d]
            if now.global_count!=prior.global_count or now.active_count!=prior.active_count:
                self.dirty.update(self.docs.get(d,()))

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

    def rebuild(self,*,hot_lane_limit=None):
        self.rebuilds+=1
        q=self.q
        result=self.baseline_rebuild(hot_lane_limit=hot_lane_limit)
        cache=self.plain.memo if self.plain else self.cache
        self.peak=max(self.peak,len(cache))
        # Empty buckets can also be deleted directly by the original rebuild.
        if len(cache)>len(q.bucket_states):
            for bid in cache.keys()-q.bucket_states.keys():self.remove(bid)
        if self.verify:
            wanted=list(q.serving_queue)
            values={k:b.score for k,b in q.bucket_states.items()}
            q._bucket_score_for_bucket=self.original
            try:
                self.baseline_rebuild(hot_lane_limit=hot_lane_limit)
                assert list(q.serving_queue)==wanted,('order',self.rebuilds)
                assert values=={k:b.score for k,b in q.bucket_states.items()},('scores',self.rebuilds)
                self.tests+=1
            finally:q._bucket_score_for_bucket=self.score
        return result

    def summary(self):
        hits=self.plain.hits if self.plain else self.hits
        if self.verify:
            assert self.tests==self.rebuilds and self.test_hits==hits
        return dict(implementation='memo' if self.plain else 'reverse',calls=self.total,
                    reused=hits,misses=self.total-hits,detached=self.detached,
                    invalidated=self.invalid,peak_buckets=self.peak,rebuilds=self.rebuilds,
                    verified_rebuilds=self.tests,verified_hits=self.test_hits)
