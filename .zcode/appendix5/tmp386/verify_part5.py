# -*- coding: utf-8 -*-
"""Verify part-5.csv: DictReader readback, per-id counts, full cell-by-cell
comparison against independently typed expected matrices, structural checks."""
import csv, sys
from collections import Counter

PATH = r"D:\WorkPlace\热力参数查询\.zcode\appendix5\part-5.csv"
HEADER = ["fitting_id","category","name","spec","param1_name","param1_value",
          "param2_name","param2_value","param3_name","param3_value","zeta","basis","page","note"]
B3 = "原文未注明具体断面"
B30 = "图内 v₀，原文未注明具体断面"
B2 = "按下标约定推断 v₁/v₂/v₃/v₀（原文仅注'按图内所示的速度值 v₀ 计算'）"
S1 = "No1（α=15°~90°）"; S2a = "No2（α=15°~60°）"; S2b = "No2（α=90°）"

errors = []
def chk(cond, msg):
    if not cond: errors.append(msg)

EXP = []
def add(id_, spec, p1, p2, zeta, basis, page, name):
    EXP.append(dict(id=id_, spec=spec, p1=p1, p2=p2, zeta=zeta, basis=basis, page=page, name=name))

# item 27 (书372)
V13 = ["0.1","0.2","0.3","0.4","0.5","0.6","0.8","1.0","1.2","1.4","1.6","1.8","2.0"]
M27 = {
 "15":["0.81","0.65","0.51","0.38","0.28","0.19","0.06","0.03","0.06","0.13","0.35","0.63","0.98"],
 "30":["0.84","0.69","0.56","0.44","0.34","0.26","0.16","0.11","0.13","0.23","0.37","0.60","0.89"],
 "45":["0.87","0.74","0.63","0.54","0.45","0.38","0.28","0.23","0.22","0.28","0.38","0.53","0.73"],
 "60":["0.90","0.82","0.79","0.66","0.59","0.53","0.43","0.36","0.32","0.31","0.33","0.37","0.44"],
 "90":["1.00"]*13}
for a,zs in M27.items():
    for v,z in zip(V13,zs):
        add("diverging_tee_branch_area_eq","",("alpha_deg",a),("v2_v1",v),z,B3,"372","分流三通·支管")

# item 28 (书372)
V17 = ["0","0.1","0.2","0.4","0.6","0.8","1.0","1.2","1.4","1.6","2.0","2.6","3.0","4.0","5.0","6.0","8.0"]
M28 = {
 "0":["1.0"]*4,
 "0.1":["0.92","0.94","0.97","1.0"],
 "0.2":["0.65","0.70","0.75","0.84"],
 "0.4":["0.38","0.46","0.60","0.76"],
 "0.6":["0.20","0.31","0.50","0.65"],
 "0.8":["0.09","0.25","0.51","0.80"],
 "1.0":["0.07","0.27","0.58","1.00"],
 "1.2":["0.12","0.36","0.74","1.23"],
 "1.4":["0.24","0.70","0.98","1.54"],
 "1.6":["0.46","0.80","1.30","1.98"],
 "2.0":["1.10","1.52","2.16","3.00"],
 "2.6":["2.75","3.23","4.10","5.15"],
 "3.0":["7.20","7.40","7.80","8.10"],
 "4.0":["14.1","14.2","14.8","15.0"],
 "5.0":["23.2","23.5","23.8","24.0"],
 "6.0":["34.2","34.5","35.0","35.0"],
 "8.0":["62.0","62.7","63.0","63.0"]}
for v,zs in M28.items():
    for a,z in zip(["15","30","45","60"],zs):
        add("diverging_tee_branch_area_gt","",("v2_v1",v),("alpha_deg",a),z,B3,"372","分流三通·支管")

# item 29 (书373)
COLS29 = [(S1,"0~1.0"),(S2a,"0~1.0"),(S2b,"0~0.4"),(S2b,"0.5"),(S2b,"0.6"),(S2b,"0.7"),(S2b,">0.8")]
M29 = {
 "0":["0.40","1.00","1.00","1.00","1.00","1.00","1.00"],
 "0.1":["0.32","0.81","0.81","0.81","0.81","0.81","0.81"],
 "0.2":["0.26","0.64","0.64","0.64","0.64","0.64","0.64"],
 "0.3":["0.20","0.50","0.50","0.52","0.52","0.50","0.50"],
 "0.4":["0.15","0.36","0.36","0.40","0.38","0.37","0.36"],
 "0.5":["0.10","0.25","0.25","0.30","0.28","0.26","0.25"],
 "0.6":["0.06","0.16","0.16","0.23","0.20","0.18","0.16"],
 "0.8":["0.02","0.04","0.04","0.16","0.12","0.07","0.04"],
 "1.0":["0.00","0.00","0.00","0.20","0.10","0.05","0.00"],
 "1.2":[None,"0.07","0.07","0.36","0.21","0.14","0.07"],
 "1.4":[None,"0.39","0.39","0.78","0.59","0.49",None],
 "1.6":[None,"0.90","0.90","1.36","1.15",None,None],
 "1.8":[None,"1.78","1.78","2.43",None,None,None],
 "2.0":[None,"3.20","3.20","4.00",None,None,None]}
for v,zs in M29.items():
    for (spec,f),z in zip(COLS29,zs):
        if z is None: continue
        add("diverging_tee_straight",spec,("v3_v1",v),("f3_f1",f),z,B3,"373","分流三通·直管")

# item 30 (书373)
for f,spec,z in [("0.5","分流","0.304"),("0.5","合流","0.233"),("1","分流","0.247"),("1","合流","0.072")]:
    add("rect_tee",spec,("f2_f1",f),None,z,B30,"373","矩形三通")

# item 31 (书373)
for l,z in zip(["0","0.10","0.20","0.30","0.40","0.50","0.60","0.70","0.80","0.90","1.0"],
               ["-0.13","-0.10","-0.07","-0.03","0","0.03","0.03","0.03","0.03","0.05","0.08"]):
    add("round_tee","合流",("l3_l1",l),None,z,B2,"373","圆形三通")
for r,z in zip(["0.5","0.75","1.0","1.5","2.0"],["1.10","0.60","0.40","0.25","0.20"]):
    add("round_tee","分流",("r0_d1",r),None,z,B2,"373","圆形三通")

# item 32 (书374)
V8 = ["0.1","0.2","0.3","0.4","0.5","0.6","0.7","0.8"]
M32z2 = {"0.1":["-0.60","-0.60","-0.60"],"0.2":["0.00","-0.20","-0.30"],"0.3":["0.40","0.00","-0.10"],
         "0.4":["1.20","0.25","0.00"],"0.5":["2.30","0.40","0.10"],"0.6":["3.60","0.70","0.20"],
         "0.7":[None,"1.00","0.30"],"0.8":[None,"1.50","0.40"]}
M32z3 = {"0.1":["0.20","0.20"],"0.2":["0.20","0.22"],"0.3":["0.10","0.25"],"0.4":["0.00","0.24"],
         "0.5":["-0.10","0.20"],"0.6":["-0.20","0.18"],"0.7":["-0.30","0.15"],"0.8":["-0.40","0.00"]}
for l,zs in M32z2.items():
    for f,z in zip(["0.25","0.5","1.0"],zs):
        if z is None: continue
        add("rect_tee_90_suction_z2","",("l2_l1",l),("f2_f3",f),z,B2,"374","90°矩形断面吸入三通")
for l,zs in M32z3.items():
    for f,z in zip(["0.5","1.0"],zs):
        add("rect_tee_90_suction_z3","",("l2_l1",l),("f2_f3",f),z,B2,"374","90°矩形断面吸入三通")

# item 33 (书374)
V9 = ["0.1","0.2","0.3","0.4","0.5","0.6","0.7","0.8","0.9"]
M33z2 = {"0.1":["0.70","0.61","0.65"],"0.2":["0.50","0.50","0.55"],"0.3":["0.60","0.40","0.40"],
         "0.4":["0.80","0.40","0.35"],"0.5":["1.25","0.50","0.35"],"0.6":["2.00","0.60","0.38"],
         "0.7":[None,"0.80","0.45"],"0.8":[None,"1.05","0.58"],"0.9":[None,"1.50","0.75"]}
M33z3 = {"0.1":["0.68",None,None],"0.2":["0.56",None,None],"0.3":["0.45",None,None],
         "0.4":["0.40","0.05","0.03"],"0.5":["0.30","0.15","0.05"],"0.6":["0.29","0.20","0.12"],
         "0.7":["0.29","0.30","0.20"],"0.8":["0.30","0.40","0.29"],"0.9":["0.38","0.46","0.35"]}
for l,zs in M33z2.items():
    for f,z in zip(["0.25","0.5","1.0"],zs):
        if z is None: continue
        add("rect_tee_90_supply_z2","",("l2_l1",l),("f2_f1",f),z,B2,"374","90°矩形断面送出三通")
for l,zs in M33z3.items():
    for f,z in zip(["0.5","1.0","0.25"],zs):  # 列序 0.5/1.0/0.25 照录
        if z is None: continue
        add("rect_tee_90_supply_z3","",("l2_l1",l),("f2_f1",f),z,B2,"374","90°矩形断面送出三通")

# items 34/35 (书374)
V6 = ["0.6","0.8","1.0","1.2","1.4","1.6"]
for v,z in zip(V6,["0","0","0","0","0","0"]):
    add("cross_blowing_z1","",("v2_v1",v),None,z,B2,"374","压出四通")
for v,z in zip(V6,["1.0","0.4","0.2","0.1","0.05","0"]):
    add("cross_blowing_z2","",("v2_v1",v),None,z,B2,"374","压出四通")
for v,z in zip(V6,["0.4","0.35","0.2","0.1","0","0"]):
    add("cross_suction_z1","",("v2_v1",v),None,z,B2,"374","吸入四通")
for v,z in zip(V6,["-1.8","-0.7","0","0.1","0.25","0.35"]):
    add("cross_suction_z2","",("v2_v1",v),None,z,B2,"374","吸入四通")

# ---------- read CSV ----------
with open(PATH, encoding="utf-8-sig", newline="") as fh:
    rows = list(csv.reader(fh))
chk(rows and rows[0] == HEADER, f"表头不符: {rows[0] if rows else '空文件'}")
data = rows[1:]
for i,r in enumerate(data, start=2):
    chk(len(r) == 14, f"第{i}行列数={len(r)} (应为14)")

with open(PATH, encoding="utf-8-sig", newline="") as fh:
    dr = list(csv.DictReader(fh))
chk(len(dr) == len(data), "DictReader 行数与 csv.reader 不一致")

# ---------- compare row-by-row ----------
chk(len(data) == len(EXP), f"数据行数 {len(data)} != 预期 {len(EXP)}")
for i,(r,e) in enumerate(zip(data,EXP), start=2):
    d = dict(zip(HEADER,r))
    ctx = f"第{i}行 [{e['id']} {e['spec']} {e['p1']} {e['p2']}]"
    chk(d["fitting_id"]==e["id"], f"{ctx} fitting_id={d['fitting_id']}")
    chk(d["spec"]==e["spec"], f"{ctx} spec={d['spec']}")
    chk(d["param1_name"]==e["p1"][0] and d["param1_value"]==e["p1"][1], f"{ctx} p1={d['param1_name']}={d['param1_value']}")
    if e["p2"] is None:
        chk(d["param2_name"]=="" and d["param2_value"]=="", f"{ctx} p2应为空: {d['param2_name']}={d['param2_value']}")
    else:
        chk(d["param2_name"]==e["p2"][0] and d["param2_value"]==e["p2"][1], f"{ctx} p2={d['param2_name']}={d['param2_value']}")
    chk(d["param3_name"]=="" and d["param3_value"]=="", f"{ctx} p3应为空")
    chk(d["zeta"]==e["zeta"], f"{ctx} zeta={d['zeta']} 预期 {e['zeta']}")
    chk(d["basis"]==e["basis"], f"{ctx} basis={d['basis']}")
    chk(d["page"]==e["page"], f"{ctx} page={d['page']}")
    chk(d["category"]=="三通四通", f"{ctx} category={d['category']}")
    chk(d["name"]==e["name"], f"{ctx} name={d['name']}")
    chk(d["note"]!="", f"{ctx} note 为空")

# ---------- duplicates ----------
seen = Counter()
for r in data:
    d = dict(zip(HEADER,r))
    key = (d["fitting_id"], d["spec"], d["param1_name"], d["param1_value"],
           d["param2_name"], d["param2_value"])
    seen[key]+=1
dups = {k:v for k,v in seen.items() if v>1}
chk(not dups, f"重复行: {list(dups)[:5]}")

cnt = Counter(dict(zip(HEADER,r))["fitting_id"] for r in data)
print("数据行数:", len(data))
for k in ["diverging_tee_branch_area_eq","diverging_tee_branch_area_gt","diverging_tee_straight",
          "rect_tee","round_tee","rect_tee_90_suction_z2","rect_tee_90_suction_z3",
          "rect_tee_90_supply_z2","rect_tee_90_supply_z3","cross_blowing_z1","cross_blowing_z2",
          "cross_suction_z1","cross_suction_z2"]:
    print(f"  {k}: {cnt.get(k,0)}")
print("fitting_id 种数:", len(cnt))
if errors:
    print("校验失败", len(errors), "处:")
    for e in errors[:40]: print("  -", e)
    sys.exit(1)
print("全部校验通过: 表头/列数/行数/逐格值/spec/basis/page/category/name/无重复行")
