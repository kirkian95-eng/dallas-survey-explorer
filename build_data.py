#!/usr/bin/env python3
"""Build survey_series.json for the Dallas Community Survey Explorer.

Source: /home/ubuntu/dallas-surveys/*.json — district crosstabs extracted from the
official City of Dallas Community Survey reports (ETC Institute), 7 waves 2016-2026.

Values are NEVER altered or inferred. The only transformations are to LABELS:
  1. REPAIRS — the PDF extractor overwrote some item labels with a neighbor's label
     (runs of identical labels inside one battery). Each repair is verified
     positionally against the same battery in a clean year and logged.
     Three tables whose true label cannot be recovered are EXCLUDED (logged).
  2. Labels truncated with an ellipsis are chained to the full label (or the longest
     truncation) when the visible words match unambiguously.
  3. Wording drift the city itself treats as one trend item (e.g. "Services to
     homeless residents" -> "Services to unhoused residents") is linked via
     aliases and flagged with a wording note on the series.
"""
import json, re, sys, unicodedata
from collections import defaultdict
from pathlib import Path

SRC = Path("/home/ubuntu/dallas-surveys")
OUT = Path(__file__).parent / "survey_series.json"

FILES = {
    2016: "dallas_2016_community_survey_crosstabs.json",
    2018: "dallas_2018_community_survey_crosstabs.json",
    2020: "dallas_2020_community_survey_crosstabs.json",
    2023: "dallas_2023_community_survey_crosstabs.json",
    2024: "dallas_2024_community_survey_crosstabs.json",
    2025: "dallas_2025_community_survey_crosstabs (1).json",
    2026: "dallas_2026_community_survey_crosstabs (1).json",
}
DISTRICTS = [str(i) for i in range(1, 15)]

SCALES = {
    ("Excellent", "Good", "Fair", "Poor"):
        ("rating", ["Excellent", "Good"], "% rating Excellent or Good", True),
    ("Yes", "No"):
        ("yesno", ["Yes"], "% answering Yes", None),
    ("Not a problem", "Minor problem", "Moderate problem", "Major problem"):
        ("problem", ["Moderate problem", "Major problem"], "% calling it a moderate or major problem", False),
    ("Very safe", "Safe", "Neutral", "Unsafe", "Very unsafe"):
        ("safety", ["Very safe", "Safe"], "% feeling safe or very safe", True),
    ("Strongly agree", "Agree", "Neutral", "Disagree", "Strongly disagree"):
        ("agree", ["Strongly agree", "Agree"], "% who agree or strongly agree", True),
    ("Much too slow", "Too slow", "About right", "Too fast", "Much too fast"):
        ("pace", ["About right"], "% saying the pace is about right", None),
}

# (year, table_id) -> corrected item label; verified positionally against a clean year.
REPAIRS = {
    (2020, "Q2-5"): "Access to affordable, quality housing",
    (2020, "Q2-6"): "Access to affordable, quality child care",
    (2020, "Q2-7"): "Access to affordable, quality health care",
    (2023, "Q2-5"): "Access to affordable, quality housing",
    (2023, "Q2-6"): "Access to affordable, quality child care",
    (2023, "Q2-7"): "Access to affordable, quality health care",
    (2024, "Q2-5"): "Access to affordable, quality housing",
    (2024, "Q2-6"): "Access to affordable, quality child care",
    (2024, "Q2-7"): "Access to affordable, quality health care",
    (2020, "Q6-5"): "In Dallas restaurant/retail areas during the day",
    (2023, "Q6-5"): "In Dallas restaurant/retail areas during the day",
    (2024, "Q6-5"): "In Dallas restaurant/retail areas during the day",
    (2018, "Q12-rate-8"): "Appearance/maintenance of recreation centers/facilities",
    (2018, "Q12-used-8"): "Service used: Appearance/maintenance of recreation centers/facilities",
    (2023, "Q11-8"): "Appearance/maintenance of recreation centers/facilities",
    (2024, "Q11-8"): "Appearance/maintenance of recreation centers/facilities",
    (2023, "Q17-1"): "Maintenance & repair of thoroughfares & major streets",
    (2024, "Q17-1"): "Maintenance & repair of thoroughfares & major streets",
    (2018, "Q22-rate-5"): "Appearance/maintenance of arts & cultural centers/facilities",
    (2018, "Q22-used-5"): "Service used: Appearance/maintenance of arts & cultural centers/facilities",
    (2018, "Q22-rate-8"): "Appearance/maintenance of libraries/facilities",
    (2018, "Q22-used-8"): "Service used: Appearance/maintenance of libraries/facilities",
    (2023, "Q19-7"): "Appearance/maintenance of arts & cultural centers/facilities",
    (2023, "Q19-10"): "Appearance/maintenance of libraries/facilities",
    (2024, "Q19-7"): "Appearance/maintenance of arts & cultural centers/facilities",
    (2024, "Q19-10"): "Appearance/maintenance of libraries/facilities",
    (2020, "Q24-3"): "The City of Dallas government welcomes resident involvement",
    (2020, "Q24-4"): "The City of Dallas government listens to a diverse range of people",
    (2023, "Q21-3"): "The City of Dallas government welcomes resident involvement",
    (2023, "Q21-4"): "The City of Dallas government listens to a diverse range of people",
    (2024, "Q21-2"): "The City of Dallas government welcomes resident involvement",
    (2024, "Q21-3"): "The City of Dallas government listens to a diverse range of people",
    # 2016 has two batteries whose printed item is just "Overall"; the customer-contact
    # one matches the later years' "Overall" (same battery); the city-services one is
    # scoped so it cannot collide with it.
    (2016, "Q8-rate-17"): "Overall — City services",
    (2016, "Q8-used-17"): "Service used: Overall — City services",
}

# (year, table_id) linked to another table's series when the printed label is prompt
# bleed but the question is the same battery in adjacent years.
TID_LINKS = {
    (2024, "Q20"): (2025, "Q21"),   # "Customer Service Have you had any…" = contact question
    # "The City's parks…" in the 2016 services battery = the parks & recreation SYSTEM
    # item (2020+ "Park & recreation system"), not the Q12 "City parks" battery item
    (2016, "Q8-rate-10"): (2020, "Q8a-10"),
    (2016, "Q8-used-10"): (2020, "Q8-10"),
}

# Label overwritten in source and no clean year still carries the item.
EXCLUDED = {(2020, "Q22-12"), (2023, "Q19-12"), (2024, "Q19-12")}

# (year, scale) whose response labels are reversed in the source extraction.
# Evidence: as printed, 2016 shows 0.5% calling crime a major problem and 52% "not a
# problem" (2018: 48.4% major, 1.1% not) — impossible; with labels reversed, every
# item in both batteries aligns closely with 2018 (e.g. High weeds reversed
# [12.3,37.8,31.8,18.1] vs 2018 [13.5,37.8,30.9,17.8]). Values are untouched; only
# the label-to-row assignment is flipped.
SCALE_REVERSALS = {(2016, "problem"), (2016, "pace")}

STOPWORDS = {"the", "and", "a", "an", "of", "at", "in", "for", "to", "by", "with", "on"}

def norm_words(label: str):
    s = unicodedata.normalize("NFKD", label or "").lower()
    s = re.sub(r"['’ʼ]s\b", "", s)   # possessives: "City's" -> "city"
    s = s.replace("…", " ").replace("...", " ")
    s = re.sub(r"\([^)]*\)", " ", s)      # closed parentheticals
    s = re.sub(r"\([^)]*$", " ", s)       # unclosed (truncated) parenthetical
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return [w for w in s.split() if w not in STOPWORDS]

def norm(label: str) -> str:
    return " ".join(norm_words(label))

# resolved norm key -> (canonical norm key, wording note for the series)
ALIASES = {
    "outdoor swimming facilities": ("swimming facilities", None),
    "outdoor swimming facilitie": ("swimming facilities", None),
    "walking trails dallas": ("walking trails city", None),
    "services low income people": ("services underserved communities including populations who face barriers such as language culture or disability",
                                   "Worded “Services to low-income people” through 2023"),
    "services homeless residents": ("services unhoused residents",
                                    "Worded “Services to homeless residents” through 2023"),
    "parks recreation system": ("park recreation system", None),
    "parks recreation syste": ("park recreation system", None),
    "service request process": ("311 service request process",
                                "Printed as “/Service request process…” 2020-2024"),
    "maintenance streets your": ("maintenance repair streets your neighborhood",
                                 "2016 wording (truncated in source): “Maintenance of streets in your…”"),
    "i receive good value ci": ("i receive good value property taxes fees i pay city government services",
                                "2016/2018 wording truncated in source: “I receive good value for the Ci…”"),
    "townhall meetings": ("town hall meetings", None),
    "services that seek red": ("services that seek address racial ethnic disparities",
                               "Worded “…seek to reduce racial & ethnic disparities” in 2023"),
    "response time fire": ("response time fire emerg",
                           "2018 label truncated in source; 2016/2018 asked a single fire response-time item, split into structure/medical from 2020"),
    "appearance arts cultura": ("appearance maintenance arts cultural centers facilities",
                                "2016 wording (truncated in source): “Appearance of arts and cultura…”"),
    "appearance recreation cente": ("appearance maintenance recreation centers facilities",
                                    "2016 wording (truncated in source): “Appearance of recreation cente…”"),
    "was this crime reported po": ("were these crimes reported po",
                                   "Wording varies slightly by year; see each year's printed item"),
    "was this crime these crimes reporte": ("were these crimes reported po", None),
    "city 3 1 1 customer": ("311 service request process",
                            "2016 asked as “Use of the City's 3-1-1 Customer Service Center”"),
    "response time fire me": ("response time fire department medical emergencies",
                              "Worded “Response time of fire to medical emergencies” 2020-2024"),
    "response time fire st": ("response time fire department structure fires",
                              "Worded “Response time of fire to structure fires” 2020-2024"),
}

# display-only labels for series whose source labels are all truncated or ambiguous;
# the per-year printed item is preserved in item_as_printed
DISPLAY_OVERRIDES = {
    "overall": "Overall — customer service contact",
    "were these crimes reported po": "Was this crime reported to the police?",
}

CATEGORY_NAMES = {
    "perceptions": "Perceptions of the City", "community": "Community Characteristics",
    "problems": "Problems in Dallas", "safety": "Perceptions of Safety",
    "victimization": "Crime Victimization", "police": "Police, Fire & Enforcement",
    "code": "Code Enforcement", "streets": "Streets & Infrastructure",
    "parks": "Parks & Recreation", "housing": "Housing & Land Use", "services": "City Services",
    "usage": "Service Usage", "solidwaste": "Solid Waste", "water": "Water & Wastewater",
    "customer": "Customer Service & 311", "communication": "City Communication",
    "governance": "Trust in City Government", "growth": "Pace of Growth", "other": "Other",
}
CATEGORY_ORDER = list(CATEGORY_NAMES)

PROMPT_RULES = [
    (r"victim", "victimization"),
    (r"perceptions of the city|q1\.", "perceptions"),
    (r"community characteristic|following characteristics", "community"),
    (r"housing and community empowerment|land use, plan", "housing"),
    (r"public safety|police", "police"),
    (r"code enforcement|code\.", "code"),
    (r"street|infrastructure|mobility", "streets"),
    (r"parks", "parks"),
    (r"solid waste", "solidwaste"),
    (r"water", "water"),
    (r"communication|media content", "communication"),
    (r"customer|3-1-1|311|employee|contact", "customer"),
    (r"performance rating|rating among", "services"),
    (r"government ratings|agreement", "governance"),
    (r"growth", "growth"),
    (r"service", "services"),
]

def categorize(prompt, scale, usage):
    if usage: return "usage"
    fixed = {"agree": "governance", "problem": "problems", "safety": "safety", "pace": "growth"}
    if scale in fixed: return fixed[scale]
    p = (prompt or "").lower()
    for rx, cid in PROMPT_RULES:
        if re.search(rx, p): return cid
    return "other"

def words_chain(short, long):
    """True if `short` (a truncated label's words) is consistent with `long`:
    all words equal except at the boundary, where either side may be a cut of the
    other (the pool entry can itself be a truncated stem, e.g. "yo" vs "you")."""
    if len(short) > len(long) or not short: return False
    if short[:-1] != long[:len(short) - 1]: return False
    a, b = short[-1], long[len(short) - 1]
    return b.startswith(a) or a.startswith(b)

def main():
    raw = {y: json.loads((SRC / f).read_text()) for y, f in FILES.items()}

    tables, repairs_applied, excluded_log, reversal_log = [], [], [], []
    for year, doc in raw.items():
        for t in doc["tables"]:
            info = SCALES.get(tuple(r["response"] for r in t["responses"]))
            if not info: continue
            scale, pos, mlabel, hib = info
            tid = t["table_id"]
            if (year, scale) in SCALE_REVERSALS:
                names = [r["response"] for r in t["responses"]]
                t = dict(t, responses=[dict(r, response=names[len(names) - 1 - i])
                                       for i, r in enumerate(t["responses"])])
                reversal_log.append({"year": year, "table_id": tid, "scale": scale})
            if (year, tid) in EXCLUDED:
                excluded_log.append({"year": year, "table_id": tid, "printed_item": t.get("item"),
                                     "reason": "label overwritten in source; true item not recoverable"})
                continue
            item = t.get("item") or t.get("prompt") or ""
            if (year, tid) in REPAIRS:
                repairs_applied.append({"year": year, "table_id": tid,
                                        "printed_item": item, "repaired_item": REPAIRS[(year, tid)]})
                item = REPAIRS[(year, tid)]
            usage = False
            if item.startswith("Service used:"):
                usage, item = True, item[len("Service used:"):].strip()
            prompt_l = (t.get("prompt") or "").lower()
            if tid.endswith("__usage") or (scale == "yesno" and
                    re.search(r"service was used|whether each listed|use of the", prompt_l)):
                usage = True
            tables.append({"year": year, "tid": tid, "item": item, "usage": usage,
                           "scale": scale, "pos": pos, "mlabel": mlabel, "hib": hib,
                           "prompt": t.get("prompt") or "", "n": t.get("n"),
                           "responses": t["responses"],
                           "truncated": "…" in item,
                           "among_users": bool(tid.endswith("__performance_among_users")
                                               or re.match(r"Q\d+a-", tid)
                                               or (year == 2016 and tid.startswith("Q8-rate"))
                                               or (year == 2018 and "-rate-" in tid))})

    # ---- resolve truncated labels by word-chaining within (scale, usage) ----
    # canonical pool starts with full labels; truncations attach longest-first
    pools = defaultdict(dict)   # (scale, usage) -> {norm_key: display_label}
    for t in tables:
        if not t["truncated"]:
            k = norm(t["item"])
            cur = pools[(t["scale"], t["usage"])].get(k)
            if cur is None or len(t["item"]) > len(cur):
                pools[(t["scale"], t["usage"])][k] = t["item"]
    chain_log, ambiguous_log = [], []
    resolved = {}               # (scale, usage, norm_key_of_truncation) -> canonical norm key
    trunc_tables = sorted([t for t in tables if t["truncated"]],
                          key=lambda t: -len(norm_words(t["item"])))
    for t in trunc_tables:
        pool = pools[(t["scale"], t["usage"])]
        w = norm_words(t["item"])
        key = " ".join(w)
        prior = resolved.get((t["scale"], t["usage"], key))
        if prior:
            t["nkey"] = prior
            continue
        cands = sorted({ck for ck in pool if words_chain(w, ck.split())})
        if not cands and len(w) >= 3 and any(sw.startswith(w[-1]) for sw in STOPWORDS):
            # the cut fragment is the start of a stopword ("the mowing o[f]…"), which
            # full labels drop in normalization; retry without it, unique match only
            retry = sorted({ck for ck in pool if ck != key and words_chain(w[:-1], ck.split())})
            if len(retry) == 1:
                cands = retry
        if len(cands) == 1:
            resolved[(t["scale"], t["usage"], key)] = cands[0]
            t["nkey"] = cands[0]
            chain_log.append({"year": t["year"], "table_id": t["tid"],
                              "printed_item": t["item"], "linked_to": pool[cands[0]]})
        elif len(cands) == 0:
            pool[key] = t["item"]           # becomes its own canonical (keeps ellipsis)
            resolved[(t["scale"], t["usage"], key)] = key
            t["nkey"] = key
        else:
            ambiguous_log.append({"year": t["year"], "table_id": t["tid"], "item": t["item"],
                                  "candidates": [pool[c] for c in cands]})
            pool[key] = t["item"]
            resolved[(t["scale"], t["usage"], key)] = key
            t["nkey"] = key
    for t in tables:
        if not t["truncated"]:
            t["nkey"] = norm(t["item"])

    # ---- aliases (wording drift) -------------------------------------------
    notes_by_series = {}
    for t in tables:
        if t["nkey"] in ALIASES:
            target, note = ALIASES[t["nkey"]]
            t["nkey"] = target
            if note:
                notes_by_series[(t["scale"], t["usage"], target)] = note

    # ---- tid-level links (prompt-bleed labels) ------------------------------
    by_yt = {(t["year"], t["tid"]): t for t in tables}
    for src, dst in TID_LINKS.items():
        if src in by_yt and dst in by_yt:
            by_yt[src]["nkey"] = by_yt[dst]["nkey"]
            by_yt[src]["usage"] = by_yt[dst]["usage"]
            chain_log.append({"year": src[0], "table_id": src[1],
                              "printed_item": by_yt[src]["item"],
                              "linked_to": by_yt[dst]["item"],
                              "reason": "prompt-bleed label; same battery as linked year"})
        else:
            print(f"WARNING: TID_LINK {src}->{dst} not found", file=sys.stderr)

    # ---- series assembly; disambiguate within-year collisions by category ---
    base_key = lambda t: (t["scale"], t["usage"], t["nkey"])
    per_year = defaultdict(lambda: defaultdict(list))
    for t in tables:
        per_year[t["year"]][base_key(t)].append(t)
    colliding = {k for d in per_year.values() for k, ts in d.items() if len(ts) > 1}
    if colliding:
        print("colliding keys (disambiguated by category):")
        for k in sorted(colliding):
            yrs = {y: [(x["tid"], categorize(x["prompt"], x["scale"], x["usage"]))
                       for x in d[k]] for y, d in per_year.items() if k in d}
            print("  ", k, yrs)

    series_map = defaultdict(dict)
    hard_dups = []
    for t in tables:
        k = base_key(t)
        if k in colliding:
            k = k + (categorize(t["prompt"], t["scale"], t["usage"]),)
        if t["year"] in series_map[k]:
            hard_dups.append((k, t["year"], t["tid"], series_map[k][t["year"]]["tid"]))
        series_map[k][t["year"]] = t
    if hard_dups:
        print("FATAL: unresolved within-year duplicates:", file=sys.stderr)
        for h in hard_dups: print("  ", h, file=sys.stderr)
        sys.exit(1)

    # ---- emit ---------------------------------------------------------------
    def metric(tbl, resp_rows):
        vals_t, vals_d = [], [[] for _ in DISTRICTS]
        for want in tbl["pos"]:
            row = next((r for r in resp_rows if r["response"] == want), None)
            if row is None:
                return None, [None] * 14
            vals_t.append(row.get("total"))
            for i, d in enumerate(DISTRICTS):
                vals_d[i].append(row["districts"].get(d))
        tot = round(sum(vals_t), 1) if all(v is not None for v in vals_t) else None
        dist = [round(sum(v), 1) if all(x is not None for x in v) else None for v in vals_d]
        return tot, dist

    out_series = []
    for k, years in sorted(series_map.items(), key=lambda kv: str(kv[0])):
        latest = years[max(years)]
        scale, usage = latest["scale"], latest["usage"]
        cat = categorize(latest["prompt"], scale, usage)
        display = DISPLAY_OVERRIDES.get(latest["nkey"]) \
            or pools[(scale, usage)].get(latest["nkey"], latest["item"])
        if usage:
            display = f"Used: {display}"
        sid = re.sub(r"[^a-z0-9]+", "-", latest["nkey"])[:60].strip("-")
        sid = f"{scale}{'-used' if usage else ''}-{sid}"
        yr_data = {}
        for y, t in sorted(years.items()):
            m_tot, m_dist = metric(t, t["responses"])
            yr_data[str(y)] = {
                "n": t["n"], "tid": t["tid"], "prompt": t["prompt"],
                "item_as_printed": t["item"], "among_users": t["among_users"],
                "m": m_tot, "d": m_dist,
                "resp": [r["response"] for r in t["responses"]],
                "totals": [r.get("total") for r in t["responses"]],
                "dists": [[r["districts"].get(dd) for dd in DISTRICTS] for r in t["responses"]],
            }
        out_series.append({
            "id": sid, "item": display, "category": cat, "scale": scale,
            "metric_label": latest["mlabel"], "higher_better": latest["hib"],
            "wording_note": notes_by_series.get((scale, usage, latest["nkey"])),
            "years": yr_data, "n_years": len(yr_data),
        })

    seen_ids = defaultdict(int)
    for s in out_series:
        seen_ids[s["id"]] += 1
        if seen_ids[s["id"]] > 1:
            s["id"] = f"{s['id']}-{seen_ids[s['id']]}"

    cats = [{"id": c, "name": CATEGORY_NAMES[c],
             "count": sum(1 for s in out_series if s["category"] == c)}
            for c in CATEGORY_ORDER if any(s["category"] == c for s in out_series)]

    meta = {
        "source": "City of Dallas Community Survey (ETC Institute), council-district crosstabs",
        "years": sorted(FILES),
        "n_by_year": {str(y): raw[y]["metadata"].get("completed_households") for y in FILES},
        "districts": DISTRICTS,
        "value_unit": "percent",
        "notes": [
            "Values are exactly as published; percentages exclude “don't know” responses where the source does.",
            "A small number of item labels were overwritten by a neighboring label in the source extraction; they were repaired positionally against years with clean labels. Values were never altered. See provenance.repairs.",
            "Three tables whose true label could not be recovered are excluded. See provenance.excluded.",
            "North/South group values are unweighted means of member-district percentages (districts are near-equal population by design).",
            "Choice-ranking questions (“which TWO/THREE are most important”) are not included in this explorer.",
        ],
        "provenance": {
            "repairs": repairs_applied,
            "truncations_linked": chain_log,
            "ambiguous_truncations": ambiguous_log,
            "excluded": excluded_log,
            "label_reversals": reversal_log,
        },
    }
    OUT.write_text(json.dumps({"meta": meta, "categories": cats, "series": out_series},
                              separators=(",", ":")))

    print(f"series: {len(out_series)}  (>=5yr: {sum(1 for s in out_series if s['n_years']>=5)},"
          f" >=3yr: {sum(1 for s in out_series if s['n_years']>=3)},"
          f" 1yr: {sum(1 for s in out_series if s['n_years']==1)})")
    print(f"repairs: {len(repairs_applied)}  truncations linked: {len(chain_log)}"
          f"  ambiguous: {len(ambiguous_log)}  excluded: {len(excluded_log)}")
    print("categories:", {c['id']: c['count'] for c in cats})
    print(f"wrote {OUT} ({OUT.stat().st_size/1e6:.2f} MB)")
    print("\n-- 1-year series (check for missed links):")
    for s in out_series:
        if s["n_years"] == 1:
            print("  ", list(s["years"])[0], s["scale"], "|", s["item"][:70])

if __name__ == "__main__":
    main()
