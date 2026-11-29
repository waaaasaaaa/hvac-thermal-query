# -*- coding: utf-8 -*-
"""Merge appendix5 part-1..6.csv into backend/app/core/data/duct_fittings.csv.

- Concatenate in part order, drop repeated header lines and BOM (utf-8-sig).
- Dedupe rows whose (fitting_id, spec, all param name/value pairs, zeta) are exact duplicates.
- Validate fitting_id against the 67-id scheme reference from the ask.
- Write UTF-8 (no BOM), LF, minimal quoting, fixed 14-column header.
- Re-read the written file and verify counts / id coverage / zeta-empty ids.
"""
import csv
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root (script at <root>/.zcode/appendix5/)
APPENDIX = os.path.join(BASE, ".zcode", "appendix5")
OUT = os.path.join(BASE, "backend", "app", "core", "data", "duct_fittings.csv")
PARTS = [os.path.join(APPENDIX, "part-%d.csv" % i) for i in range(1, 7)]

HEADER = ["fitting_id", "category", "name", "spec", "param1_name", "param1_value",
          "param2_name", "param2_value", "param3_name", "param3_value",
          "zeta", "basis", "page", "note"]

WHITELIST = set("""
cap_umbrella_plain cap_umbrella_diffuser cap_umbrella_inverted_cone canopy_hood
gradual_expansion_transition gradual_expansion_round gradual_expansion_rect
sudden_expansion_area_ratio sudden_contraction_area_ratio gradual_contraction_le45deg
elbow_round_square_curve elbow_rect_bend elbow_rect_right_angle_small_vane
elbow_rect_right_angle_airfoil_vane elbow_rect_right_angle_large_vane
z_bend_rect z_bend_round_30deg z_bend_rect_alt fan_outlet_taper
converging_tee_30deg_equal_z1 converging_tee_30deg_equal_z2
converging_tee_30deg_gt_z1 converging_tee_30deg_gt_z2
converging_tee_45deg_equal_z1 converging_tee_45deg_equal_z2
converging_tee_45deg_gt_z1 converging_tee_45deg_gt_z2
converging_tee_60deg_equal_z1 converging_tee_60deg_equal_z2
converging_tee_60deg_gt_z1 converging_tee_60deg_gt_z2
right_angle_tee_z12 right_angle_tee_z21
diverging_tee_branch_area_eq diverging_tee_branch_area_gt diverging_tee_straight
rect_tee round_tee rect_tee_90_suction_z2 rect_tee_90_suction_z3
rect_tee_90_supply_z2 rect_tee_90_supply_z3
cross_blowing_z1 cross_blowing_z2 cross_suction_z1 cross_suction_z2
side_outlet_supply_z0 side_outlet_supply_z1 side_outlet_suction_z0 side_outlet_suction_z1
side_grille_supply perforated_plate_supply duct_inlet_round_hood duct_inlet_rect_hood
duct_inlet_orifice_plate slotted_supply_baffled air_distributor_single air_distributor_double
diffuser_pan diffuser rect_damper_opposed_blade round_butterfly_damper rect_damper_parallel_4
slide_damper fixed_louvre_straight fixed_louvre_inclined adjustable_louvre
""".split())
assert len(WHITELIST) == 67, len(WHITELIST)


def dedup_key(row):
    return (row["fitting_id"], row["spec"],
            row["param1_name"], row["param1_value"],
            row["param2_name"], row["param2_value"],
            row["param3_name"], row["param3_value"], row["zeta"])


rows, seen, dupes, badfield, unknown = [], {}, [], [], set()
total_in = 0
for path in PARTS:
    part = os.path.basename(path)
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rdr = csv.reader(fh)
        for ln, fields in enumerate(rdr, 1):
            if not fields or all(not f.strip() for f in fields):
                continue
            if fields == HEADER:
                continue
            total_in += 1
            if len(fields) != len(HEADER):
                badfield.append((part, ln, len(fields)))
                continue
            row = dict(zip(HEADER, fields))
            fid = row["fitting_id"]
            if fid not in WHITELIST:
                unknown.add((part, ln, fid))
            key = dedup_key(row)
            if key in seen:
                dupes.append((part, ln, fid, seen[key]))
            else:
                seen[key] = "%s:%d" % (part, ln)
                rows.append(row)

with open(OUT, "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh, lineterminator="\n")
    w.writerow(HEADER)
    for row in rows:
        w.writerow([row[c] for c in HEADER])

print("input data rows:", total_in)
print("merged rows (deduped):", len(rows))
print("exact duplicates dropped:", len(dupes))
for d in dupes:
    print("  DUP dropped %s:%d %s (first kept at %s)" % d)
print("rows with wrong field count:", len(badfield), badfield[:5])
print("unknown fitting_ids:", sorted(unknown) if unknown else "none")

# --- verify the written file independently ---
with open(OUT, encoding="utf-8-sig", newline="") as fh:
    back = list(csv.DictReader(fh))
assert list(back[0].keys()) == HEADER, list(back[0].keys())
ids = {}
all_no_zeta = []
for r in back:
    ids.setdefault(r["fitting_id"], 0)
    ids[r["fitting_id"]] += 1
for fid in sorted(ids):
    if all(not r["zeta"].strip() for r in back if r["fitting_id"] == fid):
        all_no_zeta.append(fid)
keys = [dedup_key(r) for r in back]
print("written rows:", len(back))
print("written distinct fitting_ids:", len(ids))
print("ids not in whitelist:", sorted(set(ids) - WHITELIST) or "none")
print("whitelist ids missing:", sorted(WHITELIST - set(ids)) or "none")
print("duplicate keys in output:", len(keys) - len(set(keys)))
print("fitting_ids with every zeta empty:", all_no_zeta or "none")
print("raw bytes head:", open(OUT, "rb").read(20))
print("--- per-id row counts ---")
for fid in sorted(ids, key=lambda x: (x.split("_z")[0], x)):
    print(fid, ids[fid])
sys.exit(0)
