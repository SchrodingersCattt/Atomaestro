#!/usr/bin/env python3
"""Declarative source-linked table analysis. No dataset-specific assumptions."""
import argparse, hashlib, json, math, shutil, sys, tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from plot_audit import ID, load_source, numeric, sha, write_json

def scalar(v):
    if isinstance(v,(np.integer,)): return int(v)
    if isinstance(v,(np.floating,float)): return float(v) if math.isfinite(v) else None
    if pd.isna(v):return None
    return v

def records(df):
    return [{str(k):scalar(v) for k,v in r.items()} for r in df.to_dict("records")]

def columns(d,c):
    if not c or len(c)!=len(set(c)) or any(x==ID or x not in d for x in c):
        raise ValueError("Missing, duplicate or reserved columns in request: "+str(c))
    return c

def num(d,c):
    z=d[c].apply(numeric)
    return z,{k:int((d[k].notna()&z[k].isna()).sum()) for k in c}

def profile(d):
    result=[]
    for c in d:
        if c==ID:continue
        a=numeric(d[c]);valid=a.dropna()
        row={"column":str(c),"rows":len(d),"missing":int(d[c].isna().sum()),"distinct":int(d[c].nunique(dropna=True)),"numeric_valid":len(valid),"non_numeric":int((d[c].notna()&a.isna()).sum())}
        if len(valid): row.update(min=float(valid.min()),max=float(valid.max()),mean=float(valid.mean()),median=float(valid.median()),sd=scalar(valid.std(ddof=1)))
        if row["distinct"]<=25:
            row["value_counts"]=[{"value":str(k),"n":int(v)} for k,v in d[c].value_counts(dropna=True).items()]
        result.append(row)
    return result

def describe(d,op):
    cs=columns(d,op["columns"]); gs=op.get("group",[])
    if isinstance(gs,str):gs=[gs]
    if gs:columns(d,gs)
    if set(cs)&set(gs):raise ValueError("Group and measured columns must differ.")
    z,invalid=num(d,cs); rows=[]; links=[]
    groups=d.groupby(gs[0] if len(gs)==1 else gs,dropna=False,sort=False) if gs else [((),d)]
    for key,f in groups:
        values=(key,) if len(gs)==1 else key
        for c in cs:
            a=z.loc[f.index,c].dropna(); n=len(a); q=a.quantile([.25,.5,.75]) if n else None
            sd=scalar(a.std(ddof=1)); mean=scalar(a.mean()); sem=sd/math.sqrt(n) if n>1 else None
            row={**{g:scalar(v) for g,v in zip(gs,values)},"column":c,"n":n,"rows_group":len(f),"missing_or_invalid":len(f)-n,"mean":mean,"sd_sample":sd,"sem":sem,
                "min":scalar(a.min()),"q1":scalar(q.iloc[0]) if n else None,"median":scalar(q.iloc[1]) if n else None,"q3":scalar(q.iloc[2]) if n else None,"max":scalar(a.max())}
            if op.get("ci95"):
                if n>1:
                    from scipy.stats import t
                    h=float(t.ppf(.975,n-1)*sem);row.update(ci95_low=mean-h,ci95_high=mean+h)
                else:row.update(ci95_low=None,ci95_high=None)
            rows.append(row);links.extend([{"result_row":len(rows),ID:int(d.loc[i,ID])} for i in a.index])
    return rows,links,{"numeric_invalid":invalid,"sample_sd_ddof":1,"ci95":"Student t mean interval; independent samples assumed, use only when warranted" if op.get("ci95") else None}

def frequency(d,op):
    cs=columns(d,op["columns"]); rows=[]; links=[]
    for key,f in d.groupby(cs[0] if len(cs)==1 else cs,dropna=False,sort=False):
        vals=(key,) if len(cs)==1 else key; rows.append({**{k:scalar(v) for k,v in zip(cs,vals)},"count":len(f),"fraction_of_retained_rows":len(f)/len(d) if len(d) else None})
        links.extend([{"result_row":len(rows),ID:int(i)} for i in f[ID]])
    return rows,links,{"denominator":"all retained rows including missing group levels"}

def corr(d,op):
    cs=columns(d,op["columns"]);method=op.get("method","pearson")
    if method not in ("pearson","spearman"):raise ValueError("Invalid correlation method.")
    z,invalid=num(d,cs);rows=[];links=[]
    for x in cs:
        for y in cs:
            pair=pd.concat([z[x].rename("first"),z[y].rename("second")],axis=1).dropna()
            a=pair["first"]; b=pair["second"];n=len(pair)
            val=float(a.corr(b,method=method)) if n>1 and a.nunique()>1 and b.nunique()>1 else None
            rows.append({"x":x,"y":y,"r":scalar(val),"n":n});links.extend([{"result_row":len(rows),ID:int(d.loc[i,ID])} for i in pair.index])
    return rows,links,{"numeric_invalid":invalid,"method":method,"missing_policy":"pairwise complete"}

def ols(d,op):
    x=op["x"]; x=[x] if isinstance(x,str) else x;y=op["y"];cs=columns(d,x+[y]); z,invalid=num(d,cs);z=z.dropna()
    if len(z)<=len(x)+1:raise ValueError("Insufficient rows for full-rank OLS with residual degrees of freedom.")
    X=np.column_stack([np.ones(len(z)),z[x].to_numpy()]);Y=z[y].to_numpy()
    b,_,rank,_=np.linalg.lstsq(X,Y,rcond=None)
    if rank<X.shape[1]:raise ValueError("Rank deficient design; coefficients not separately identifiable.")
    pred=X@b;resid=Y-pred;sse=float(resid@resid);sst=float(((Y-Y.mean())**2).sum())
    r2=1-sse/sst if sst>0 else None
    rows=[{"term":k,"coefficient":float(v),"n":len(z)} for k,v in zip(["intercept",*x],b)]
    links=[{"result_row":i+1,ID:int(d.loc[j,ID])} for i in range(len(rows)) for j in z.index]
    predictions=pd.DataFrame({ID:d.loc[z.index,ID].to_numpy(),"observed":Y,"fitted":pred,"residual":resid})
    return rows,links,{"numeric_invalid":invalid,"n":len(z),"r2_in_sample":r2,"rmse_in_sample":math.sqrt(sse/len(z)),"mae_in_sample":float(np.abs(resid).mean()),"rank":int(rank),"residual_df":int(len(z)-rank),"predictors":x,"target":y,"missing_policy":"complete rows; no claim of predictive validation"},predictions

def pca(d,op):
    cs=columns(d,op["columns"]);z,invalid=num(d,cs);z=z.dropna();n=len(z)
    if n<2:raise ValueError("PCA needs >=2 complete observations.")
    a=z.to_numpy(float);center=a.mean(axis=0);a=a-center
    if not isinstance(op.get("scale"),bool):raise ValueError("PCA requires explicit scale true (sample SD) or false.")
    sd=a.std(axis=0,ddof=1) if op["scale"] else np.ones(len(cs))
    if np.any(sd==0):raise ValueError("PCA scaling has zero variance column.")
    a=a/sd;_,s,v=np.linalg.svd(a,full_matrices=False);var=s**2/(n-1);total=var.sum()
    if total<=0:raise ValueError("No PCA variation.")
    k=op.get("components",min(2,len(s)))
    if not isinstance(k,int) or k<1 or k>len(s):raise ValueError("Invalid component count.")
    # Deterministic axis signs: largest absolute loading is positive; degenerate subspaces remain nonunique.
    for i in range(k):
        j=np.argmax(np.abs(v[i]));v[i]*=1 if v[i,j]>=0 else -1
    rows=[{"component":i+1,"eigenvalue":float(var[i]),"explained_fraction":float(var[i]/total),"cumulative_fraction":float(var[:i+1].sum()/total),"n":n} for i in range(k)]
    scores=pd.DataFrame(a@v[:k].T,columns=[f"PC{i+1}" for i in range(k)]);scores.insert(0,ID,d.loc[z.index,ID].to_numpy())
    loadings=pd.DataFrame(v[:k].T,columns=scores.columns[1:]);loadings.insert(0,"column",cs)
    links=[{"result_row":i+1,ID:int(j)} for i in range(k) for j in scores[ID]]
    return rows,links,{"numeric_invalid":invalid,"columns":cs,"scale":op["scale"],"center":center.tolist(),"sample_sd_or_1":sd.tolist(),"n":n,"sign_convention":"largest absolute loading positive; degenerate directions not unique","missing_policy":"complete rows"},scores,loadings

def analyze(plan_file,out):
    p=json.loads(plan_file.read_text(encoding="utf-8"));src=(plan_file.parent/p["source"]).resolve();out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()):raise ValueError("Choose a new empty analysis output directory.")
    raw,q=load_source(src,p);d=raw.copy();ex=[]
    # No silent data deletion. Explicit operation order is numeric coercion, drop missing, drop duplicates.
    cleaning=p.get("cleaning",{});unknown=set(cleaning)-{"numeric_columns","drop_missing","drop_duplicates_on"}
    if unknown:raise ValueError("Unrecognized cleaning rule: "+str(unknown))
    invalid={}
    if cleaning.get("numeric_columns"):
        cs=columns(d,cleaning["numeric_columns"]);z,invalid=num(d,cs)
        d[cs]=z
    if cleaning.get("drop_missing"):
        cs=columns(d,cleaning["drop_missing"]);bad=d[cs].isna().any(axis=1);ex.extend([{ID:int(i),"reason":"missing_or_invalid_in_explicit_columns"} for i in d.loc[bad,ID]]);d=d.loc[~bad]
    if cleaning.get("drop_duplicates_on"):
        cs=columns(d,cleaning["drop_duplicates_on"]);bad=d.duplicated(subset=cs,keep="first");ex.extend([{ID:int(i),"reason":"explicit_duplicate_keep_first"} for i in d.loc[bad,ID]]);d=d.loc[~bad]
    raw.to_csv(out/"raw_snapshot.csv",index=False,lineterminator="\n");d.to_csv(out/"cleaned.csv",index=False,lineterminator="\n")
    pd.DataFrame(ex,columns=[ID,"reason"]).to_csv(out/"exclusions.csv",index=False)
    if src.stat().st_size<=64*1024**2: shutil.copyfile(src,out/("original_input"+src.suffix.lower()))
    prof=profile(d);write_json(out/"profile.json",prof)
    result={"source":src.name,"source_sha256":sha(src),"query":q,"rows_input":len(raw),"rows_retained":len(d),"duplicates_input":int(raw.drop(columns=ID).duplicated().sum()),"cleaning":cleaning,"numeric_coercion_failures":invalid,"excluded":len(ex),"operations":{},"status":"partial","issues":[]}
    seen=set();occupied={x.name for x in out.iterdir()}
    for op in p.get("operations",[]):
        name=op.get("id");kind=op.get("op")
        if not isinstance(name,str) or not name or len(name)>70 or not all(c.isascii() and (c.isalnum() or c in "_-") for c in name) or name in seen:
            result["issues"].append({"operation":str(name),"reason":"Invalid or duplicate operation ID."});continue
        seen.add(name)
        proposed={name+".csv",name+"-mapping.csv",*[name+"-"+x+".csv" for x in (("predictions",) if kind=="ols" else ("scores","loadings") if kind=="pca" else ())]}
        if occupied&proposed:
            result["issues"].append({"operation":name,"reason":"Operation output would overwrite existing evidence."})
            result["operations"][name]={"op":kind,"status":"failed","reason":"Operation output would overwrite existing evidence.","artifacts":[]};continue
        occupied.update(proposed)
        try:
            if kind=="describe":r,l,m=describe(d,op);extra=[]
            elif kind=="frequency":r,l,m=frequency(d,op);extra=[]
            elif kind=="correlation":r,l,m=corr(d,op);extra=[]
            elif kind=="ols":r,l,m,f=ols(d,op);extra=[("predictions",f)]
            elif kind=="pca":r,l,m,f,g=pca(d,op);extra=[("scores",f),("loadings",g)]
            else:raise ValueError("Unknown operation: "+str(kind))
            pd.DataFrame(r).to_csv(out/(name+".csv"),index=False,lineterminator="\n")
            pd.DataFrame(l,columns=["result_row",ID]).to_csv(out/(name+"-mapping.csv"),index=False,lineterminator="\n")
            files=[name+".csv",name+"-mapping.csv"]
            for suffix,df in extra:
                fn=name+"-"+suffix+".csv";df.to_csv(out/fn,index=False,lineterminator="\n");files.append(fn)
            result["operations"][name]={"op":kind,"status":"complete","rules":m,"results":r,"artifacts":files}
        except Exception as exc:
            result["operations"][name]={"op":kind,"status":"failed","reason":str(exc),"artifacts":[]}
            result["issues"].append({"operation":name,"reason":str(exc)})
        write_json(out/"analysis.json",result)
    result["status"]="partial" if result["issues"] else "complete"
    write_json(out/"analysis.json",result);write_json(out/"analysis-plan.json",{**p,"source":str(src)})
    for file in [Path(__file__),Path(__file__).with_name("plot_audit.py")]:
        if file.resolve()!=(out/file.name).resolve():shutil.copyfile(file,out/file.name)
    write_json(out/"manifest.json",{f.name:sha(f) for f in out.iterdir() if f.is_file() and f.name!="manifest.json"})
    return result

def verify(out):
    """Re-execute the saved analysis using original source bytes and compare scientific artifacts."""
    out=out.resolve();manifest=json.loads((out/"manifest.json").read_text(encoding="utf-8"))
    for name,h in manifest.items():
        path=out/name
        if not path.resolve().is_relative_to(out) or not path.is_file() or sha(path)!=h:
            raise ValueError("Analysis evidence hash mismatch: "+name)
    plan=json.loads((out/"analysis-plan.json").read_text(encoding="utf-8"))
    report=json.loads((out/"analysis.json").read_text(encoding="utf-8"))
    copied=list(out.glob("original_input.*"))
    if len(copied)>1:raise ValueError("Ambiguous original source copies.")
    source=copied[0] if copied else Path(plan["source"])
    if not source.is_file() or sha(source)!=report["source_sha256"]:raise ValueError("Original source unavailable or changed.")
    with tempfile.TemporaryDirectory() as t:
        root=Path(t); replay=root/"replay"; plan["source"]=str(source.resolve())
        pf=root/"plan.json";write_json(pf,plan)
        actual=analyze(pf,replay)
        saved=dict(report);actual=dict(actual);saved.pop("source",None);actual.pop("source",None)
        if actual!=saved:raise ValueError("Recomputed analysis.json differs from saved values or rules.")
        evidence={"raw_snapshot.csv","cleaned.csv","exclusions.csv","profile.json"}
        for op in saved["operations"].values():
            if op["status"]=="complete":evidence.update(op["artifacts"])
        for name in sorted(evidence):
            lhs=out/name;rhs=replay/name
            if not lhs.resolve().is_relative_to(out) or not lhs.is_file() or not rhs.is_file() or lhs.read_bytes()!=rhs.read_bytes():
                raise ValueError("Recomputed scientific artifact differs: "+name)
    return {"status":"verified_replay","analysis_status":report["status"],"source_sha256":report["source_sha256"],"operations":{k:v["status"] for k,v in report["operations"].items()},"compared_artifacts":sorted(evidence),"issues":report["issues"]}

def main():
    if len(sys.argv)>1 and sys.argv[1]=="verify":
        a=argparse.ArgumentParser(description="Re-read source and reproduce every analysis artifact.");a.add_argument("out",type=Path);n=a.parse_args(sys.argv[2:])
        try:print(json.dumps(verify(n.out),ensure_ascii=False,allow_nan=False))
        except Exception as exc:print(json.dumps({"status":"failed","reason":str(exc)},ensure_ascii=False),file=sys.stderr);raise SystemExit(1)
        return
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("plan",type=Path);a.add_argument("--out",required=True,type=Path);ns=a.parse_args()
    try:
        r=analyze(ns.plan,ns.out);print(json.dumps({"status":r["status"],"rows":r["rows_retained"],"analysis":str(ns.out/"analysis.json"),"operations":{k:v["status"] for k,v in r["operations"].items()},"issues":r["issues"]},ensure_ascii=False,allow_nan=False))
    except Exception as exc:print(json.dumps({"status":"failed","reason":str(exc)},ensure_ascii=False),file=sys.stderr);raise SystemExit(1)
    if r["status"]!="complete":raise SystemExit(2)
if __name__=="__main__":main()
