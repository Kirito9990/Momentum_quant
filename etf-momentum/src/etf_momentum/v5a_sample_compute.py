"""Compute research-only ranks, exit evidence and aggregate results in Index One."""

from collections import Counter, defaultdict
import hashlib
import json
import math
import statistics

FACTORS = ("price_momentum", "low_volatility", "short_reversal", "volume_change")


def clean(value):
    if not isinstance(value, dict):
        return value
    return {key: (None if isinstance(item, float) and not math.isfinite(item) else item)
            for key, item in value.items()}


def positive(value):
    return value is not None and math.isfinite(value) and value > 0


def scores(prices, sessions):
    # Only pre-specified completed trading sessions through the signal close.
    panel = [prices.get(day) for day in sessions[-127:]]
    if len(panel) < 127:
        return None
    margin = panel[-65:]
    if any(row is None or not positive(row["close"]) or not positive(row["volume"]) for row in margin):
        return None
    dollar = [row["close"] * row["volume"] for row in margin]
    liquidity = statistics.median(dollar[-20:])
    if liquidity < 1_000_000 or any(row is None or not positive(row["adjClose"]) for row in panel):
        return None
    adjusted = [row["adjClose"] for row in panel]
    daily = [right / left - 1 for left, right in zip(adjusted[-61:-1], adjusted[-60:])]
    return {
        "m63": adjusted[-1] / adjusted[-64] - 1,
        "m126": adjusted[-1] / adjusted[0] - 1,
        "low_volatility": -statistics.stdev(daily),
        "short_reversal": 1 - adjusted[-1] / adjusted[-6],
        "volume_change": statistics.mean(dollar[-5:]) / statistics.mean(dollar[:-5]),
        "liquidity": liquidity,
    }


def economic_label(prices, events, entry, exit_day, holding_sessions, delisted_at):
    """Label observed regular equity marks and flag other economics for reconciliation."""
    listed_end = str(delisted_at)[:10] if delisted_at else None
    if listed_end and entry <= listed_end < exit_day:
        return None, "reference_delisting"
    if listed_end and listed_end < entry:
        return None, "unavailable_at_entry"
    # A terminal conversion before entry also disables a fill. Use reference/EOD to prove entry.
    live_events = [event for event in events if entry <= str(event["date"])[:10] <= exit_day]
    irregular = [event for event in live_events
                 if event["kind"] not in ("dividend", "split") or event["status"] != "approved"]
    if irregular:
        return None, "irregular_or_unapproved_action"
    buy, sell = prices.get(entry), prices.get(exit_day)
    if not buy or not positive(buy["adjClose"]) or not positive(buy["volume"]):
        return None, "missing_or_untradeable_entry"
    if not sell or not positive(sell["adjClose"]) or not positive(sell["volume"]):
        return None, "missing_or_untradeable_exit"
    if any(day not in prices or not positive(prices[day]["volume"]) for day in holding_sessions):
        return None, "interior_missing_or_suspension"
    return sell["adjClose"] / buy["adjClose"] - 1, "ordinary_verified"


def average_rank(values):
    ordered = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    left = 0
    while left < len(ordered):
        right = left + 1
        while right < len(ordered) and values[ordered[right]] == values[ordered[left]]:
            right += 1
        rank = (left + 1 + right) / 2
        for index in ordered[left:right]:
            ranks[index] = rank
        left = right
    return ranks


def weighted_mean(numbers, weights):
    total = sum(weights)
    return sum(x * w for x, w in zip(numbers, weights)) / total if total else None


def rank_ic(rows, factor, issuer_counts=None):
    valid = [row for row in rows if row["label"] is not None]
    if len(valid) < 5:
        return None
    a = average_rank([row[factor] for row in valid])
    b = average_rank([row["label"] for row in valid])
    weights = [1 / issuer_counts[row["issuer"]] for row in valid] if issuer_counts else [1] * len(valid)
    ma, mb = weighted_mean(a, weights), weighted_mean(b, weights)
    ca = [x - ma for x in a]
    cb = [x - mb for x in b]
    denom = math.sqrt(sum(w*x*x for w, x in zip(weights, ca)) * sum(w*y*y for w, y in zip(weights, cb)))
    return sum(w*x*y for w, x, y in zip(weights, ca, cb)) / denom if denom else None


def grouping(rows, factor):
    ordered = sorted(rows, key=lambda row: (row[factor], row["stable_id"]))
    bins = [list() for _ in range(5)]
    for i, row in enumerate(ordered):
        bins[i * 5 // len(ordered)].append(row)
    return bins


def packet(section, key, payload):
    return {"section": section, "key": key, "payload": json.dumps(clean(payload), sort_keys=True)}


def execution(inputs, params):
    meta = list(inputs["shortlist"]["output"].iter_rows(named=True))
    history = defaultdict(dict)
    pre_duplicates = set()
    forward_duplicates = set()
    for quote in inputs["history"]["output"].iter_rows(named=True):
        day = str(quote["date"])[:10]
        if day in history[quote["id"]]:
            duplicates = pre_duplicates if day <= params["signal"] else forward_duplicates
            duplicates.add(quote["id"])
        history[quote["id"]][day] = quote
    event_map = defaultdict(list)
    if "events" in inputs:
        for action in inputs["events"]["output"].iter_rows(named=True):
            event_map[action["id"]].append(action)
    selected = []
    fail_lookback = 0
    for line in meta:
        ident = line["id"]
        if ident in pre_duplicates:
            continue
        point = scores(history[ident], params["past_sessions"])
        if point is None:
            fail_lookback += 1
            continue
        issuer = line["cik"] or line["lei"]
        selected.append(point | {
            "id": ident, "stable_id": line["figi_share_class"],
            "issuer": str(issuer) if issuer else "unknown:" + ident,
            "issuer_known": bool(issuer), "cap": line["marketCap"],
            "delisted_at": line["delisted_at"],
        })
    selected = selected[:500]
    if selected:
        m63 = average_rank([row["m63"] for row in selected])
        m126 = average_rank([row["m126"] for row in selected])
        for row, a, b in zip(selected, m63, m126):
            row["price_momentum"] = (a + b) / (2 * len(selected))
    basis = [{k: row[k] for k in ("stable_id", "issuer", "cap", "liquidity") + FACTORS} for row in selected]
    digest = hashlib.sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()
    fields = ("registry_rows", "listed_rows", "same_date_cap_rows", "duplicate_listings_removed")
    audit = {name: meta[0][name] for name in fields} if meta else {}
    audit.update({"shortlist": len(meta), "selected": len(selected), "invalid_lookback_or_liquidity": fail_lookback,
                  "duplicate_eod_ids": len(pre_duplicates | forward_duplicates), "unknown_issuer": sum(not row["issuer_known"] for row in selected),
                  "snapshot_sha256": digest})
    split_audit = [packet("audit", "universe", {key: audit.pop(key) for key in fields if key in audit}),
                   packet("audit", "snapshot", {"sha256": audit.pop("snapshot_sha256")})]
    if not params.get("entry"):
        return split_audit + [packet("audit", "counts", audit)]
    reasons = Counter()
    event_counts = Counter()
    for row in selected:
        actions = event_map[row["id"]]
        for action in actions:
            event_counts[str(action["kind"]) + "|" + str(action["status"])] += 1
        row["label"], row["reason"] = economic_label(
            history[row["id"]], actions, params["entry"], params["exit_day"],
            params["holding_sessions"], row["delisted_at"],
        )
        if row["id"] in forward_duplicates:
            row["label"], row["reason"] = None, "duplicate_forward_quote"
        reasons[row["reason"]] += 1
    cap = sum(row["cap"] for row in selected)
    missing_cap = sum(row["cap"] for row in selected if row["label"] is None)
    issuers = Counter(row["issuer"] for row in selected)
    audit.update({
        "distinct_research_issuer_keys": len(issuers),
        "multi_security_issuer_keys": sum(v > 1 for v in issuers.values()),
        "multi_security_cap_share": sum(row["cap"] for row in selected if issuers[row["issuer"]] > 1) / cap if cap else None,
        "unresolved_cap_share": missing_cap / cap if cap else None,
        "valid_labels": reasons["ordinary_verified"], "missing_labels": len(selected) - reasons["ordinary_verified"],
    })
    optional = ("distinct_research_issuer_keys", "multi_security_issuer_keys", "multi_security_cap_share",
                "unresolved_cap_share", "valid_labels", "missing_labels")
    exposures = {key: audit.pop(key) for key in optional}
    records = split_audit + [packet("audit", "counts", audit), packet("audit", "exposures", exposures),
                             packet("audit", "reasons", dict(reasons)),
               packet("audit", "cas", dict(event_counts))]
    for factor in FACTORS:
        records.append(packet("factors", factor, {"rank_ic": rank_ic(selected, factor),
                                                 "issuer_equal_rank_ic": rank_ic(selected, factor, issuers)}))
        for bucket, members in enumerate(grouping(selected, factor), 1):
            valid = [row for row in members if row["label"] is not None]
            labels = [row["label"] for row in valid]
            weights = [1 / issuers[row["issuer"]] for row in valid]
            records.append(packet("groups", factor + "|" + str(bucket), {
                "eligible": len(members), "verified": len(valid), "missing": len(members) - len(valid),
                "complete_case": statistics.mean(labels) if labels else None,
                "issuer_equal": weighted_mean(labels, weights),
                "long_loss_stress": (sum(labels) - (len(members) - len(valid))) / len(members) if members else None,
                "mean_liquidity": statistics.mean(row["liquidity"] for row in members) if members else None,
            }))
    return records


def execute(operation, context):
    params = operation["parameters"]["study"]
    return pl.DataFrame(execution(operation["input"], params))
