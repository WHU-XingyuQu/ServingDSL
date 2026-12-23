"""Reproduce the two-bucket example with the original incremental.Policy.
The scoring expression here is an independent executable transcription.
The timed L40 path used the original scheduler scorer.
"""
from pathlib import Path
from types import SimpleNamespace as Obj
from collections import Counter
from copy import copy
from score import Parser,lower,reads,execute,format_ir
from incremental import Policy

FORMULA=Path(__file__).with_name('score.expr').read_text(encoding='utf8')
IR=lower(Parser(FORMULA).program())

class Example:
    max_running_reqs,cold_lane_quota=64,4
    lambda_g,lambda_a,lambda_n,alpha,beta=1.,1000000.,100000.,1.,0.5
    def __init__(self):
        self.doc_states={d:Obj(global_count=3,active_count=int(d=='x')) for d in ('x','y')}
        self.bucket_states={}
        for i,(d,n) in enumerate([('x',2),('y',3)]):
            items=[Obj(uid=10*i+j,doc_ids=(d,),chunked_req=None,input_len=1) for j in range(n)]
            self.bucket_states[d]=Obj(bucket_id=d,reqs=items,doc_ids=(d,),score=0.)
        self.serving_queue=[]

    def register_doc_state_listener(self,fn): self.notify=fn
    def _drop_bucket(self,key):self.bucket_states.pop(key,None)

    def _bucket_score_for_bucket(self,bucket,*,hot_lane_limit=None):
        limit=60 if hot_lane_limit is None else max(1,hot_lane_limit)
        count=Counter(d for r in bucket.reqs[:limit] for d in set(r.doc_ids))
        docs=[dict(g=self.doc_states[d].global_count,a=self.doc_states[d].active_count,cand=count[d])
              for d in bucket.doc_ids]
        return execute(IR,len(bucket.reqs),docs)

    def _rebuild_serving_queue(self,*,hot_lane_limit=None):
        for b in self.bucket_states.values():
            b.score=self._bucket_score_for_bucket(b,hot_lane_limit=hot_lane_limit)
        self.serving_queue=sorted(self.bucket_states,key=lambda i:-self.bucket_states[i].score)

def demonstrate():
    model=Example()
    opt=Policy(model,verify=True)
    def snapshot():
        model._rebuild_serving_queue()
        return ([b.score for b in model.bucket_states.values()],list(model.serving_queue))
    before=snapshot()
    state=model.doc_states['x']
    prev=copy(state)
    state.global_count-=1
    state.active_count-=1
    model.notify({'x':prev},1)
    invalidated=sorted(opt.dirty)
    after=snapshot()
    return before,invalidated,after,opt.summary()

if __name__=='__main__':
    print(FORMULA.strip())
    print('Read set:',sorted(reads(IR)))
    print('Score IR:',format_ir(IR))
    before,invalid,after,counts=demonstrate()
    print('Before:',before,'Invalidated:',invalid,'After:',after)
    print('Normal-path misses:',counts['misses'],'Hits:',counts['reused'])
