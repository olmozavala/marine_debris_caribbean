"""Export chart-ready JSON for the summary page.

Reads only files that already exist in the repository and in the enclosing
project folder; it does not need the COAPS file systems and runs nothing from
the pipeline.

Sources
  ../StatsFromCaribbeanRun/*.docx   text copies of the per-country statistics
                                    (sum_from_*CBS.txt / sum_to_*CBS.txt), years 2017-2021
  ../StatsFromGlobal/ReachedTablesDataCaribbean.json   November 2021 table from the global run
  data/processed/*_all_[xyw].cvs    global release locations and weights
  data/coasts_uniform.csv           uniform coastal release locations
  data/Region/Caribbean_ROI_90Deg.shp   region of interest

Run from the repository root:  python summary/export_results.py
"""
import ast
import csv
import glob
import json
import re
import struct
import subprocess
import zipfile
from os.path import abspath, dirname, join
from xml.etree import ElementTree as ET

HERE = dirname(abspath(__file__))
REPO = dirname(HERE)
PROJ = dirname(REPO)
CAR = join(PROJ, "StatsFromCaribbeanRun")
GLB = join(PROJ, "StatsFromGlobal")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
YEARS = [2017, 2018, 2019, 2020, 2021]


def docx_lines(path):
    """Paragraph text of a .docx, one string per paragraph (standard library only)."""
    root = ET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = []
    for p in root.iter(W + "p"):
        s = "".join(t.text or "" for t in p.iter(W + "t"))
        if s.strip():
            out.append(s.strip())
    return out


def num(s):
    return int(s.strip().replace(",", ""))


def parse_examples(path):
    """Blocks of the form 'From VEN [Venezuela] - Global Experiment' / '2017:' / rows."""
    blocks, cur, year = [], None, None
    for line in docx_lines(path):
        m = re.match(r"(From|To) (\w{3}) \[(.+?)\]\s*[–-]\s*(.+?) Experiment", line)
        if m:
            cur = {"dir": m.group(1).lower(), "iso": m.group(2), "name": m.group(3),
                   "label": m.group(4).strip(), "years": {}}
            blocks.append(cur)
            continue
        m = re.match(r"(\d{4})(_12)?:\s*$", line)
        if m:
            year = int(m.group(1))
            cur["years"][year] = {"total": None, "fate": {}, "rows": []}
            continue
        parts = [p.strip() for p in line.split(";")]
        y = cur["years"][year]
        if "tons" in parts:
            y["total"] = num(parts[0])
        elif len(parts) == 3:  # fate rows: tons; [pct]; label
            y["fate"][parts[2].rstrip(":")] = (num(parts[0]), float(parts[1].strip("[]% ")))
        elif len(parts) == 4:  # tons; [pct]; ISO; [Country]
            y["rows"].append((parts[3].strip("[] "), num(parts[0]), float(parts[1].strip("[]% "))))
    return blocks


def parse_all(path):
    """'head -1 C2017_12/sum_from_*CBS.txt' followed by one total per country."""
    data, year = {}, None
    for line in docx_lines(path):
        m = re.match(r"head -1 C(\d{4})_12", line)
        if m:
            year = int(m.group(1))
            continue
        parts = [p.strip() for p in line.split(";")]
        iso, name = parts[-2], parts[-1].rstrip(":").strip("[] ")
        data.setdefault(iso, {"name": name, "tons": {}})["tons"][year] = num(parts[0])
    return data


def read_xyw(prefix):
    cols = []
    for k in "xyw":
        with open(join(REPO, "data", "processed", f"{prefix}_all_{k}.cvs")) as f:
            cols.append([float(v) for v in f.read().split()])
    return cols


def roi_vertices(shp):
    """Outer ring of the first polygon of an ESRI shapefile (standard library only)."""
    b = open(shp, "rb").read()
    rec = b[100 + 8:]
    nparts, npts = struct.unpack("<2i", rec[36:44])
    off = 44 + 4 * nparts
    return [struct.unpack("<2d", rec[off + 16 * i: off + 16 * i + 16]) for i in range(npts)]


def tons(v):
    """Thousands separators, right-aligned: the page's table formatter would switch to exponents."""
    return None if v is None else f'<span style="display:block;text-align:right">{int(round(v)):,}</span>'


def git(*args):
    return subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True).stdout.strip()


# ---------------------------------------------------------------- statistics
from_blocks = parse_examples(join(CAR, "glb_vs_cbs_from_3Examples.docx"))
to_blocks = parse_examples(join(CAR, "glb_vs_cbs_to_3Examples.docx"))
all_from = parse_all(join(CAR, "mpw_from_all_CBS_countries.docx"))
all_to = parse_all(join(CAR, "mpw_to_all_CBS_countries.docx"))

# The source document labels both Cuba blocks "Caribbean Experiment". The block whose
# totals equal the all-countries Caribbean list is the Caribbean one; the other is global.
checks = []
for blocks, allc, d in ((from_blocks, all_from, "from"), (to_blocks, all_to, "to")):
    for b in blocks:
        same = [y for y in YEARS if allc[b["iso"]]["tons"].get(y) == b["years"][y]["total"]]
        match = len(same) >= 4
        for y in YEARS:
            if match and y not in same:
                checks.append([f"Caribbean total '{d} {b['iso']}' {y}: example document against all-countries list",
                               f"{b['years'][y]['total']:,} t against {allc[b['iso']]['tons'][y]:,} t", "differs"])
        declared = "Caribbean" if b["label"].startswith("Caribbean") else "Global"
        b["exp"] = "Caribbean" if match else "Global"
        if declared != b["exp"]:
            checks.append([f"Heading of the '{d} {b['iso']}' block ({b['years'][2017]['total']:,} t in 2017)",
                           f"labelled {declared}, totals identify it as {b['exp']}", "relabelled here"])

def pair(blocks, iso):
    g = next(b for b in blocks if b["iso"] == iso and b["exp"] == "Global")
    c = next(b for b in blocks if b["iso"] == iso and b["exp"] == "Caribbean")
    return g, c

res = {"cmp": {}}
cmp_rows, fate_rows, top_rows = [], [], []
for blocks, d, isos in ((from_blocks, "from", ["VEN", "DOM", "HTI"]), (to_blocks, "to", ["VEN", "CUB", "DOM"])):
    for iso in isos:
        g, c = pair(blocks, iso)
        gt = [g["years"][y]["total"] for y in YEARS]
        ct = [c["years"][y]["total"] for y in YEARS]
        what = "MPW released from" if d == "from" else "MPW beached on"
        res["cmp"][f"{d}_{iso}"] = {
            "x": [str(y) for y in YEARS], "xlabel": "Statistics computed through December of year",
            "ylabel": f"{what} {g['name']} (tons)",
            "series": [{"name": "Caribbean experiment", "y": ct, "mode": "lines+markers"},
                       {"name": "Global experiment (reference)", "y": gt, "mode": "lines+markers", "dash": "dot"}]}
        cmp_rows.append([g["name"], "from (released)" if d == "from" else "to (beached on)",
                         tons(gt[0]), tons(ct[0]), round(ct[0] / gt[0], 2), tons(gt[-1]), tons(ct[-1]), round(ct[-1] / gt[-1], 2)])
        for exp, b in (("Global", g), ("Caribbean", c)):
            y = b["years"][2021]
            if d == "from":
                f = y["fate"]
                fate_rows.append([b["name"], exp, tons(y["total"]), f["Ocean"][1],
                                  f["Out of Domain"][1] if "Out of Domain" in f else None,
                                  f["Other countries"][1]])
            top_rows.append([b["name"], d, exp] + [f"{n} ({p:.1f}%)" for n, _, p in y["rows"][:4]])
        # consistency of the copied tables
        for exp, b in (("Global", g), ("Caribbean", c)):
            if d == "from":
                worst = max(abs(sum(v[0] for v in b["years"][y]["fate"].values()) - b["years"][y]["total"]) for y in YEARS)
                checks.append([f"{exp}, from {iso}: fate rows add up to the total, 2017-2021",
                               f"largest difference {worst} t", "pass" if worst <= 2 else "FAIL"])

res["cmp_table"] = {"columns": ["Country", "Direction", "Global 2017 (t)", "Caribbean 2017 (t)", "Ratio 2017",
                                "Global 2021 (t)", "Caribbean 2021 (t)", "Ratio 2021"], "rows": cmp_rows}
res["fate_table"] = {"columns": ["Source country", "Experiment", "Total 2021 (t)", "Still in ocean (%)",
                                 "Left the domain (%)", "Beached (%)"], "rows": fate_rows}
res["top_table"] = {"columns": ["Country", "Direction", "Experiment", "1st", "2nd", "3rd", "4th"], "rows": top_rows}

def table_all(allc, first):
    rows = sorted(allc.values(), key=lambda r: -(r["tons"].get(2021) or 0))
    return {"columns": [first] + [str(y) for y in YEARS],
            "rows": [[r["name"]] + [tons(r["tons"].get(y)) for y in YEARS] for r in rows]}

res["all_from"] = table_all(all_from, "Source country")
res["all_to"] = table_all(all_to, "Receiving country")
tot_from = [sum(r["tons"].get(y, 0) for r in all_from.values()) for y in YEARS]
tot_to = [sum(r["tons"].get(y, 0) for r in all_to.values()) for y in YEARS]
res["totals"] = {"x": [str(y) for y in YEARS], "xlabel": "Statistics computed through December of year", "ylabel": "MPW (tons)",
                 "series": [{"name": "Released from the listed countries", "y": tot_from, "mode": "lines+markers"},
                            {"name": "Beached on the listed countries", "y": tot_to, "mode": "lines+markers"}]}
n_from = [sum(1 for r in all_from.values() if y in r["tons"]) for y in YEARS]
n_to = [sum(1 for r in all_to.values() if y in r["tons"]) for y in YEARS]
top3 = sorted(all_from.values(), key=lambda r: -r["tons"].get(2021, 0))[:3]
share3 = sum(r["tons"][2021] for r in top3) / tot_from[-1]

# ------------------------------------------------- November 2021, global run
with open(join(GLB, "ReachedTablesDataCaribbean.json")) as f:
    gj = json.load(f)
rows = []
for name, c in gj.items():
    fr, to = c.get("from", {}), c.get("to", {})
    rows.append([name, fr.get("tot_tons"), fr.get("ocean_perc"), fr.get("beach_perc"),
                 fr.get("beach_tons_caribbean"), to.get("tot_tons"), to.get("beach_tons_caribbean")])
rows.sort(key=lambda r: -(r[1] or 0))
rows = [[r[0], tons(r[1]), r[2], r[3], tons(r[4]), tons(r[5]), tons(r[6])] for r in rows]
res["global_nov2021"] = {"columns": ["Country", "Exported (t)", "In ocean (%)", "Beached (%)",
                                     "Beached in the Caribbean (t)", "Received (t)", "Received from Caribbean countries (t)"],
                         "rows": rows}

# ------------------------------------------------------------------- inputs
roi = roi_vertices(join(REPO, "data", "Region", "Caribbean_ROI_90Deg.shp"))
lon0, lon1 = min(p[0] for p in roi), max(p[0] for p in roi)
lat0, lat1 = min(p[1] for p in roi), max(p[1] for p in roi)
maps, n_glob, w_sum, n_box = [], 0, 0.0, 0
import math
for prefix, title in (("COASTS", "Coastal release points"), ("RIVERS", "River release points")):
    x, y, w = read_xyw(prefix)
    n_glob += len(x)
    w_sum += sum(w)
    keep = [i for i in range(len(x)) if lon0 <= x[i] <= lon1 and lat0 <= y[i] <= lat1]
    n_box += len(keep)
    maps.append({"title": f"{title} inside the region bounding box ({len(keep):,} of {len(x):,})",
                 "lon": [round(x[i], 3) for i in keep], "lat": [round(y[i], 3) for i in keep],
                 "value": [round(math.log10(w[i]), 3) for i in keep],
                 "label": "log10 weight", "units": "log10 weight", "scale": "sequential"})
res["release_map"] = {"maps": maps}
with open(join(REPO, "data", "coasts_uniform.csv")) as f:
    uni = list(csv.reader(f))[1:]
step = 4
res["uniform_map"] = {"title": f"Uniform coastal release points (every {step}th of {len(uni):,})",
                      "lon": [round(float(r[0]), 3) for r in uni[::step]],
                      "lat": [round(float(r[1]), 3) for r in uni[::step]],
                      "value": [int(r[2]) for r in uni[::step]],
                      "label": "country id", "units": "country id", "scale": "sequential"}
res["roi_table"] = {"columns": ["Vertex", "Longitude", "Latitude"],
                    "rows": [[i, round(p[0], 4), round(p[1], 4)] for i, p in enumerate(roi)]}
res["inputs"] = {"items": [
    {"label": "Particles per monthly release", "value": f"{n_glob:,}", "note": "28,713 coastal + 3,587 river points (global)"},
    {"label": "Release points in the region box", "value": f"{n_box:,}", "note": "coasts and rivers"},
    {"label": "Uniform coastal points", "value": f"{len(uni):,}", "note": f"{len(set(r[2] for r in uni))} country ids"},
    {"label": "Region bounding box", "value": f"{lat0}–{lat1}°N", "note": f"{-lon0}–{-lon1}°W, {len(roi) - 1} vertices"},
    {"label": "Years with statistics", "value": "2017–2021", "note": "one set per year, each ending in December"},
    {"label": "Countries with statistics", "value": f"{n_from[-1]} / {n_to[-1]}", "note": "as source / as receiver, 2021"}]}

# ------------------------------------------------------------ repository
py = sorted(glob.glob(join(REPO, "*.py")) + glob.glob(join(REPO, "*", "*.py")))
py = [p for p in py if "/summary/" not in p]
bad = []
for p in py:
    try:
        ast.parse(open(p).read())
    except SyntaxError as e:
        bad.append(f"{p[len(REPO) + 1:]} line {e.lineno}")
tracked = git("ls-files").splitlines()
tests = [t for t in tracked if re.search(r"(^|/)(test_|tests?/|conftest)", t)]
status = [s for s in git("status", "--short").splitlines() if not s[3:].startswith("summary/")]
res["repo"] = {"items": [
    {"label": "Test files", "value": len(tests), "note": "no test suite, no CI configuration"},
    {"label": "Python files that parse", "value": f"{len(py) - len(bad)} / {len(py)}", "note": "; ".join(bad) or "all"},
    {"label": "Commits", "value": int(git("rev-list", "--count", "HEAD")), "note": "last " + git("log", "-1", "--format=%h %cs")},
    {"label": "Uncommitted entries", "value": len(status), "note": "git status --short, summary/ excluded"}]}
n_same = sum(allc[b["iso"]]["tons"].get(y) == b["years"][y]["total"] for blocks, allc in ((from_blocks, all_from), (to_blocks, all_to))
             for b in blocks if b["exp"] == "Caribbean" for y in YEARS)
res["checks"] = {"columns": ["Check made for this page", "Result", "Status"], "rows": checks + [
    ["Caribbean totals of the example countries equal the all-countries lists", f"{n_same} of 30 country-years", "pass" if n_same == 30 else "see rows above"],
    ["Release points: coasts + rivers equals part_per_release in proj_io/global_data_io.py", f"{n_glob:,} = 32,300", "pass" if n_glob == 32300 else "FAIL"],
    ["Sum of release weights against the 6.5e6 constant in 2_ComputeHotSpots.py", f"{w_sum:,.0f}", "within 1%" if abs(w_sum / 6.5e6 - 1) < 0.011 else "differs"]]}

with open(join(HERE, "data", "results.json"), "w") as f:
    json.dump(res, f, ensure_ascii=False, allow_nan=False)

print("years", YEARS)
print("cmp rows"); [print("  ", r) for r in cmp_rows]
print("fate rows"); [print("  ", r) for r in fate_rows]
print("top rows"); [print("  ", r) for r in top_rows]
print("total from", tot_from, "countries", n_from)
print("total to  ", tot_to, "countries", n_to)
print("top3 from 2021", [(r["name"], r["tons"][2021]) for r in top3], "share", round(share3, 3))
print("top5 to 2021", res["all_to"]["rows"][:5])
print("release points", n_glob, "in box", n_box, "weight sum", round(w_sum), "uniform", len(uni))
print("roi", lon0, lon1, lat0, lat1)
print("repo", res["repo"]["items"])
print("checks"); [print("  ", r) for r in res["checks"]["rows"]]
print("global nov 2021 top", rows[:4], len(rows))
