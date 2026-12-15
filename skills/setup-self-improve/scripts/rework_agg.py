#!/usr/bin/env python3
"""Aggregate reader TSV lines (batch-*.out.md) with metrics.tsv. Prints a short table."""
import csv, glob, os, re, sys, collections, statistics as st

P = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "~/work/.plans/2026-11-30-session-reanalysis")  # the week's rework folder
met = {r["sid"]: r for r in csv.DictReader(open(f"{P}/metrics.tsv"), delimiter="\t")}
rows = {}
for f in sorted(glob.glob(f"{P}/batch-*.out.md")):
    for line in open(f, errors="ignore"):
        if line.startswith("## Summary"):
            break
        # readers write TSV or pipe-separated lines, with or without spaces around "|" (2026-12-14: 5 of 8 used bare "|")
        parts = [x.strip() for x in re.split(r"\t" if "\t" in line else r"\s*\|\s*", line.strip())]
        if len(parts) < 9 or not re.fullmatch(r"[0-9a-f]{8}", parts[0][:8]):
            continue
        rows[parts[0][:8]] = parts
print("classified", len(rows), "of", len(met))
real = {k: v for k, v in rows.items() if v[1] != "NOISE"}
print("real (not NOISE)", len(real))
C = collections.Counter
print("type", C(v[1] for v in real.values()).most_common())
print("outcome", C(v[3] for v in real.values()).most_common())
rw = C(v[4][:1] for v in real.values())
n = len(real)
print("rework", sorted(rw.items()), "share>0 = %.0f%%" % (100 * (n - rw.get("0", 0)) / n))
print("proof yes = %.0f%%" % (100 * sum(1 for v in real.values() if v[7].lower().startswith("y")) / n))
fit = C(v[6].split()[0].strip(":;,(") if v[6] else "?" for v in real.values())
print("shape_fit", fit.most_common(5))
causes = C()
for v in real.values():
    for m in re.findall(r"(wrong_approach|stopped_early|report_unclear|asked_needlessly|unproven_claim|unasked_change|slow_or_no_eta|harness_or_limit|language|forgot_context|refused_then_did|other)", v[8]):
        causes[m] += 1
print("causes (moments)", causes.most_common())
sess_c = C()
for v in real.values():
    for m in set(re.findall(r"(wrong_approach|stopped_early|report_unclear|asked_needlessly|unproven_claim|unasked_change|slow_or_no_eta|harness_or_limit|language|forgot_context|refused_then_did|other)", v[8])):
        sess_c[m] += 1
print("causes (sessions)", sess_c.most_common())
eff = C(v[9].split(":")[0].strip() for v in real.values())
print("setup_effect", eff.most_common())
for label, cond in [("before 10-31", lambda s: met.get(s, {}).get("start", "") < "2026-10-31"),
                    ("after 10-31", lambda s: met.get(s, {}).get("start", "") >= "2026-10-31")]:
    ks = [k for k in real if k in met and cond(k)]
    if not ks:
        continue
    r = sum(1 for k in ks if real[k][4][:1] != "0")
    print(f"{label}: n={len(ks)} rework={100*r/len(ks):.0f}% median_tok_k={st.median(float(met[k]['total_in_eq_k']) for k in ks):.0f}")
by_type = collections.defaultdict(list)
for k, v in real.items():
    by_type[v[1]].append(v[4][:1] != "0")
print("rework by type", {t: f"{sum(x)}/{len(x)}" for t, x in sorted(by_type.items(), key=lambda kv: -len(kv[1]))})
agents = [k for k in real if k in met and int(met[k]["agents"]) > 0]
solo = [k for k in real if k in met and int(met[k]["agents"]) == 0]
for name, ks in [("with agents", agents), ("solo", solo)]:
    print(name, len(ks), "rework %.0f%%" % (100 * sum(real[k][4][:1] != "0" for k in ks) / max(1, len(ks))),
          "median tok_k", st.median(float(met[k]["total_in_eq_k"]) for k in ks) if ks else 0)
