"""Give every candidate in the cast vote records a party, and check the CVRs against the count.

The CVRs name a candidate as the ballot prints it ("Moore-Miller", "Yes Dan Friedman") and
carry no party. The certified county results (``data/results/<E>/county/``) carry the party
and the totals. For each county and CVR contest this finds the results contest whose
candidates' names match best, matches each candidate by name (and, failing that, by an
identical vote total in that contest), and then requires every candidate's CVR votes to equal
the certified total. Ballot questions are checked the same way against
``data/results/<E>/questions/county/``.

Write-ins are not checked: the CVR has one "or write-in:" mark per oval filled, and the
certified results count only the write-ins that were tallied, by name or as "Other Write-Ins".
Their counts go to ``write_ins.csv`` side by side.

Run from the repository root, after ``scripts/cvr/read.py``::

    uv run python scripts/cvr/candidates.py [ELECTION ...]

Writes ``data/cvr/<E>/candidates.csv``, ``write_ins.csv`` and ``reconciliation.csv`` (CVR
against certified votes for each county and contest), prints the counties whose CVRs differ
from the count, and stops if a CVR candidate or question has no certified match.

The CVRs do not always equal the count. In PP24 Wicomico's CVRs hold about 105 more ballots
on each party's side than were certified, Prince George's about 0.35% fewer, and Baltimore
City's are a few dozen off; every other county agrees exactly. The aggregates use the CVRs as
they are, and reconciliation.csv says by how much each contest differs.
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ELECTIONS, OUT, RESULTS, write_provenance  # noqa: E402
from read import scan  # noqa: E402

SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}
# "Yes Dan Friedman"; Montgomery and Prince George's print "Yes /Si Anne K. Albright", and
# Montgomery's GG26 "JUD No Dan Friedman"
RETENTION = re.compile(r"^(?:JUD )?(Yes|No)(?:\s*/\s*(?:S[ií]|No))? (.+)$")


def norm(name: str) -> str:
    """Lower case, no accents, parentheticals, punctuation or generational suffixes."""
    s = unicodedata.normalize("NFKD", name.lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[.,\"'’“”]", " ", s)
    return " ".join(t for t in s.split() if t not in SUFFIXES)


def ends_with(full: str, part: str) -> bool:
    return full == part or full.endswith(" " + part)


def names_match(cvr: str, result: str) -> bool:
    """True when a CVR name is the results candidate. Tickets print as "Moore-Miller" in the
    CVR and "Wes Moore and Aruna Miller" in the results; a running mate's name may itself
    hold a hyphen or a space ("Oliver-ter Maat"), so every hyphen is tried as the split."""
    c, r = norm(cvr), norm(result)
    if c == r:
        return True
    if " and " not in r:
        return False
    first, second = r.split(" and ", 1)
    parts = cvr.split("-")
    for i in range(1, len(parts)):
        a, b = norm("-".join(parts[:i])), norm("-".join(parts[i:]))
        if a and b and ends_with(first, a) and ends_with(second, b):
            return True
    return False


def load_results(election: str) -> pl.DataFrame:
    files = sorted((RESULTS / election / "county").glob("*.csv"))
    df = pl.concat([pl.read_csv(f, infer_schema_length=0) for f in files], how="diagonal_relaxed")
    if "total_against" not in df.columns:  # primaries have no retention or against column
        df = df.with_columns(pl.lit(None, pl.Utf8).alias("total_against"))
    return df.select(
        "county", "party_file", "office",
        pl.col("district").fill_null(""), "candidate", pl.col("party").fill_null(""),
        pl.col("write_in").cast(pl.Int8),
        pl.col("total_votes").cast(pl.Int64),
        pl.col("total_against").cast(pl.Int64, strict=False),
    )  # fmt: skip


def load_questions(election: str) -> pl.DataFrame:
    files = sorted((RESULTS / election / "questions" / "county").glob("*.csv"))
    if not files:
        return pl.DataFrame()
    df = pl.concat([pl.read_csv(f, infer_schema_length=0) for f in files], how="diagonal_relaxed")
    return df.select(
        "county", "question", "how_it_runs",
        pl.col("total_votes").cast(pl.Int64), pl.col("total_against").cast(pl.Int64),
    )  # fmt: skip


def cvr_tallies(election: str) -> pl.DataFrame:
    """Votes per county, contest and candidate, and write-in marks per contest."""
    return (
        scan(election)
        .filter(pl.col("kind").is_in(["vote", "write_in"]))
        .group_by(
            "county",
            "contest",
            "contest_party",
            "contest_name",
            "contest_code",
            "kind",
            "candidate",
            "candidate_id",
        )  # fmt: skip
        .agg(pl.len().alias("cvr_votes"))
        .collect()
    )


def district_of(text: str) -> str:
    """A comparable district: "Representative in Congress (4)" and "04" are both "4";
    "Baltimore City Circuit Court 08" is "8"; no district is ""."""
    m = re.search(r"\(([^)]+)\)\s*$", text) or re.search(r"(\S+)$", text)
    if not m:
        return ""
    return m.group(1).lstrip("0").lower() or "0"


def party_file_of(contest_party: str | None, contest_name: str) -> str | None:
    """Which results file a primary contest's candidates are in; None in a general."""
    if contest_party:
        return contest_party.lower()
    if "Democratic" in contest_name:
        return "dem"
    if "Republican" in contest_name:
        return "rep"
    return None


def match_contest(cands: list[dict], groups: dict, district: str, party_file: str | None,
                  primary: bool) -> tuple[tuple | None, dict]:  # fmt: skip
    """The results contest these CVR candidates belong to, and candidate -> results row.

    Names decide; then a matching district (a primary's county files print president by
    county and again by congressional district); then the party's file (judges cross-file,
    so a primary's Democratic and Republican judicial contests carry the same names)."""
    best, best_key = None, None
    for key, rows in groups.items():
        if primary and party_file and key[0] not in (party_file, "all"):
            continue
        named = {}
        for c in cands:
            hits = [r for r in rows if names_match(c["name"], r["candidate"])]
            if len(hits) == 1:
                named[c["candidate"]] = hits[0]
        if not named:
            continue
        exact = sum(1 for c in cands if c["candidate"] in named
                    and certified(c, named[c["candidate"]]) == c["cvr_votes"])  # fmt: skip
        same_district = (district_of(key[2]) if key[2] else "") == district
        score = (len(named), same_district, exact, key[2] == "", -len(rows))
        if best is None or score > best:
            best, best_key, best_named = score, key, named
    if best_key is None:
        return None, {}
    rows = groups[best_key]
    # what the names left unmatched: an identical total in this contest, if only one row has it
    used = {id(r) for r in best_named.values()}
    for c in cands:
        if c["candidate"] in best_named:
            continue
        same = [r for r in rows if id(r) not in used and certified(c, r) == c["cvr_votes"]]
        if len(same) == 1 and c["side"] == "":
            best_named[c["candidate"]] = dict(same[0], matched_by="votes")
            used.add(id(same[0]))
    return best_key, best_named


def certified(c: dict, row: dict) -> int | None:
    return row["total_against"] if c["side"] == "no" else row["total_votes"]


def build(election: str) -> tuple[pl.DataFrame, pl.DataFrame, list[str]]:
    res = load_results(election)
    tallies = cvr_tallies(election)
    votes = tallies.filter(pl.col("kind") == "vote")
    write_marks = tallies.filter(pl.col("kind") == "write_in")
    questions = load_questions(election)

    out, wi, problems = [], [], []
    for (county,), cres in res.group_by("county"):
        groups: dict = {}
        for r in cres.filter(pl.col("write_in") == 0).iter_rows(named=True):
            groups.setdefault((r["party_file"], r["office"], r["district"]), []).append(r)
        cq = questions.filter(pl.col("county") == county) if questions.height else questions
        for (contest,), cv in votes.filter(pl.col("county") == county).group_by("contest"):
            first = cv.row(0, named=True)
            cands = []
            for r in cv.iter_rows(named=True):
                m = RETENTION.match(r["candidate"])
                side, name = (m.group(1).lower(), m.group(2)) if m else ("", r["candidate"])
                cands.append(dict(r, name=name, side=side))
            if first["contest_name"].startswith("Question "):
                out += check_question(election, county, first, cands, cq, problems)
                continue
            name = first["contest_name"]
            key, named = match_contest(
                cands,
                groups,
                district_of(name) if name.endswith(")") else "",
                party_file_of(first["contest_party"], name),
                election.startswith(("GP", "PP")),
            )
            for c in cands:
                row = named.get(c["candidate"])
                cert = certified(c, row) if row else None
                out.append({
                    "election": election, "county": county, "contest": contest,
                    "contest_code": c["contest_code"], "contest_party": c["contest_party"],
                    "candidate": c["candidate"], "candidate_id": c["candidate_id"],
                    "side": c["side"], "office": key[1] if key else None,
                    "district": key[2] if key else None, "party_file": key[0] if key else None,
                    "results_candidate": row["candidate"] if row else None,
                    "party": row["party"] if row else None,
                    "matched_by": row.get("matched_by", "name") if row else None,
                    "cvr_votes": c["cvr_votes"], "certified_votes": cert,
                })  # fmt: skip
                if row is None:
                    problems.append(f"{county} | {contest} | {c['candidate']}: no certified "
                                    "candidate matches")  # fmt: skip
            if key:
                w = cres.filter(
                    (pl.col("party_file") == key[0]) & (pl.col("office") == key[1])
                    & (pl.col("district") == key[2]) & (pl.col("write_in") == 1)
                )["total_votes"].sum()  # fmt: skip
                marks = write_marks.filter(
                    (pl.col("county") == county) & (pl.col("contest") == contest)
                )["cvr_votes"].sum()  # fmt: skip
                wi.append({"election": election, "county": county, "contest": contest,
                           "office": key[1], "district": key[2],
                           "cvr_write_in_marks": marks, "certified_write_ins": w})  # fmt: skip
    cand = pl.DataFrame(out, infer_schema_length=None).sort("county", "contest", "candidate")
    return cand, pl.DataFrame(wi).sort("county", "contest"), problems


def check_question(election, county, first, cands, cq, problems) -> list[dict]:
    label = first["contest_name"].removeprefix("Question ").strip()
    rows = cq.filter(pl.col("question") == label) if cq.height else cq
    if rows.height > 1:  # a county printing a state and a local question with one number
        rows = rows.filter(pl.col("how_it_runs") == "State")
    row = rows.row(0, named=True) if rows.height == 1 else None
    out = []
    for c in cands:
        side = "for" if re.match(r"^(For|Yes)\b", c["candidate"]) else "against"
        cert = (row["total_votes"] if side == "for" else row["total_against"]) if row else None
        out.append({
            "election": election, "county": county, "contest": first["contest"],
            "contest_code": c["contest_code"], "contest_party": None,
            "candidate": c["candidate"], "candidate_id": c["candidate_id"], "side": side,
            "office": f"Question {label}", "district": "", "party_file": None,
            "results_candidate": None, "party": None,
            "matched_by": "question" if row else None,
            "cvr_votes": c["cvr_votes"], "certified_votes": cert,
        })  # fmt: skip
    if row is None:
        problems.append(f"{county} | {first['contest']}: no certified question {label!r}")
    return out


def reconcile(cand: pl.DataFrame) -> pl.DataFrame:
    """CVR votes against certified votes, per county and contest. Questions are compared by
    side, since one side can print in two wordings on different ballot styles."""
    return (
        cand.filter(pl.col("certified_votes").is_not_null())
        .group_by("election", "county", "contest", "office", "district", "side")
        .agg(pl.col("cvr_votes").sum(),
             pl.when(pl.col("office").str.starts_with("Question "))
             .then(pl.col("certified_votes").first())
             .otherwise(pl.col("certified_votes").sum()).first().alias("certified_votes"))
        .group_by("election", "county", "contest", "office", "district")
        .agg(pl.col("cvr_votes").sum(), pl.col("certified_votes").sum())
        .with_columns((pl.col("cvr_votes") - pl.col("certified_votes")).alias("difference"))
        .sort("county", "contest")
    )  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("elections", nargs="*", default=list(ELECTIONS))
    args = ap.parse_args()
    failed = False
    for e in args.elections:
        cand, wi, problems = build(e)
        (OUT / e).mkdir(parents=True, exist_ok=True)
        cand.write_csv(OUT / e / "candidates.csv")
        wi.write_csv(OUT / e / "write_ins.csv")
        write_provenance(e)
        rec = reconcile(cand)
        rec.write_csv(OUT / e / "reconciliation.csv")
        n = cand.filter(pl.col("certified_votes") == pl.col("cvr_votes")).height
        print(f"{e}: {n:,} of {cand.height:,} candidate-county totals equal the count")
        off = rec.filter(pl.col("difference") != 0)
        for (county,), g in off.group_by("county", maintain_order=True):
            worst = g.sort(pl.col("difference").abs(), descending=True).row(0, named=True)
            print(f"   {county}: {g.height} contests differ, the most {worst['difference']:+,} "
                  f"({worst['contest']})")  # fmt: skip
        if problems:
            failed = True
            print(f"{e}: {len(problems)} CVR candidates or questions with no certified match")
            for p in problems[:60]:
                print("  ", p)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
