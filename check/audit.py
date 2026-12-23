"""Shadow diagnostics. Do not use the service time of these runs as a performance result."""
from collections import Counter,defaultdict
from time import perf_counter_ns as ns
import random

class Incremental:
    """Reuse a bucket score if its effective inputs have not changed.
    Stable request identity implies immutable segment IDs (checked in audit).
    Sorting and all validity checks are still performed by the engine.
    """
    def __init__(self,q):
        self.q=q
        self.base=q._bucket_score_for_bucket
        self.memo={}
        self.hits=0
        self.total=0
    def __call__(self,bucket,*,hot_lane_limit=None):
        q=self.q
        self.total+=1
        docs=bucket.doc_ids
        size=len(bucket.reqs)
        n=max(1,hot_lane_limit if hot_lane_limit is not None else q.max_running_reqs-q.cold_lane_quota)
        # Same identities in the proposed hot lane => same per-doc candidate counter.
        # Keep the full ordered selector result, including the chunk eligibility test.
        selected=[]
        for r in bucket.reqs:
            if r.chunked_req is not None and q._remaining_prompt_tokens(r)<=0:continue
            selected.append(r.uid)
            if len(selected)==n:break
        counts=[]
        for d in docs:
            s=q.doc_states.get(d)
            if s is None:s=q._ensure_doc(d)
            counts.append((s.global_count,s.active_count))
        key=(size,docs,selected,counts)
        stored=self.memo.get(bucket.bucket_id)
        if stored is not None and stored[0]==key:
            self.hits+=1
            return stored[1]
        score=self.base(bucket,hot_lane_limit=hot_lane_limit)
        self.memo[bucket.bucket_id]=(key,score)
        return score
