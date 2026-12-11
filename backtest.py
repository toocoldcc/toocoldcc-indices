"""ColdX Lite: offline, long-only, daily A-share simulation. Python 3.10+."""
import argparse
import json
from collections import defaultdict
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

CENT = D("0.01")
ROOT = Path(__file__).resolve().parent

def dec(value):
    n = D(str(value))
    if not n.is_finite():
        raise ValueError("non-finite number")
    return n

def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)

def day(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"expected YYYY-MM-DD: {value}")
    return value

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f, parse_float=D)

def unique(rows, cols):
    result = {}
    for row in rows:
        key = tuple(row[c] for c in cols)
        if key in result:
            raise ValueError(f"duplicate input: {key}")
        result[key] = row
    return result

def teaching_targets(slots, schedule, candidates):
    """Public 20-slot example only; this is not used by the simulator core."""
    if slots["schema_version"] != 1 or slots["data_product"] != "toocoldcc_composite_lite_teaching_slots":
        raise ValueError("unexpected teaching dataset")
    periods = defaultdict(dict)
    for (_, _), row in unique(slots["rows"], ("period", "industry")).items():
        if type(row["slots"]) is not int or row["slots"] < 1:
            raise ValueError("invalid slots")
        periods[row["period"]][row["industry"]] = row["slots"]
    if slots["slots_per_period"] != 20 or any(sum(p.values()) != 20 for p in periods.values()):
        raise ValueError("each period must have 20 slots")
    seen = unique(candidates, ("as_of", "symbol"))
    unique(schedule, ("period",))
    unique(schedule, ("trade_date",))
    result, skipped = [], []
    if not schedule:
        raise ValueError("no explicit signal/execution schedule")
    for s in schedule:
        signal, trade = day(s["signal_date"]), day(s["trade_date"])
        if signal >= trade or trade[:7] != s["period"]:
            raise ValueError("require prior signal day and execution in the specified teaching month")
        quotas = periods[s["period"]]
        pool = [(symbol, c) for (d, symbol), c in seen.items() if d == signal]
        if not pool:
            raise ValueError(f"no point-in-time pool for {signal}")
        weights = {}
        for industry, count in sorted(quotas.items()):
            eligible = []
            for symbol, c in pool:
                if c["industry"] != industry:
                    continue
                cap, px, minimum = dec(c["total_market_cap"]), dec(c["close_raw"]), c["min_buy"]
                if type(minimum) is not int or minimum <= 0 or cap <= 0 or px <= 0:
                    raise ValueError(f"invalid candidate: {symbol} on {signal}")
                if day(c["price_as_of"]) > signal:
                    raise ValueError("cannot use future prices")
                if px * minimum <= 20000:
                    eligible.append((-cap, symbol))
            for _, symbol in sorted(eligible)[:count]:
                weights[symbol] = "0.05"
            if len(eligible) < count:
                skipped.append({"period": s["period"], "industry": industry, "unfilled_slots": count-len(eligible)})
        result.append({"signal_date": signal, "trade_date": trade, "weights": weights})
    return {"targets": result, "unfilled_slots": skipped}

def sell_quantity(desired, held, minimum, step):
    """Largest legal sell at or below the excess, including permitted odd lots."""
    qty = min(int(desired), held)
    if qty <= 0:
        return 0
    if step == 1:
        return qty if qty >= minimum or qty == held else 0
    whole = qty // step * step
    odd = held % step
    return max(whole, odd + (qty-odd)//step*step) if odd and qty >= odd else whole

def months_after(day0, months):
    year, index = divmod(day0.year*12 + day0.month-1 + months, 12)
    return date(year, index+1, min(day0.day, monthrange(year,index+1)[1]))

def dividend_tax_rate(acquired, sold):
    """Teaching model for the post-2015 mainland individual-investor regime."""
    acquired = date.fromisoformat(acquired)
    held_through = date.fromisoformat(sold)-timedelta(days=1)
    if held_through < months_after(acquired,1):
        return D("0.20")
    if held_through < months_after(acquired,12):
        return D("0.10")
    return D(0)

def sell_lots(lots, qty, day0):
    """Preview FIFO consumption. The caller commits it only on a fill."""
    left, tax, updated = qty, D(0), []
    for held, acquired, basis in lots:
        cut = min(left,held)
        part = basis*cut/held
        if cut:
            tax += part*dividend_tax_rate(acquired,day0)
        if held>cut:
            updated.append((held-cut,acquired,money(basis-part)))
        left -= cut
    if left:
        raise ValueError("sale exceeds tax-lot inventory")
    return money(tax), updated

def action_lots(lots, ratio, basis_per_share, settled_shares):
    """Keep total integer shares unchanged by allocating rounding across lots."""
    exact = [n*ratio for n,_,_ in lots]
    whole = [int(n) for n in exact]
    extra = settled_shares-sum(whole)
    if not 0 <= extra <= sum(x!=n for x,n in zip(exact,whole)):
        raise ValueError("settlement outside tax-lot share entitlement")
    for i in sorted(range(len(whole)),key=lambda j:(whole[j]-exact[j],j))[:extra]:
        whole[i] += 1
    updated = []
    for i,(held,acquired,basis) in enumerate(lots):
        amount = money(basis+held*basis_per_share)
        if not whole[i] and amount:
            raise ValueError("fractional tax lot extinguished with remaining basis")
        if whole[i]:
            updated.append((whole[i],acquired,amount))
    return updated

def settle_fractional_shares(a, count, session, symbol):
    """Use an explicit account outcome; scenario floor/ceil is never implicit."""
    floor = int(count)
    info = a.get("fractional_settlement")
    if info is not None and (not isinstance(info,dict) or
                             not isinstance(info.get("source"),str) or not info["source"].strip() or
                             info.get("method") not in ("reported","floor_scenario","ceil_scenario")):
        raise ValueError(f"invalid fractional settlement metadata: {symbol} {session}")
    if count == floor:
        if info is not None and (info.get("method") == "reported" and
                                  (info.get("shares_after") != floor or dec(info.get("cash_net","0")) != 0)):
            raise ValueError(f"settlement conflicts with integral entitlement: {symbol} {session}")
        return floor, D(0), None
    if info is None:
        raise ValueError(f"fractional entitlement requires explicit settlement and source: {symbol} {session}")
    method = info.get("method")
    if method == "reported":
        shares = info.get("shares_after")
        cash = dec(info["cash_net"]) if "cash_net" in info else None
        if type(shares) is not int or shares not in (floor,floor+1) or cash is None or cash < 0:
            raise ValueError(f"invalid share or net cash settlement: {symbol} {session}")
        if cash and shares != floor:
            raise ValueError("cannot credit a full extra share and cash for the same fraction")
    elif method in ("floor_scenario","ceil_scenario"):
        if "shares_after" in info or "cash_net" in info:
            raise ValueError("do not mix account outcomes with approximation modes")
        shares, cash = floor+(method=="ceil_scenario"), D(0)
    else:
        raise ValueError(f"unknown fractional settlement method: {method}")
    row = {"date":session,"symbol":symbol,"method":method,"source":info["source"],
           "theoretical_shares":count,"shares_after":shares,"cash_net":money(cash)}
    return shares, money(cash), row

def fee_settings(overrides=None):
    """Defaults for teaching. Broker and slippage values are assumptions."""
    given = overrides or {}
    settings = {}
    for key, default in {"commission_bps":"0.86","min_commission":"5","slippage_bps":"5",
                         "sell_stamp_bps":None,"transfer_bps":None}.items():
        value = given.get(key,default)
        if value is None and key not in ("sell_stamp_bps","transfer_bps"):
            raise ValueError(f"missing cost setting: {key}")
        settings[key] = dec(value) if value is not None else None
        if settings[key] is not None and settings[key] < 0:
            raise ValueError(f"negative cost setting: {key}")
    included = given.get("commission_includes_transfer_fee",False)
    if type(included) is not bool or (included and settings["transfer_bps"] not in (None,D(0))):
        raise ValueError("transfer fee cannot be both included and charged separately")
    if settings["slippage_bps"]>=10000:
        raise ValueError("invalid slippage setting")
    settings["commission_includes_transfer_fee"] = included
    if set(given)-set(settings):
        raise ValueError("unknown costs field")
    return settings

def trade_fees(settings, symbol, trade_date, side, notional):
    stamp, transfer = settings["sell_stamp_bps"], settings["transfer_bps"]
    if settings["commission_includes_transfer_fee"]:
        transfer = D(0)
    if (transfer is None or (side=="sell" and stamp is None)) and trade_date<"2016-01-01":
        raise ValueError("historical policy defaults cover 2016 onwards; supply explicit rates for earlier dates")
    if transfer is None:
        if not symbol.endswith((".SH",".SZ")):
            raise ValueError("public transfer schedule is for .SH/.SZ A-shares; supply an explicit rate for other instruments")
        transfer = D("0.2") if trade_date<"2022-04-29" else D("0.1")
    if stamp is None:
        stamp = D("10") if trade_date<"2023-08-28" else D("5")
    result = {
        "commission":money(max(settings["min_commission"],notional*settings["commission_bps"]/10000)),
        "transfer_fee":money(notional*transfer/10000),
        "stamp_duty":money(notional*stamp/10000) if side=="sell" else D("0.00"),
        "slippage":money(notional*settings["slippage_bps"]/10000),
    }
    result["total"] = sum(result.values(),D(0))
    return result

def resolve_limits(bar, session, symbol):
    """Prefer upstream prices; calculate missing sides only from an explicit rule."""
    label = f"{symbol} on {session}"
    up, down = bar.get("limit_up"), bar.get("limit_down")
    status = bar.get("limit_status")
    rule = bar.get("limit_rule")
    if status not in (None,"unrestricted"):
        raise ValueError(f"unknown limit_status for {label}")
    if status == "unrestricted":
        if up is not None or down is not None or rule is not None:
            raise ValueError(f"unrestricted session conflicts with limit inputs for {label}")
        return None, None, None
    up = dec(up) if up is not None else None
    down = dec(down) if down is not None else None
    if up is not None and down is not None:
        return up, down, None
    if not isinstance(rule,dict) or not isinstance(rule.get("source"),str) or not rule["source"].strip():
        raise ValueError(f"provide explicit limit prices or a sourced per-session limit_rule for {label}")
    if not {"pct","tick"}.issubset(rule) or bar.get("pre_close") is None:
        raise ValueError(f"limit_rule needs pct, tick and pre_close for {label}")
    ref, pct, tick = dec(bar["pre_close"]), dec(rule["pct"]), dec(rule["tick"])
    if not (ref>0 and 0<pct<1 and tick>0 and tick%CENT==0):
        raise ValueError(f"invalid limit_rule for {label}; only RMB cent-or-coarser ticks supported")
    def rounded(n):
        return (n/tick).quantize(D(1),rounding=ROUND_HALF_UP)*tick
    estimated = []
    if up is None:
        up = max(rounded(ref*(1+pct)),rounded(ref+tick),tick)
        estimated.append("limit_up")
    if down is None:
        down = max(tick,min(rounded(ref*(1-pct)),rounded(ref-tick)))
        estimated.append("limit_down")
    return up, down, {"date":session,"symbol":symbol,"estimated":estimated,
                       "source":rule["source"],"pre_close":ref,"pct":pct,"tick":tick,
                       "limit_up":up,"limit_down":down}

def simulate(data):
    calendar = [day(x) for x in data["calendar"]]
    if not calendar or calendar != sorted(set(calendar)):
        raise ValueError("calendar must be non-empty, unique and sorted")
    sessions = set(calendar)
    if data["price_basis"] != "raw":
        raise ValueError("use raw prices with explicit corporate actions, never adjusted prices")
    cash = money(dec(data["initial_cash"]))
    if cash <= 0:
        raise ValueError("initial cash must be positive")
    initial = cash
    costs_settings = fee_settings(data.get("costs"))
    bars = unique(data["bars"], ("date", "symbol"))
    actions = unique(data.get("actions", []), ("date", "symbol"))
    targets = unique(data["targets"], ("trade_date",))
    for rows in (bars, actions, targets):
        if any(k[0] not in sessions for k in rows):
            raise ValueError("row falls outside the supplied trading calendar")
    for t in targets.values():
        if day(t["signal_date"]) >= day(t["trade_date"]):
            raise ValueError("target must be known before execution day")
    actions_by_day = defaultdict(list)
    for (d, s), a in actions.items():
        actions_by_day[d].append((s, a))
    specs = data["instruments"]
    def rule(s):
        cfg = specs[s]
        m, step = cfg["min_buy"], cfg["step"]
        if type(m) is not int or type(step) is not int or m <= 0 or step <= 0 or m % step:
            raise ValueError(f"invalid lot rules for {s}")
        return m, step
    execution = data.get("execution", {})
    sizing = execution.get("sizing", "pre_close")
    retry_sells = execution.get("retry_sells", True)
    limit_buy = execution.get("limit_up_buy", "legacy_intraday_break")
    refill_buys = execution.get("refill_after_exit", True)
    if (sizing not in ("pre_close","open") or type(retry_sells) is not bool
        or type(refill_buys) is not bool or limit_buy not in ("legacy_intraday_break","block")):
        raise ValueError("invalid execution settings")
    holdings, last, lots = defaultdict(int), {}, defaultdict(list)
    pending_sells = {}  # symbol -> (shares to keep, original decision date)
    pending_buys = {}   # symbol -> (remaining notional budget, original decision date)
    fills, rejects, nav, fractional_events = [], [], [], []
    limit_fallbacks = {}
    def bar(d, s):
        if (d,s) not in bars:
            raise ValueError(f"missing bar for {s} on {d}; explicit suspended bar required")
        b = bars[d,s]
        if type(b["suspended"]) is not bool:
            raise ValueError("suspended must be true/false")
        return b
    for d in calendar:
        for s, a in sorted(actions_by_day[d]):
            ratio = dec(a.get("share_ratio","1"))
            if "gross_cash_per_old_share" in a and "net_cash_per_old_share" in a:
                raise ValueError("choose gross or net dividend, not both")
            if "net_cash_per_old_share" in a and "taxable_per_old_share" in a:
                raise ValueError("cannot apply deferred tax to an already-net event")
            gross = "gross_cash_per_old_share" in a
            dividend = dec(a.get("gross_cash_per_old_share",a.get("net_cash_per_old_share","0")))
            tax_basis = dec(a.get("taxable_per_old_share",dividend if gross else "0"))
            if ratio <= 0 or min(dividend,tax_basis) < 0:
                raise ValueError("invalid corporate action")
            old = holdings[s]
            if not old:
                continue
            settled, cash_in_lieu, frac_row = settle_fractional_shares(a,old*ratio,d,s)
            holdings[s] = settled
            lots[s] = action_lots(lots[s],ratio,tax_basis,settled)
            if frac_row is not None:
                fractional_events.append(frac_row)
                cash += cash_in_lieu
            if s in pending_sells:
                keep, decision = pending_sells[s]
                pending_sells[s] = (int(keep*ratio), decision)
            cash += money(old*dividend)
            if old and s in last:
                last[s] = (last[s]-dividend)/ratio
                if last[s] <= 0:
                    raise ValueError("invalid stale mark after corporate action")
        rebalance = (d,) in targets
        if rebalance or pending_sells:
            if rebalance:
                # The newest target supersedes any outstanding quantities.
                pending_sells.clear()
                pending_buys.clear()
                w = {s:dec(x) for s,x in targets[d,]["weights"].items()}
                signal = targets[d,]["signal_date"]
                if any(x < 0 for x in w.values()) or sum(w.values()) > 1:
                    raise ValueError("long-only target weights must sum to at most 1")
                symbols = sorted({s for s,x in holdings.items() if x} | {s for s,x in w.items() if x})
            else:
                symbols = sorted(pending_sells)
            plan_bars = {s:bar(d,s) for s in symbols}
            if rebalance:
                references = {}
                no_reference = set()
                for s,b in plan_bars.items():
                    if "pre_close" in b and b["pre_close"] is not None and sizing == "pre_close":
                        ref = dec(b["pre_close"])
                    elif b["suspended"]:
                        ref = last.get(s)
                    elif sizing == "open":
                        ref = dec(b["open"])
                    else:
                        raise ValueError(f"missing pre_close for {s} on {d}")
                    if ref is None and b["suspended"] and not holdings[s]:
                        no_reference.add(s)
                        rejects.append({"date":d,"symbol":s,"side":"buy","reason":"suspended"})
                        continue
                    if ref is None or ref <= 0:
                        raise ValueError(f"non-positive sizing reference for {s} on {d}")
                    references[s] = ref
                equity = cash + sum(n*references[s] for s,n in holdings.items() if n)
                want = {}
                for s in symbols:
                    if s in no_reference:
                        continue
                    want[s] = equity*w.get(s,0)/references[s]
            else:
                want = {s:keep for s,(keep,_) in pending_sells.items()}
            cash_released = False
            for side in ("sell","buy"):
                is_refill = side=="buy" and not rebalance
                if is_refill and not (cash_released and pending_buys):
                    continue
                symbols_for_side = sorted(pending_buys) if is_refill else sorted(want,key=lambda s:(side=="sell" and want[s]>0,s))
                for s in symbols_for_side:
                    m, step = rule(s)
                    held = holdings[s]
                    b = bar(d,s) if is_refill else plan_bars[s]
                    raw = None if b["suspended"] else dec(b["open"])
                    if raw is not None and raw <= 0:
                        raise ValueError(f"non-positive open for {s} on {d}")
                    if is_refill:
                        if raw is None:
                            continue
                        budget,decision = pending_buys[s]
                        qty = int(budget/raw)//step*step
                    else:
                        decision = signal if rebalance else pending_sells[s][1]
                        delta = want[s]-held
                        qty = int(delta)//step*step if side=="buy" and delta>0 else (
                            sell_quantity(-delta,held,m,step) if side=="sell" and delta<0 else 0)
                        if side=="buy" and rebalance:
                            budget = max(D(0),equity*w.get(s,0)-held*references[s])
                    if not qty or (side=="buy" and qty<m):
                        if side=="sell":
                            pending_sells.pop(s,None)
                        continue
                    if side == "sell" and retry_sells:
                        pending_sells[s] = (want[s], decision)
                    reason = None
                    if b["suspended"]:
                        reason = "suspended"
                    else:
                        up, down, estimated = resolve_limits(b,d,s)
                        if up is not None and not 0 < down <= raw <= up:
                            raise ValueError(f"raw open falls outside supplied price limits for {s} on {d}")
                        if estimated is not None:
                            limit_fallbacks[d,s] = estimated
                        if side=="buy" and up is not None and raw==up:
                            low = b.get("low")
                            if limit_buy == "block" or low is None or not D(0) < dec(low) < raw:
                                reason = "limit_up"
                        if side=="sell" and down is not None and raw==down:
                            reason = "limit_down"
                    if reason:
                        rejects.append({"date":d,"symbol":s,"side":side,"reason":reason,"shares":qty})
                        continue
                    px = money(raw)  # benchmark fill price; modeled slippage is a separate cash cost
                    if px <= 0:
                        raise ValueError("non-positive simulated fill price")
                    requested = qty
                    if side=="buy":
                        qty = min(qty,int(cash/px))//step*step
                        while qty >= m and qty*px+trade_fees(costs_settings,s,d,side,qty*px)["total"] > cash:
                            qty -= step
                        qty = qty if qty >= m else 0
                        if qty < requested:
                            rejects.append({"date":d,"symbol":s,"side":side,"reason":"cash_or_lot","shares":requested-qty})
                    notional = money(qty*px)
                    if side=="buy" and refill_buys:
                        if is_refill or (qty<requested and any(keep==0 for keep,_ in pending_sells.values())):
                            remaining = money(budget-notional)
                            if remaining>0:
                                pending_buys[s] = (remaining,decision)
                            else:
                                pending_buys.pop(s,None)
                    if not qty:
                        continue
                    tax, remaining_lots = sell_lots(lots[s],qty,d) if side=="sell" else (D(0),None)
                    components = trade_fees(costs_settings,s,d,side,notional)
                    cost = components.pop("total")+tax
                    if side=="sell" and cash+notional-cost < 0:
                        rejects.append({"date":d,"symbol":s,"side":side,"reason":"cash_for_fees","shares":qty})
                        continue
                    cash += notional-cost if side=="sell" else -notional-cost
                    holdings[s] += qty if side=="buy" else -qty
                    if side=="buy":
                        lots[s].append((qty,d,D(0)))
                    else:
                        lots[s] = remaining_lots
                        pending_sells.pop(s,None)
                        cash_released |= not rebalance and want[s]==0 and notional>cost
                    fills.append({"date":d,"symbol":s,"side":side,"shares":qty,"price":px,"fee":cost,
                                  **components,"dividend_tax":tax,"signal_date":decision,"retry":not rebalance,
                                  "buy_reason":"after_delayed_sale" if is_refill else ""})
            if not any(keep==0 for keep,_ in pending_sells.values()):
                pending_buys.clear()
        for s, qty in sorted(holdings.items()):
            if not qty:
                continue
            b = bar(d,s)
            if not b["suspended"]:
                last[s] = dec(b["close"])
            if s not in last or last[s] <= 0:
                raise ValueError(f"missing end-of-day mark: {s} {d}")
        equity = money(cash+sum(n*last[s] for s,n in holdings.items() if n))
        nav.append({"date":d,"cash":cash,"equity":equity,"nav":equity/initial})
    peak, drawdown = initial, D(0)
    for point in nav:
        peak = max(peak,point["equity"])
        drawdown = min(drawdown,point["equity"]/peak-1)
    elapsed = (date.fromisoformat(calendar[-1])-date.fromisoformat(calendar[0])).days
    ratio = nav[-1]["equity"]/initial
    metrics = {"total_return":ratio-1,"max_drawdown":drawdown,
               "annual_return":ratio**(D("365.25")/elapsed)-1 if elapsed else None,
               "calendar_days":elapsed}
    return {"metrics":metrics,"nav":nav,"fills":fills,"unfilled":rejects,
            "positions":{s:n for s,n in holdings.items() if n},
            "fractional_settlements":fractional_events,
            "limit_fallbacks":list(limit_fallbacks.values()),
            "pending_sells":{s:{"shares":sell_quantity(holdings[s]-keep,holdings[s],*rule(s)),"signal_date":signal}
                             for s,(keep,signal) in sorted(pending_sells.items())},
            "pending_buys":{s:{"cash_budget":budget,"signal_date":signal}
                            for s,(budget,signal) in sorted(pending_buys.items())}}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="tool",required=True)
    a = sub.add_parser("simulate"); a.add_argument("input"); a.add_argument("output")
    a.add_argument("--targets",help="JSON produced by the targets subcommand")
    a = sub.add_parser("targets"); a.add_argument("input"); a.add_argument("output")
    a.add_argument("--slots",required=True,help="teaching slots retrieved via SKILL.md, or a synthetic fixture")
    args = p.parse_args()
    source = load(args.input)
    if args.tool == "simulate":
        if args.targets:
            source["targets"] = load(args.targets)["targets"]
        result = simulate(source)
    else:
        result = teaching_targets(load(args.slots),source["schedule"],source["candidates"])
    with open(args.output,"w",encoding="utf-8") as f:
        json.dump(result,f,default=str,ensure_ascii=False,indent=2)
        f.write("\n")

if __name__ == "__main__":
    main()
