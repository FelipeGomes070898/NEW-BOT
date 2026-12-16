import time, random
t0=time.time()
import engine as e
d=e.data(); print("dados prontos",d.n,"barras %.0fs"%(time.time()-t0))
rng=random.Random(5); res={}
t1=time.time(); N=300
for i in range(N):
    s=e.rand_spec(rng); st,f,v=e.evaluate(s,rng); res[v]=res.get(v,0)+1
print(N,"robos em %.1fs (%.1f/s)"%(time.time()-t1,N/(time.time()-t1))); print(res)
