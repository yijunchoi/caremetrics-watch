"""Find which groups of visits changed in a month (the latest, unless you pick one). Plain SQL, no AI.

For every group (each visit type, insurer, diagnosis and age band), count its visits per month.
Then compare the month under review with the 12 months before it:

    z = (that month's count - mean of the 12 months) / standard deviation of the 12 months

z says how many "normal wobbles" away from usual the month is. We flag |z| > 2,
so drops count as well as rises. Months after the one under review are never used.

A month is written '2020-01' everywhere. month=None means the latest month in the data.
"""

import re
from datetime import date

import duckdb

# Each dimension is one SQL expression over the encounters table.
DIMENSIONS = {
    "visit_type": "ENCOUNTERCLASS",
    "insurer": "(SELECT NAME FROM payers WHERE payers.Id = encounters.PAYER)",
    "diagnosis": "REASONDESCRIPTION",  # the reason for the visit; NULL for most check-ups
    "age_band": "AGE_BAND",  # made in build_data.py from AGE_AT_VISIT
}

THRESHOLD = 2.0  # flag when |z| is above this
# How unusual a flagged change is, for the page's colours: amber above THRESHOLD, red above this.
# By size, not direction: a rise isn't always good in a hospital, and a drop isn't always bad.
RED_Z = 3.0
# Skip groups that average fewer visits a month. With ~30 visits a month, 15 extra visits
# already give z = 3, and 12 months are too few to know the normal wobble of a group that small.
MIN_MONTHLY = 50
BASELINE_MONTHS = 12
SMALLEST_GROUP = 11  # the same as guardrails.SMALLEST_GROUP: never show fewer patients than this


def review_months(db) -> list[str]:
    """The months that can be reviewed, oldest first, e.g. ['2019-02', ..., '2020-01'].
    Each needs the 12 months before it in the data, for its usual range."""
    rows = db.execute(f"""
        SELECT DISTINCT strftime(START, '%Y-%m') FROM encounters
        WHERE START >= (SELECT date_trunc('month', min(START)) FROM encounters) + INTERVAL {BASELINE_MONTHS} MONTH
        ORDER BY 1
    """).fetchall()
    return [month for (month,) in rows]


def latest_month(db) -> str:
    """The latest month in the data, e.g. '2020-01': the month reviewed unless the user picks another."""
    return review_months(db)[-1]


def first_day(month: str) -> date:
    """'2020-01' -> date(2020, 1, 1), the date the queries use."""
    # Checked, because z_score_sql puts it in the SQL text: only a real year and month gets through
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(f"not a month like '2020-01': {month!r}")
    return date.fromisoformat(f"{month}-01")


def month_name(month: str) -> str:
    """'2020-01' -> 'Jan 2020', for people."""
    return first_day(month).strftime("%b %Y")


def month_words(month: str) -> dict[str, str]:
    """What the agents' instructions say about the month under review, e.g. for '2020-01':
    month 'Jan 2020', previous 'Dec 2019', start '2020-01-01', next_start '2020-02-01',
    year_before '2019-01-01' (the first of the 12 months before)."""
    year, number = int(month[:4]), int(month[5:7])

    def shift(months: int) -> date:  # the first day of the month that many months away
        index = year * 12 + number - 1 + months
        return date(index // 12, index % 12 + 1, 1)

    return {"month": month_name(month), "previous": shift(-1).strftime("%b %Y"), "start": f"{month}-01",
            "next_start": shift(1).isoformat(), "year_before": shift(-BASELINE_MONTHS).isoformat()}


def z_score_sql(dimension: str, month: str) -> str:
    """The query behind monthly_z_scores: each group's visits in month ('2020-01'), and the mean
    and SD of the 12 months before."""
    start = first_day(month)
    return f"""
        WITH visits AS (
            SELECT date_trunc('month', START) AS month, {DIMENSIONS[dimension]} AS grp
            FROM encounters
        ),
        -- Every (group, month) pair, so a month with no visits counts as 0, not as missing.
        grid AS (
            SELECT g.grp, m.month
            FROM (SELECT DISTINCT grp FROM visits WHERE grp IS NOT NULL) g
            CROSS JOIN (SELECT DISTINCT month FROM visits) m
        ),
        counts AS (
            SELECT grid.grp, grid.month, count(visits.month) AS n
            FROM grid LEFT JOIN visits USING (grp, month)
            GROUP BY ALL
        )
        SELECT grp,
               max(n) FILTER (WHERE month = DATE '{start}') AS latest,
               avg(n) FILTER (WHERE month < DATE '{start}') AS mean,
               stddev_samp(n) FILTER (WHERE month < DATE '{start}') AS sd
        FROM counts
        -- The month, and the 12 before it. Later months are left out.
        WHERE month >= DATE '{start}' - INTERVAL {BASELINE_MONTHS} MONTH AND month <= DATE '{start}'
        GROUP BY grp
    """


def monthly_z_scores(db, dimension: str, month: str | None = None) -> list[dict]:
    """One row per group in this dimension: the month vs the 12 months before it.
    latest is the group's visits in the month under review."""
    rows = db.execute(z_score_sql(dimension, month or latest_month(db))).fetchall()

    results = []
    for group, latest, mean, sd in rows:
        if mean < MIN_MONTHLY or not sd:
            continue
        z = (latest - mean) / sd
        results.append({
            "dimension": dimension,
            "group": group,
            "latest": latest,
            "mean": round(mean, 1),
            "sd": round(sd, 1),
            "z": round(z, 2),
            "change_pct": round((latest - mean) / mean * 100, 1),
            "flagged": abs(z) > THRESHOLD,
        })
    return results


def detect(db, month: str | None = None) -> list[dict]:
    """All groups in all dimensions, biggest |z| first."""
    rows = [row for dimension in DIMENSIONS for row in monthly_z_scores(db, dimension, month)]
    return sorted(rows, key=lambda row: -abs(row["z"]))


def monthly_visits(db, dimension: str, group: str, month: str | None = None) -> list[tuple[str, int]]:
    """One group's visits per month, oldest first, as ('2019-01-01', 312), up to the month under
    review: it is the last. For the trend chart and the sparklines.

    A month with fewer than 11 patients is left out, as everywhere else.
    """
    return db.execute(f"""
        SELECT strftime(date_trunc('month', START), '%Y-%m-01') AS month, count(*) AS visits
        FROM encounters WHERE {DIMENSIONS[dimension]} = $group AND START < $start + INTERVAL 1 MONTH
        GROUP BY 1 HAVING count(DISTINCT PATIENT) >= {SMALLEST_GROUP} ORDER BY 1
    """, {"group": group, "start": first_day(month or latest_month(db))}).fetchall()


def break_down(db, dimension: str, group: str, month: str | None = None, top: int = 5) -> dict:
    """Split one group's change by each other dimension: which segments the change came from.

    For each segment: its usual monthly visits (mean of the 12 months before the month), its
    count in the month, its change, its share of the group's change, and its usual share of the group's
    visits. A segment whose share of the change is far above its usual share is where it happened.
    """
    params = {"group": group, "latest": first_day(month or latest_month(db))}
    # The month, and the 12 before it. Later months are left out.
    in_window = f"START >= $latest - INTERVAL {BASELINE_MONTHS} MONTH AND START < $latest + INTERVAL 1 MONTH"

    latest, usual = db.execute(f"""
        SELECT count(*) FILTER (WHERE START >= $latest),
               count(*) FILTER (WHERE START < $latest) / {BASELINE_MONTHS}
        FROM encounters WHERE {DIMENSIONS[dimension]} = $group AND {in_window}
    """, params).fetchone()
    change = latest - usual

    breakdowns = {}
    for other in DIMENSIONS:
        if other == dimension:
            continue
        rows = db.execute(f"""
            SELECT coalesce({DIMENSIONS[other]}, '(none recorded)') AS segment,
                   count(*) FILTER (WHERE START >= $latest) AS latest,
                   count(*) FILTER (WHERE START < $latest) / {BASELINE_MONTHS} AS usual,
                   count(DISTINCT PATIENT) FILTER (WHERE START >= $latest) AS patients_latest,
                   count(DISTINCT PATIENT) FILTER (WHERE START < $latest) AS patients_before
            FROM encounters WHERE {DIMENSIONS[dimension]} = $group AND {in_window}
            GROUP BY 1
        """, params).fetchall()
        segments = []
        for segment, seg_latest, seg_usual, patients_latest, patients_before in rows:
            # Leave out segments of 1 to 10 patients, in either period: they could single someone
            # out (guardrails.no_small_groups checks the tool's result for the same thing).
            if 0 < patients_latest < SMALLEST_GROUP or 0 < patients_before < SMALLEST_GROUP:
                continue
            share_of_change = (seg_latest - seg_usual) / change * 100
            usual_share = seg_usual / usual * 100
            segments.append({
                "segment": segment,
                "usual_visits": round(seg_usual, 1),
                "visits_latest": seg_latest,
                "change": round(seg_latest - seg_usual),  # whole visits, as the summaries give them
                "share_of_change_pct": round(share_of_change),
                "usual_share_pct": round(usual_share),
                # If the change were spread evenly, share_of_change would equal usual_share.
                "points_above_usual": round(share_of_change - usual_share),
                "patients_latest": patients_latest,
                "patients_before": patients_before,  # in the 12 months before
            })
        # The segments that moved most, either way.
        breakdowns[other] = sorted(segments, key=lambda s: -abs(s["change"]))[:top]

    return {"dimension": dimension, "group": group, "latest": latest, "usual": round(usual, 1),
            "change": round(change), "breakdowns": breakdowns}  # whole visits; the shares above use the exact change


# A segment explains a change when it holds at least half of the change, and that is well
# above its usual share of the group's visits. The Breakdown Analyst's instructions say the same.
MIN_SHARE_OF_CHANGE = 50
MIN_POINTS_ABOVE_USUAL = 30


def explaining_segments(breakdown: dict) -> set[tuple[str, str]]:
    """The (dimension, segment) pairs in a break_down() result that explain the change."""
    return {
        (dimension, s["segment"])
        for dimension, segments in breakdown["breakdowns"].items()
        for s in segments
        if s["share_of_change_pct"] >= MIN_SHARE_OF_CHANGE
        and s["points_above_usual"] >= MIN_POINTS_ABOVE_USUAL
        and s["segment"] != "(none recorded)"
    }


def same_changes(breakdowns: dict[tuple[str, str], dict]) -> set[frozenset]:
    """Pairs of flagged groups that are one change seen twice, like Humana and 18-34.

    breakdowns holds each flagged group's break_down(), keyed by (dimension, group).
    Two groups are the same change when each holds at least half of the other's change: the
    Humana drop was almost all 18-34 visits, and those visits are over half of the 18-34 drop.
    One way is not enough: 80+ holds most of the emergency rise, but emergency is only a third of
    the 80+ rise, so the 80+ rise is mostly something else.
    """
    flagged = list(breakdowns)

    def share(a, b):  # b's share of a's change, if b is among a's segments
        for segment in breakdowns[a]["breakdowns"].get(b[0], []):
            if segment["segment"] == b[1]:
                return segment["share_of_change_pct"]
        return 0

    return {
        frozenset([a, b])
        for i, a in enumerate(flagged)
        for b in flagged[i + 1:]
        if a[0] != b[0] and share(a, b) >= MIN_SHARE_OF_CHANGE and share(b, a) >= MIN_SHARE_OF_CHANGE
    }


if __name__ == "__main__":
    db = duckdb.connect("data/hospital.duckdb", read_only=True)
    rows = detect(db)
    print(f"{'dimension':<11} {'group':<45} {'latest':>7} {'mean':>8} {'sd':>6} {'z':>7} {'change':>8}")
    for row in rows:
        mark = "  <- flagged" if row["flagged"] else ""
        print(f"{row['dimension']:<11} {row['group'][:45]:<45} {row['latest']:>7} {row['mean']:>8} "
              f"{row['sd']:>6} {row['z']:>7} {row['change_pct']:>+7}%{mark}")
    print(f"\n{sum(r['flagged'] for r in rows)} of {len(rows)} groups flagged (|z| > {THRESHOLD})")
