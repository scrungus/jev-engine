"""Translate the pilot ledger and individual journals without resuming a campaign."""
from collections import Counter


def collect(inv):
    ledger = inv.database("codex-campaign.sqlite3")
    scope, = ledger["campaign_scope"]
    identity = scope["campaign_id"]
    roles = {r["operation"]: r["role"] for r in ledger["codex_roles"]}
    for row in ledger["codex_attempts"]:
        op = row["operation"]
        tokens = None
        if row["input_total"] is not None and row["output_total"] is not None:
            tokens = (row["input_total"] - row["baseline_input"]
                      + row["output_total"] - row["baseline_output"])
        inv.usage.append((op, roles.get(op), tokens, row))
    waivers = ledger.get("receipt_waivers", [])
    ceiling = min((w["measured_ceiling"] for w in waivers), default=None)
    # A repair-specific grant cannot increase the campaign's general ceiling.
    amendments = [w["ceiling"] for w in ledger.get("waiver_repair_amendments", [])]
    if waivers or amendments:
        inv.blockers.append("review receipt waivers and scope of repair grants")
    budget = int(scope["token_limit"])
    if sum(u[2] or 0 for u in inv.usage) >= min(budget, ceiling if ceiling is not None else budget):
        inv.blockers.append("effective token allowance exhausted")
    missing = []
    unbound = []
    reports = set()
    journals = sorted(inv.root.rglob("loop.db"))
    if not journals:
        raise ValueError("missing campaign journals")
    for path in journals:
        p = path.relative_to(inv.root)
        events = inv.database(p)["loop_events"]
        if not events or events[0]["kind"] != "start":
            raise ValueError("invalid journal")
        owner = events[0]["payload"].get("campaign_id")
        if owner and owner != identity:
            raise ValueError("foreign journal")
        if not owner:
            unbound.append(str(p))
        if events[-1]["kind"] == "finished":
            reports.add(events[-1]["sha"])
        else:
            missing.append(str(p))
    if missing or unbound:
        inv.blockers.append("review historical incomplete or unbound runs")
    if {r["sha"] for r in ledger["campaign_reports"]} - reports:
        raise ValueError("registered report is missing")
    for p in sorted(inv.root.rglob("lab.sqlite")):
        inv.database(p.relative_to(inv.root))
    inv.file("brief.md")
    for p in sorted(inv.root.rglob("authored-development.sqlite")):
        inv.file(p.relative_to(inv.root))
    inv.blockers.append("verify research tip, external artifacts and historical repairs")
    return dict(identity=identity, budget=budget, ceiling=ceiling,
                details=dict(journals=len(journals), incomplete=missing, unbound=unbound,
                             roles=dict(Counter(roles.values())), repair_ceilings=amendments,
                             reports_verified=len(ledger["campaign_reports"])))
