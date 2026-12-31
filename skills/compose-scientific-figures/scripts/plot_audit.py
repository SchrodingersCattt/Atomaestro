#!/usr/bin/env python3
"""Source-linked scientific chart helper. All case-specific choices live in a plan."""
import argparse
import csv
import hashlib
import json
import math
import shutil
import sqlite3
from contextlib import closing
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
import numpy as np
import pandas as pd
from PIL import Image, ImageStat
from xml.etree import ElementTree as ET
from matplotlib import font_manager, ft2font
import warnings

ID = "__source_row__"
COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#000000"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*", "<", ">", "h", "+"]
HATCHES = ["", "//", "..", "xx", "\\", "++", "oo", "--", "||", "OO", "**", "/o"]
LINES = ["-", "--", "-.", ":"]

def sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else _sha(f)

def _sha(f):
    h = hashlib.sha256()
    for b in iter(lambda: f.read(1048576), b""):
        h.update(b)
    return h.hexdigest()

def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")

def quoted(name):
    return '"' + str(name).replace('"', '""') + '"'

def connect(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)

def load_source(path, plan):
    ext = path.suffix.lower()
    if ext in (".sqlite", ".sqlite3", ".db"):
        q = plan.get("query")
        if not q and plan.get("table"):
            q = "SELECT * FROM " + quoted(plan["table"])
        if not q or not q.lstrip().upper().startswith(("SELECT ", "SELECT\n", "WITH ")):
            raise ValueError("SQLite requires a single read-only SELECT or table.")
        with closing(connect(path)) as db:
            db.execute("PRAGMA query_only=ON")
            df = pd.read_sql_query(q, db)
    elif ext in (".xlsx", ".xls"):
        df = pd.read_excel(path, sheet_name=plan.get("sheet", 0))
        q = None
    elif ext in (".csv", ".tsv", ".txt"):
        delimiter=plan.get("delimiter", "\t" if ext == ".tsv" else ",")
        if not isinstance(delimiter,str) or len(delimiter)!=1:raise ValueError("Use a single explicit CSV delimiter.")
        with path.open(encoding="utf-8-sig",newline="") as src:
            header=next(csv.reader(src,delimiter=delimiter),[])
        if not header or any(not x.strip() for x in header) or len(header)!=len(set(header)):
            raise ValueError("Missing or duplicate CSV column names; resolve explicitly using the data dictionary.")
        df = pd.read_csv(path, sep=delimiter, keep_default_na=False, na_values=plan.get("na_values", [""]), dtype=str)
        q = None
    else:
        raise ValueError("Unsupported input format; convert with explicit source-linked code.")
    if not df.columns.is_unique:raise ValueError("Duplicate columns.")
    if ID in df:
        if not plan.get("preserve_source_rows"):raise ValueError("Reserved row ID. Set preserve_source_rows only for a verified derived table.")
        ids=pd.to_numeric(df[ID],errors="raise")
        if ids.isna().any() or not ids.is_unique or not np.isfinite(ids).all() or not (ids>0).all() or not (ids%1==0).all():raise ValueError("Invalid source row IDs.")
        df[ID]=ids.astype(int)
    else:df.insert(0,ID,np.arange(1,len(df)+1))
    return df, q

def inspect(path, plan):
    if path.suffix.lower() in (".sqlite", ".sqlite3", ".db") and not (plan.get("table") or plan.get("query")):
        with closing(connect(path)) as db:
            result = {}
            for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name"):
                result[t] = {"columns": [list(r) for r in db.execute("PRAGMA table_info(" + quoted(t) + ")")], "rows": db.execute("SELECT COUNT(*) FROM " + quoted(t)).fetchone()[0]}
            return {"source": str(path), "sha256": sha(path), "tables": result}
    df, q = load_source(path, plan)
    return {"source": str(path), "sha256": sha(path), "query": q, "rows": len(df), "duplicates": int(df.drop(columns=ID).duplicated().sum()),
            "columns": [{"name": str(c), "dtype": str(df[c].dtype), "numeric_parseable": int(numeric(df[c]).notna().sum()), "missing": int(df[c].isna().sum()), "distinct": int(df[c].nunique(dropna=True))} for c in df if c != ID]}

def numeric(s):
    a = pd.to_numeric(s, errors="coerce")
    return a.where(np.isfinite(a))

def calculate(raw, p):
    kind = p["chart"]
    x, y, g = p.get("x"), p.get("y"), p.get("group")
    cols = list(dict.fromkeys(c for c in ([x,y,g] if kind != "correlation" else p["columns"]) if c))
    if not cols or ID in cols or not all(c in raw for c in cols):
        raise ValueError("Missing or invalid columns in plan: " + str(cols))
    if kind == "correlation":
        if len(cols) < 2 or g:
            raise ValueError("Correlation needs at least two columns, without a group.")
    elif not x or (kind in ("scatter","line","box") and not y) or (kind=="bar" and p.get("aggregation")!="count" and not y):
        raise ValueError("Chart requires explicit columns.")
    d = raw[[ID]+cols].copy()
    numerical = cols if kind=="correlation" else ([x,y] if kind=="scatter" else [x,y] if kind=="line" and p.get("x_kind")!="datetime" else [y] if kind in ("line","box","bar") and y else [x] if kind=="hist" else [])
    bad = {}
    for c in numerical:
        if c is None:
            continue
        a = numeric(d[c]); bad[c] = int((d[c].notna() & a.isna()).sum()); d[c] = a
    if kind=="line" and p.get("x_kind")=="datetime":
        a=pd.to_datetime(d[x], errors="coerce"); bad[x]=int((d[x].notna() & a.isna()).sum()); d[x]=a
    valid = d.dropna(subset=cols)
    excluded = d.loc[~d[ID].isin(valid[ID]),[ID]].copy()
    excluded["reason"] = [";".join(str(c) for c in cols if pd.isna(d.loc[i,c])) for i in excluded.index]
    rows, links = [], []
    def add(values, ids):
        pid = len(rows)+1
        rows.append({"primitive":pid, **values})
        links.extend({"primitive":pid, ID:int(r)} for r in ids)
    def groups(frame):
        if g:
            return [(str(k),z) for k,z in frame.groupby(g,sort=False,dropna=False)]
        return [("",frame)]
    if kind=="correlation":
        method=p.get("method","pearson")
        if method not in ("pearson","spearman"):
            raise ValueError("Correlation method must be pearson or spearman.")
        for a in cols:
            for b in cols:
                pair=pd.DataFrame({ID:d[ID],"first":d[a],"second":d[b]}).dropna(subset=["first","second"])
                coeff=pair["first"].corr(pair["second"],method=method) if len(pair)>1 and pair["first"].nunique()>1 and pair["second"].nunique()>1 else np.nan
                add({"x":a,"y":b,"value":coeff,"n":len(pair)},pair[ID])
        excluded=excluded.iloc[0:0]
    elif kind in ("scatter","line"):
        for label,z in groups(valid):
            if kind=="line":
                z=z.sort_values(x,kind="stable")
            for _,r in z.iterrows():
                add({"group":label,"x":r[x],"y":r[y],"n":1},[r[ID]])
    elif kind=="bar":
        agg=p.get("aggregation")
        err=p.get("error","none")
        if agg not in ("count","mean","median","sum") or err not in ("none","sd","sem","ci95") or (err!="none" and agg!="mean"):
            raise ValueError("Choose a documented aggregation and supported error definition.")
        for label,z in groups(valid):
            for category,w in z.groupby(x,sort=False,dropna=False):
                n=len(w); value=float(n if agg=="count" else getattr(w[y],agg)())
                error=float(w[y].std(ddof=1) / (math.sqrt(n) if err in ("sem","ci95") else 1)) if err!="none" and n>1 else np.nan
                if err=="ci95" and n>1:
                    from scipy.stats import t
                    error*=float(t.ppf(.975,n-1))
                add({"group":label,"x":str(category),"y":value,"error":error,"n":n},w[ID])
    elif kind=="hist":
        if not len(valid): raise ValueError("No valid histogram values.")
        edges=np.histogram_bin_edges(valid[x],bins=p.get("bins",10))
        for label,z in groups(valid):
            for i,(left,right) in enumerate(zip(edges[:-1],edges[1:])):
                w=z[(z[x]>=left) & ((z[x]<=right) if i==len(edges)-2 else (z[x]<right))]
                add({"group":label,"left":float(left),"right":float(right),"n":len(w)},w[ID])
            if sum(r["n"] for r in rows if r["group"]==label)!=len(z):
                raise ValueError("Bins omit observations.")
    elif kind=="box":
        for label,z in groups(valid):
            for category,w in z.groupby(x,sort=False,dropna=False):
                v=w[y].to_numpy(dtype=float)
                q1,md,q3=np.quantile(v,[.25,.5,.75]); iqr=q3-q1
                add({"group":label,"x":str(category),"q1":q1,"median":md,"q3":q3,"lower":min(v[v>=q1-1.5*iqr]),"upper":max(v[v<=q3+1.5*iqr]),"n":len(v)},w[ID])
    else:
        raise ValueError("Unsupported chart; use custom editable analysis for this task.")
    if not rows:
        raise ValueError("No valid visual primitives.")
    stats={"rows_input":len(raw),"rows_complete_for_selected_columns":len(valid),"duplicates_retained":int(raw.drop(columns=ID).duplicated().sum()),"missing_by_column":{c:int(raw[c].isna().sum()) for c in cols},"numeric_or_date_coercion_failures":bad,"excluded_row_count":len(excluded),"pairwise_complete":kind=="correlation"}
    return pd.DataFrame(rows),pd.DataFrame(links,columns=["primitive",ID]),excluded,stats,d

def overlay_points(data,links,d,p):
    if not p.get("show_points"):return None
    if p["chart"] not in ("bar","box") or not p.get("y") or p["chart"]=="bar" and p.get("aggregation") not in ("mean","median"):
        raise ValueError("Raw point overlay needs a box or mean/median bar, not count/sum.")
    cats=data.x.drop_duplicates().tolist();groups=data.group.drop_duplicates().tolist();width=.8/max(len(groups),1)
    vals=d.set_index(ID)[p["y"]];rows=[]
    for r in data.itertuples():
        ids=sorted((int(x) for x in links.loc[links.primitive==r.primitive,ID]),key=lambda i:hashlib.sha256(f"{r.primitive}:{i}".encode()).digest())
        pos=cats.index(r.x)+(groups.index(r.group)-(len(groups)-1)/2)*width
        offsets=np.linspace(-width*.24,width*.24,len(ids)) if len(ids)>1 else [0.]
        rows.extend({"primitive":int(r.primitive),ID:i,"category":r.x,"group":r.group,"x_position":pos+float(dx),"y":float(vals.loc[i])} for i,dx in zip(ids,offsets))
    return pd.DataFrame(rows)

def visible_labels(data,p):
    labels=[str(p["x_label"]),str(p["y_label"])]
    if p.get("title"):labels.append(str(p["title"]))
    k=p["chart"]
    if k in ("bar","box"):labels.extend(str(x) for x in data.x.drop_duplicates())
    elif k=="correlation":labels.extend(str(x) for x in p["columns"]);labels.append(p.get("method","pearson").capitalize()+" r")
    if k!="correlation":labels.extend(str(x) for x in data.group.drop_duplicates() if str(x))
    return list(dict.fromkeys(labels))

def pick_font(data,p):
    labels=visible_labels(data,p)
    chars={ord(c) for text in labels for c in text if ord(c)>31 and not c.isspace()}
    candidates=[p["font_family"]] if p.get("font_family") else ["DejaVu Sans","Arial","Noto Sans CJK SC","Microsoft YaHei","SimHei","PingFang SC","WenQuanYi Zen Hei","Noto Sans","Arial Unicode MS"]
    for family in candidates:
        try:
            path=font_manager.findfont(font_manager.FontProperties(family=[family]),fallback_to_default=False)
            if chars<=set(ft2font.FT2Font(path).get_charmap()):return family
        except ValueError:pass
    raise ValueError("No installed font covers requested labels; install/select a font with the needed glyphs (font_family), do not silently replace text.")

def audit_rendered_text(out,data,p):
    root=ET.parse(out/"figure.svg").getroot()
    texts=["".join(el.itertext()).strip() for el in root.iter() if el.tag.rsplit("}",1)[-1]=="text"]
    if not texts:raise ValueError("Rendered SVG has no editable text.")
    labels=visible_labels(data,p)
    math_labels=[x for x in labels if "$" in x]
    missing=[x for x in labels if x not in math_labels and not all(part.strip() in texts for part in x.splitlines() if part.strip())]
    if missing:raise ValueError("Rendered SVG dropped or changed expected category/axis/legend label(s): "+str(missing))
    pdf=(out/"figure.pdf").read_bytes()
    if not pdf.startswith(b"%PDF-") or not any(x in pdf for x in (b"/FontFile2",b"/FontFile3",b"/FontFile ")):
        raise ValueError("PDF missing a font-embedding record; inspect export.")
    return {"svg_text_count":len(texts),"exact_plain_labels":len(labels)-len(math_labels),"math_labels_to_review":math_labels,"pdf_embedded_font_record":True}

def figure(data, links, d,p,out):
    k=p["chart"]
    if not p.get("x_label") or not p.get("y_label"):
        raise ValueError("Explicit axis labels are required (include known units).")
    dpi=int(p.get("dpi",300)); w=float(p.get("width_mm",100)); h=float(p.get("height_mm",75))
    if dpi<300 or w<=0 or h<=0: raise ValueError("Invalid export dimensions or dpi.")
    fontpt=float(p.get("font_size_pt",9));
    if not 6<=fontpt<=24:raise ValueError("font_size_pt must be a physical point size between 6 and 24.")
    plt.rcParams.update({"font.family":pick_font(data,p),"font.size":fontpt,"axes.labelsize":fontpt,"axes.titlesize":fontpt+1,"axes.spines.top":False,"axes.spines.right":False,"svg.fonttype":"none","pdf.fonttype":42,"axes.linewidth":0.7,"savefig.dpi":dpi})
    fig,ax=plt.subplots(figsize=(w/25.4,h/25.4),layout="constrained")
    labels=[] if k=="correlation" else data["group"].drop_duplicates().tolist()
    if len(labels)>12: raise ValueError("Too many groups; use separate panels.")
    if k in ("scatter","line"):
        for i,label in enumerate(labels):
            z=data[data.group==label]; xs=z.x
            if p.get("x_kind")=="datetime": xs=pd.to_datetime(xs)
            ox={"color":COLORS[i%len(COLORS)],"marker":MARKERS[i%len(MARKERS)],"label":label or None}
            if k=="scatter": ax.scatter(xs,z.y,s=16,alpha=.8,**ox)
            else: ax.plot(xs,z.y,linewidth=1,markersize=3,linestyle=LINES[i%len(LINES)],**ox)
    elif k in ("bar","box"):
        cats=data.x.drop_duplicates().tolist(); width=.8/max(len(labels),1)
        for i,label in enumerate(labels):
            z=data[data.group==label]; pos=[cats.index(v) + (i-(len(labels)-1)/2)*width for v in z.x]
            color=COLORS[i%len(COLORS)]
            if k=="bar":
                ax.bar(pos,z.y,width=width*.9,color=color,edgecolor="black",linewidth=.5,hatch=HATCHES[i],alpha=.55 if p.get("show_points") else 1,label=label or None)
                for xx,(_,r) in zip(pos,z.iterrows()):
                    if pd.notna(r.error): ax.errorbar(xx,r.y,yerr=r.error,fmt="none",ecolor="black",capsize=2)
            else:
                yy=p["y"]
                vals=[d.loc[d[ID].isin(links.loc[links.primitive==r.primitive,ID]),yy].to_numpy(dtype=float) for _,r in z.iterrows()]
                b=ax.boxplot(vals,positions=pos,widths=width*.75,patch_artist=True,manage_ticks=False,showfliers=not p.get("show_points"),medianprops={"color":"black"})
                for patch in b["boxes"]: patch.set_facecolor(color); patch.set_alpha(.6); patch.set_hatch(HATCHES[i])
                if label: b["boxes"][0].set_label(label)
        points=overlay_points(data,links,d,p)
        if points is not None:
            ax.scatter(points.x_position,points.y,s=9,color="#222222",alpha=.7,linewidths=0,zorder=5)
        ax.set_xticks(range(len(cats)),cats)
        if k=="bar":
            if p.get("yscale","linear")!="linear": raise ValueError("Bars require linear zero baseline; use other chart.")
            # Include zero without clipping visible raw points or uncertainty endpoints.
            low=float(data.y.min());high=float(data.y.max())
            valid_error=data.error.notna()
            if valid_error.any():
                low=min(low,float((data.y[valid_error]-data.error[valid_error]).min()))
                high=max(high,float((data.y[valid_error]+data.error[valid_error]).max()))
            if points is not None and len(points):
                low=min(low,float(points.y.min()));high=max(high,float(points.y.max()))
            if low>=0: ax.set_ylim(bottom=0)
            elif high<=0: ax.set_ylim(top=0)
        if len(cats)>5: ax.tick_params(axis="x",labelrotation=35)
    elif k=="hist":
        for i,label in enumerate(labels):
            z=data[data.group==label]
            ax.stairs(z.n.to_numpy(),np.r_[z.left.iloc[0],z.right.to_numpy()],color=COLORS[i%len(COLORS)],linestyle=LINES[i%4],label=label or None,linewidth=1.3)
        ax.set_ylim(bottom=0); ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    elif k=="correlation":
        cols=p["columns"]; mat=data.pivot(index="y",columns="x",values="value").reindex(index=cols,columns=cols)
        im=ax.imshow(mat,vmin=-1,vmax=1,cmap="RdBu_r")
        ax.set_xticks(range(len(cols)),cols,rotation=45,ha="right"); ax.set_yticks(range(len(cols)),cols)
        cb=fig.colorbar(im,ax=ax,shrink=.8); cb.set_label(p.get("method","pearson").capitalize()+" r")
        if len(cols)<=8:
            for iy,a in enumerate(cols):
                for ix,b in enumerate(cols):
                    v=mat.loc[a,b]
                    ax.text(ix,iy,f"{v:.2f}" if pd.notna(v) else "NA",ha="center",va="center",fontsize=7,color="white" if pd.notna(v) and abs(v)>.6 else "black")
    for key,values in [("xscale",data.x if k in ("scatter","line") else None),("yscale",data.y if k in ("scatter","line") else None)]:
        scale=p.get(key,"linear")
        if scale not in ("linear","log"): raise ValueError("Unsupported axis scaling.")
        if scale=="log" and (values is None or p.get("x_kind")=="datetime" and key=="xscale" or not (pd.to_numeric(values,errors="coerce")>0).all()):
            raise ValueError("Log axes require positive numeric plotted values.")
        # Reassigning a linear scale resets FixedLocator/Formatter and date locators.
        # Leaving the default scale alone preserves the categorical labels.
        if scale=="log":
            (ax.set_xscale if key=="xscale" else ax.set_yscale)(scale)
    ax.set_xlabel(p["x_label"]); ax.set_ylabel(p["y_label"])
    if p.get("title"): ax.set_title(p["title"])
    if any(labels): ax.legend(frameon=False,fontsize=fontpt)
    if k!="correlation": ax.grid(axis="y",alpha=.16,linewidth=.5)
    try:
        fig.canvas.draw()
        renderer=fig.canvas.get_renderer()
        if k in ("bar","box"):
            labels_visible=[x.get_window_extent(renderer) for x in ax.get_xticklabels() if x.get_visible() and x.get_text()]
            for j,left in enumerate(labels_visible):
                for right in labels_visible[j+1:]:
                    if left.overlaps(right):
                        raise ValueError("Category labels overlap at requested physical size; enlarge width, reduce categories per panel or use a custom faceted figure.")
        with warnings.catch_warnings(record=True) as observed:
            warnings.simplefilter("always")
            for suffix in ("svg","png","pdf"):
                fig.savefig(out/("figure."+suffix),dpi=dpi)
        if any("Glyph" in str(w.message) and "missing from font" in str(w.message) for w in observed):
            raise ValueError("Rendered figure contains missing font glyphs.")
    finally:
        plt.close(fig)

def echarts_option(data,p):
    """Publication-style SVG renderer option derived from exactly the saved visual primitives.
    Return None rather than silently omit uncertainty/box outlier or unsupported encodings."""
    k=p["chart"]
    if p.get("show_points") or k=="box" or (k=="bar" and p.get("error","none")!="none"):return None
    if k not in ("scatter","line","bar","hist","correlation"):return None
    # 1000 px internal chart design; scale font for physical page width.
    fs=round(float(p.get("font_size_pt",9))*25.4/72*1000/float(p.get("width_mm",100)),1)
    if fs<11:fs=11
    symbols=["circle","rect","triangle","diamond","pin","roundRect"]
    axes={"axisLine":{"show":True,"lineStyle":{"color":"#222","width":1.2}},"axisTick":{"show":True,"length":5},"axisLabel":{"color":"#111","fontSize":fs*.92},"splitLine":{"show":False},"nameTextStyle":{"fontSize":fs,"color":"#111"}}
    def axis(label,typ,**kwargs):
        return {**axes,"type":typ,"name":label,"nameLocation":"middle","nameGap":fs*2.2,**kwargs}
    def group_series(label,i):
        return {"name":str(label) if label else "Data","itemStyle":{"color":COLORS[i%len(COLORS)],"opacity":1},"symbol":symbols[i%len(symbols)],"lineStyle":{"color":COLORS[i%len(COLORS)],"width":1.5,"type":["solid","dashed","dotted"][i%3]}}
    labels=[] if k=="correlation" else data.group.drop_duplicates().tolist()
    groups=any(labels)
    opt={"animation":False,"backgroundColor":"#fff","textStyle":{"fontFamily":"Arial, DejaVu Sans, sans-serif","fontSize":fs,"color":"#111"},
        "grid":{"left":min(230,round(fs*4.4)),"right":36,"top":round(fs*(2.2 if groups or p.get("title") else 1.0)),"bottom":min(210,round(fs*3.7))},
        "tooltip":{"trigger":"item","confine":True},"series":[]}
    if p.get("title"):
        opt["title"]={"text":str(p["title"]),"left":"center","textStyle":{"fontSize":fs,"fontWeight":"normal","color":"#111"}}
    if groups:opt["legend"]={"top":round(fs*1.2) if p.get("title") else 0,"textStyle":{"fontSize":fs*.85,"color":"#111"}}
    if k in ("scatter","line"):
        xtype="time" if p.get("x_kind")=="datetime" else "log" if p.get("xscale")=="log" else "value"
        opt["xAxis"]=axis(p["x_label"],xtype,scale=True);opt["yAxis"]=axis(p["y_label"],"log" if p.get("yscale")=="log" else "value",scale=True)
        for i,label in enumerate(labels):
            z=data[data.group==label];values=[[(pd.Timestamp(x).isoformat() if xtype=="time" else float(x)),float(y)] for x,y in zip(z.x,z.y)]
            opt["series"].append({**group_series(label,i),"type":k,"symbolSize":max(6,round(fs*.45)),"data":values,**({"showSymbol":True,"connectNulls":False} if k=="line" else {})})
    elif k=="bar":
        cats=data.x.drop_duplicates().tolist();opt["xAxis"]=axis(p["x_label"],"category",data=cats,axisLabel={**axes["axisLabel"],"interval":0,"rotate":25 if len(cats)>5 else 0})
        opt["yAxis"]=axis(p["y_label"],"value",scale=False)
        for i,label in enumerate(labels):
            z=data[data.group==label];by=dict(zip(z.x,z.y));values=[float(by[v]) if v in by else None for v in cats]
            opt["series"].append({**group_series(label,i),"type":"bar","barMaxWidth":70,"data":values})
    elif k=="hist":
        opt["xAxis"]=axis(p["x_label"],"value",scale=True);opt["yAxis"]=axis(p["y_label"],"value",min=0,minInterval=1)
        for i,label in enumerate(labels):
            z=data[data.group==label]; values=[]
            for r in z.itertuples():values.extend([[float(r.left),int(r.n)],[float(r.right),int(r.n)]])
            opt["series"].append({**group_series(label,i),"type":"line","showSymbol":False,"data":values})
    else:
        cols=p["columns"];opt["grid"]["right"]=min(180,round(fs*5));opt["xAxis"]=axis(p["x_label"],"category",data=cols,axisLabel={**axes["axisLabel"],"interval":0,"rotate":35})
        opt["yAxis"]=axis(p["y_label"],"category",data=cols,inverse=True)
        values=[[cols.index(r.x),cols.index(r.y),float(r.value),int(r.n)] for r in data.itertuples() if pd.notna(r.value)]
        opt["visualMap"]={"min":-1,"max":1,"dimension":2,"right":4,"top":"middle","orient":"vertical","calculable":False,"textStyle":{"fontSize":fs*.8},"inRange":{"color":["#27618a","#fff","#b83d39"]}}
        opt["series"]=[{"type":"heatmap","data":values,"label":{"show":False},"encode":{"x":0,"y":1,"value":2,"tooltip":[2,3]}}]
    return opt


def caption_counts(data,p):
    k=p["chart"]
    if k=="correlation":
        return f"Pairwise sample n ranges {int(data.n.min())}–{int(data.n.max())}; undefined coefficients are labeled NA."
    if k in ("bar","box"):
        if len(data)<=12:
            return "Observation counts: "+", ".join(f"{r.group+' / ' if r.group else ''}{r.x}: n={int(r.n)}" for r in data.itertuples())+"."
        return f"Per-category observation n ranges {int(data.n.min())}–{int(data.n.max())}; full counts in plot_data.csv."
    grouped=data.groupby("group",sort=False).n.sum()
    return "Observation counts: "+", ".join(f"{g or 'all'}: n={int(n)}" for g,n in grouped.items())+"."

def render(plan_path,out,snapshot=None):
    p=json.loads(plan_path.read_text(encoding="utf-8"))
    out.mkdir(parents=True,exist_ok=True)
    source=(plan_path.parent/Path(p["source"])).resolve()
    if snapshot:
        raw=pd.read_csv(snapshot,keep_default_na=False,na_values=[""],dtype=str)
        raw[ID]=pd.to_numeric(raw[ID],errors="raise").astype(int)
        if ID not in raw: raise ValueError("Snapshot lacks row identifiers.")
        q=p.get("query")
        source_hash=sha(snapshot)
    else:
        raw,q=load_source(source,p); source_hash=sha(source)
    original=None
    if not snapshot and source.stat().st_size <= 64*1024**2:
        original="original_input"+source.suffix.lower()
        if source!=(out/original).resolve(): shutil.copyfile(source,out/original)
    raw.to_csv(out/"raw_snapshot.csv",index=False,lineterminator="\n")
    data,links,excluded,stats,d=calculate(raw,p)
    data.to_csv(out/"plot_data.csv",index=False); links.to_csv(out/"mapping.csv",index=False); excluded.to_csv(out/"exclusions.csv",index=False)
    points=overlay_points(data,links,d,p)
    if points is not None:points.to_csv(out/"overlay_points.csv",index=False)
    figure(data,links,d,p,out)
    option=echarts_option(data,p)
    if option is not None: write_json(out/"echarts-option.json",option)
    write_json(out/"plan.json",p)
    (out/"caption.txt").write_text(f"{p.get('title',p['chart'])}. {p['x_label']} and {p['y_label']}. Source: {Path(p['source']).name}; {stats['rows_input']} input rows, {stats['rows_complete_for_selected_columns']} complete across selected columns; {stats['excluded_row_count']} excluded rows. {('Pairwise complete observations; '+p.get('method','pearson')+' r.') if p['chart']=='correlation' else ''} {('Aggregation: '+p['aggregation']+'. Error bars: '+{'none':'none','sd':'sample standard deviation (ddof=1)','sem':'standard error of mean (sample SD / sqrt(n); independent observations assumed)','ci95':'two-sided 95% Student-t interval of mean (independent observations assumed)'}[p.get('error','none')]+'. Sample counts in plot_data.csv; n<2 uncertainty undefined.') if p['chart']=='bar' else ''} {('Histogram counts; last bin includes right edge.') if p['chart']=='hist' else ''} {('Boxes show median, quartiles, 1.5 IQR whiskers.') if p['chart']=='box' else ''}\n",encoding="utf-8")
    with (out/"caption.txt").open("a",encoding="utf-8") as cap:cap.write(caption_counts(data,p)+"\n")
    if points is not None:
        with (out/"caption.txt").open("a",encoding="utf-8") as cap:cap.write("Black dots: individual source observations; deterministic horizontal jitter only, exact y values and source IDs in overlay_points.csv.\n")
    if Path(__file__).resolve()!=(out/"plot.py").resolve(): shutil.copyfile(__file__,out/"plot.py")
    tracked=["raw_snapshot.csv","plot_data.csv","mapping.csv","exclusions.csv","figure.png","figure.svg","figure.pdf","plan.json","caption.txt","plot.py"]
    if points is not None:tracked.append("overlay_points.csv")
    if original: tracked.append(original)
    if option is not None:tracked.append("echarts-option.json")
    write_json(out/"audit.json",{"original_copy":original,"status":"complete","source":str(p["source"]),"source_sha256":source_hash,"snapshot_replay":bool(snapshot),"query":q,"plan":p,"statistics":stats,"versions":{"python":sys.version.split()[0],"pandas":pd.__version__,"numpy":np.__version__,"matplotlib":matplotlib.__version__},"artifacts":{f:sha(out/f) for f in tracked}})
    return verify(out)

def verify(out):
    a=json.loads((out/"audit.json").read_text(encoding="utf-8")); p=a["plan"]
    for f,h in a["artifacts"].items():
        if sha(out/f)!=h: raise ValueError("Artifact changed: "+f)
    if a.get("original_copy"):
        src=out/a["original_copy"]
        if sha(src)!=a["source_sha256"]: raise ValueError("Original input hash mismatch.")
        raw,_=load_source(src,p)
        if raw.to_csv(index=False,lineterminator="\n")!=(out/"raw_snapshot.csv").read_text(encoding="utf-8"): raise ValueError("Snapshot differs from original input.")
    else:
        raw=pd.read_csv(out/"raw_snapshot.csv",keep_default_na=False,na_values=[""],dtype=str)
        raw[ID]=pd.to_numeric(raw[ID],errors="raise").astype(int)
    data,links,excluded,stats,d=calculate(raw,p)
    # Compare the persisted CSV representation, including datetime and blanks, then hash-check figures.
    tables=[("plot_data.csv",data),("mapping.csv",links),("exclusions.csv",excluded)]
    points=overlay_points(data,links,d,p)
    if points is not None:tables.append(("overlay_points.csv",points))
    for name,df in tables:
        from io import StringIO
        expected=pd.read_csv(StringIO(df.to_csv(index=False)),keep_default_na=False,dtype=str)
        actual=pd.read_csv(out/name,keep_default_na=False,dtype=str)
        pd.testing.assert_frame_equal(expected,actual,check_dtype=False,rtol=1e-9,atol=1e-12)
    if stats!=a["statistics"]: raise ValueError("Statistics mismatch.")
    if "echarts-option.json" in a["artifacts"] and echarts_option(data,p)!=json.loads((out/"echarts-option.json").read_text(encoding="utf-8")):raise ValueError("Interactive chart values/options differ from canonical plot data.")
    with Image.open(out/"figure.png") as im:
        im.verify()
    with Image.open(out/"figure.png") as im:
        px=im.size; dpi=im.info.get("dpi",(0,0))
    target=(p.get("width_mm",100)/25.4*p.get("dpi",300),p.get("height_mm",75)/25.4*p.get("dpi",300))
    if max(abs(x-y) for x,y in zip(px,target))>2 or min(dpi)<299: raise ValueError("Export size/dpi mismatch.")
    with Image.open(out/"figure.png") as im:
        extrema=ImageStat.Stat(im.convert("RGB")).extrema
        if max(hi-lo for lo,hi in extrema)<10:raise ValueError("Blank or nearly uniform raster output.")
    appearance=audit_rendered_text(out,data,p)
    return {"appearance":appearance,"status":"verified","chart":p["chart"],"primitives":len(data),"mapping_rows":len(links),"png_pixels":px,"dpi":dpi,"warnings":{"excluded_rows":stats["excluded_row_count"],"invalid":stats["numeric_or_date_coercion_failures"]}}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sp=parser.add_subparsers(dest="command",required=True)
    i=sp.add_parser("inspect"); i.add_argument("source",type=Path); i.add_argument("--table"); i.add_argument("--query")
    r=sp.add_parser("render"); r.add_argument("plan",type=Path); r.add_argument("--out",type=Path,required=True); r.add_argument("--snapshot",type=Path)
    v=sp.add_parser("verify"); v.add_argument("directory",type=Path)
    arg=parser.parse_args()
    try:
        result=inspect(arg.source,vars(arg)) if arg.command=="inspect" else render(arg.plan,arg.out,arg.snapshot) if arg.command=="render" else verify(arg.directory)
        print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    except Exception as e:
        print(json.dumps({"status":"failed","error":str(e)},ensure_ascii=False),file=sys.stderr)
        raise SystemExit(1)
if __name__=="__main__": main()

