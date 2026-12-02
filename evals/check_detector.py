"""Score detect.py against the answer key, for the /evals page. Code only: no model calls.

Jan 2020 has the 20 planted changes (evals/planted.json): how many detect() flags, and how many
of its flags are planted (precision) and of the planted it flags (recall). The 11 months before
it (Feb to Dec 2019) have nothing planted, so every flag there is a false alarm: count them, and
the ones past |z| > 3, which the page calls "Very unusual".

    uv run python -m evals.check_detector      # writes evals/results/detector.json
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from detect import RED_Z, THRESHOLD, detect, month_name, review_months
from tools.db import db

HERE = Path(__file__).parent


def score(db) -> dict:
    """The detector's scores: the planted month against the key, and the false alarms in the others."""
    key = json.loads((HERE / "planted.json").read_text())
    month = key["month"]  # '2020-01'
    planted = {(c["dimension"], c["group"]) for c in key["changes"]}
    rows = detect(db, month)
    flagged = {(r["dimension"], r["group"]) for r in rows if r["flagged"]}
    found = planted & flagged

    other_months = []
    for other in review_months(db):
        if other == month:
            continue
        other_rows = detect(db, other)
        other_months.append({
            "month": other, "name": month_name(other), "groups": len(other_rows),
            "flags": sum(r["flagged"] for r in other_rows),
            "very_unusual": sum(abs(r["z"]) > RED_Z for r in other_rows),
        })

    return {
        "threshold": THRESHOLD, "very_unusual_z": RED_Z, "groups": len(rows),
        "planted_month": {
            "month": month, "name": month_name(month),
            "planted": len(planted), "flagged": len(flagged),
            "true_positives": len(found), "false_positives": len(flagged - planted), "missed": len(planted - found),
            "precision": round(len(found) / len(flagged), 3) if flagged else 0.0,
            "recall": round(len(found) / len(planted), 3),
            # Which groups, so a miss or a false alarm can be looked up
            "false_positive_groups": sorted(f"{d} / {g}" for d, g in flagged - planted),
            "missed_groups": sorted(f"{d} / {g}" for d, g in planted - found),
        },
        "other_months": other_months,
    }


if __name__ == "__main__":
    report = {"ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **score(db)}
    jan = report["planted_month"]
    print(f"{jan['name']}: {jan['true_positives']}/{jan['planted']} planted flagged, {jan['false_positives']} extra, "
          f"precision {jan['precision']:.0%}, recall {jan['recall']:.0%}")
    for m in report["other_months"]:
        print(f"  {m['name']}: {m['flags']} flags, {m['very_unusual']} past |z| > {RED_Z:g}")
    flags = sum(m["flags"] for m in report["other_months"])
    print(f"  {flags} flags in {len(report['other_months'])} months with nothing planted")
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "detector.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Wrote evals/results/detector.json")
