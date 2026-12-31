import json,tempfile
from pathlib import Path
from studio import run
def main():
    with tempfile.TemporaryDirectory() as td:
        d=Path(td)
        (d/"data.csv").write_text("cohort,x,y\nA,1,2\nA,2,4\nB,3,6\nB,4,8\n",encoding="utf-8")
        plan={"analysis":{"source":"data.csv","operations":[{"id":"mean","op":"describe","columns":["y"],"group":"cohort"}]},"figures":[{"id":"scatter","source":"@cleaned","chart":"scatter","x":"x","y":"y","group":"cohort","x_label":"Time (s)","y_label":"Response (V)"},{"id":"box","source":"@cleaned","chart":"box","x":"cohort","y":"y","x_label":"Cohort","y_label":"Response (V)"}]}
        file=d/"plan.json"; file.write_text(json.dumps(plan),encoding="utf-8")
        r=run(file,d/"ok")
        assert r["status"]=="complete" and len(r["figures"])==2
        assert r["analysis"]["rows_retained"]==4
        for f in r["figures"].values():
            assert f["quality"]["nonblank_png"] and f["quality"]["svg_text_count"]>0 and f["quality"]["pdf_header"]
            assert not f["quality"]["svg_labels_to_inspect"]
        for k in ("analysis/analysis.json","figures/scatter/figure.svg","figures/box/figure.png"):
            assert k in r["artifacts"]
        plan["figures"].append({"id":"bad","source":"@cleaned","chart":"scatter","x":"absent","y":"y","x_label":"X","y_label":"Y"})
        file.write_text(json.dumps(plan),encoding="utf-8")
        r=run(file,d/"partial")
        assert r["status"]=="partial" and r["figures"]["bad"]["status"]=="failed" and r["figures"]["scatter"]["status"]=="verified"
        print("PASS: batch analysis, two static charts, output index, nonblank and editable text, and honest partial failure")
if __name__=="__main__": main()