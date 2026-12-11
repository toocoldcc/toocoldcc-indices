from decimal import Decimal as D
from copy import deepcopy
import unittest
from backtest import ROOT, load, simulate, teaching_targets, sell_quantity, sell_lots, dividend_tax_rate, fee_settings, trade_fees, resolve_limits

class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.data=load(ROOT/"examples/simulation.json")

    def test_demo_golden(self):
        r=simulate(self.data)
        self.assertEqual([n["equity"] for n in r["nav"]],
                         [D("10000"),D("10000"),D("10000"),D("10300")])
        self.assertEqual([f["shares"] for f in r["fills"]],[1000,2000,1000])
        self.assertEqual(r["positions"],{"DEMO_B":1000})
        self.assertEqual([x["reason"] for x in r["unfilled"]],
                         ["suspended","limit_up","limit_down","cash_or_lot"])
        self.assertEqual(r["metrics"]["max_drawdown"],0)

    def test_adjusted_rejected(self):
        self.data["price_basis"]="qfq"
        with self.assertRaisesRegex(ValueError,"raw"):
            simulate(self.data)

    def test_missing_data_is_not_suspension(self):
        del self.data["bars"][1]
        with self.assertRaisesRegex(ValueError,"missing bar"):
            simulate(self.data)

    def test_future_targets_rejected(self):
        self.data["targets"][0]["signal_date"]="2020-01-02"
        with self.assertRaisesRegex(ValueError,"before"):
            simulate(self.data)

    def test_dupe(self):
        self.data["bars"].append(deepcopy(self.data["bars"][0]))
        with self.assertRaisesRegex(ValueError,"duplicate"):
            simulate(self.data)

    def test_cash_respects_minimum_fee(self):
        self.data["costs"]["min_commission"]=5
        r=simulate(self.data)
        self.assertEqual(r["fills"][0]["shares"],900)
        self.assertTrue(all(n["cash"]>=0 for n in r["nav"]))

    def test_missing_price_limit_fails(self):
        del self.data["bars"][0]["limit_up"]
        with self.assertRaisesRegex(ValueError,"explicit limit"):
            simulate(self.data)

    def test_missing_calendar_day(self):
        self.data["calendar"].remove("2020-01-03")
        with self.assertRaisesRegex(ValueError,"outside"):
            simulate(self.data)

    def test_data_and_exact_affordability(self):
        s=load(ROOT/"examples/demo-slots.json")
        c=load(ROOT/"examples/candidates.json")
        r=teaching_targets(s,c["schedule"],c["candidates"])
        self.assertEqual(r["targets"][0]["weights"],{"DEMO_A":"0.05","DEMO_C":"0.05"})
        self.assertEqual(sum(x["unfilled_slots"] for x in r["unfilled_slots"]),18)
        self.assertEqual({x["period"] for x in s["rows"]},{"2099-05"})

    def test_future_candidate_price(self):
        s=load(ROOT/"examples/demo-slots.json")
        c=load(ROOT/"examples/candidates.json")
        c["candidates"][0]["price_as_of"]="2099-05-04"
        with self.assertRaisesRegex(ValueError,"future"):
            teaching_targets(s,c["schedule"],c["candidates"])

    def test_preclose_sizes_and_open_fills(self):
        self.data["calendar"] = ["2020-01-02"]
        self.data["targets"] = [dict(self.data["targets"][0],weights={"DEMO_A":"0.5"})]
        self.data["bars"] = [dict(self.data["bars"][0],open="12",close="12",limit_up="13")]
        self.data["actions"] = []
        new = simulate(self.data)["fills"][0]
        old = simulate(dict(self.data,execution={"sizing":"open"}))["fills"][0]
        self.assertEqual((new["shares"],new["price"]),(500,D("12")))
        self.assertEqual(old["shares"],400)

    def test_missing_preclose_raises_not_open_fallback(self):
        del self.data["bars"][0]["pre_close"]
        with self.assertRaisesRegex(ValueError,"missing pre_close"):
            simulate(self.data)

    def test_suspended_sell_retries_but_not_buy(self):
        self.data["targets"] = self.data["targets"][:2]
        r = simulate(self.data)
        self.assertEqual([(x["date"],x["side"]) for x in r["fills"]],
                         [("2020-01-02","buy"),("2020-01-07","sell")])
        self.assertTrue(r["fills"][-1]["retry"])
        self.assertEqual(r["fills"][-1]["signal_date"],"2020-01-02")
        self.assertEqual(r["positions"],{})
        self.assertEqual(simulate(dict(self.data,execution={"retry_sells":False}))["positions"],
                         {"DEMO_A":2000})

    def test_new_target_cancels_pending_liquidation(self):
        self.data["targets"] = self.data["targets"][:2] + [
           {"signal_date":"2020-01-03","trade_date":"2020-01-06","weights":{"DEMO_A":"0.9"}}]
        r=simulate(self.data)
        self.assertEqual(r["positions"],{"DEMO_A":2000})
        self.assertEqual(r["pending_sells"],{})

    def test_pending_trim_retains_share_target(self):
        self.data["targets"] = self.data["targets"][:2]
        self.data["targets"][1]["weights"]={"DEMO_A":"0.6"}
        r=simulate(self.data)
        self.assertEqual(r["fills"][-1]["shares"],800)
        self.assertEqual(r["positions"],{"DEMO_A":1200})
        self.assertEqual(r["pending_sells"],{})

    def test_sell_odd_lot_inside_exact_excess(self):
        self.assertEqual(sell_quantity(D("199.9"),250,100,100),150)
        self.assertEqual(sell_quantity(D("199.9"),250,200,1),0)
        self.assertEqual(sell_quantity(D("170"),170,200,1),170)
        self.data["targets"] = self.data["targets"][:1] + [
            {"signal_date":"2020-01-06","trade_date":"2020-01-07","weights":{"DEMO_A":"0.8775"}}]
        r=simulate(self.data)
        # Exact target is 1950: excess 50 is not a legal trim.
        self.assertFalse(any(x["side"]=="sell" for x in r["fills"]))

    def test_refill_only_uses_released_sale_cash(self):
        self.data["targets"] = self.data["targets"][:2]
        self.data["targets"][0]["weights"] = {"DEMO_A":"0.5"}
        b = next(x for x in self.data["bars"] if x["symbol"]=="DEMO_B" and x["date"]=="2020-01-03")
        b.update(open="10",close="10")
        r=simulate(self.data)
        self.assertEqual([(x["date"],x["side"],x["shares"]) for x in r["fills"]],
                         [("2020-01-02","buy",500),("2020-01-03","buy",500),
                          ("2020-01-07","sell",1000),("2020-01-07","buy",500)])
        self.assertEqual(r["fills"][-1]["buy_reason"],"after_delayed_sale")
        disabled=simulate(dict(self.data,execution={"refill_after_exit":False}))
        self.assertEqual(disabled["positions"],{"DEMO_B":500})

    def test_legacy_limit_open_assumption_is_optional(self):
        self.data["targets"] = self.data["targets"][:2]
        self.data["targets"][0]["weights"]={}
        b = next(x for x in self.data["bars"] if x["symbol"]=="DEMO_B" and x["date"]=="2020-01-03")
        b["low"]="10.50"
        legacy=simulate(self.data)
        self.assertEqual((legacy["fills"][0]["date"],legacy["fills"][0]["price"]),
                         ("2020-01-03",D("11")))
        self.assertEqual(simulate(dict(self.data,execution={"limit_up_buy":"block"}))["fills"],[])

    def test_dividend_tax_at_calendar_boundaries_fifo(self):
        self.assertEqual(dividend_tax_rate("2020-01-31","2020-02-29"),D("0.20"))
        self.assertEqual(dividend_tax_rate("2020-01-31","2020-03-01"),D("0.10"))
        self.assertEqual(dividend_tax_rate("2020-02-29","2021-02-28"),D("0.10"))
        self.assertEqual(dividend_tax_rate("2020-02-29","2021-03-01"),D("0"))
        tax, left = sell_lots([(100,"2018-01-01",D("30")),(100,"2020-11-20",D("30"))],150,"2020-12-11")
        self.assertEqual(tax,D("3"))
        self.assertEqual(left,[(50,"2020-11-20",D("15"))])

    def test_gross_event_tax_is_charged_on_sale_not_payment(self):
        a=self.data["actions"][0]
        a["gross_cash_per_old_share"]=a.pop("net_cash_per_old_share")
        r=simulate(self.data)
        self.assertEqual(r["nav"][2]["cash"],D("1000"))
        sale=next(x for x in r["fills"] if x["side"]=="sell")
        self.assertEqual(sale["dividend_tax"],D("200"))
        self.assertEqual(r["nav"][-1]["equity"],D("10100"))
        a["net_cash_per_old_share"]="1"
        with self.assertRaisesRegex(ValueError,"gross or net"):
            simulate(self.data)

    def test_public_cost_policy_dates_both_markets(self):
        costs=fee_settings()
        notional=D("100000")
        for symbol in ("600000.SH","000001.SZ"):
            self.assertEqual(trade_fees(costs,symbol,"2022-04-28","buy",notional)["transfer_fee"],D("2"))
            self.assertEqual(trade_fees(costs,symbol,"2022-04-29","buy",notional)["transfer_fee"],D("1"))
            self.assertEqual(trade_fees(costs,symbol,"2023-08-27","sell",notional)["stamp_duty"],D("100"))
            self.assertEqual(trade_fees(costs,symbol,"2023-08-28","sell",notional)["stamp_duty"],D("50"))
        self.assertEqual(trade_fees(costs,"600000.SH","2023-08-28","buy",D("1000")),
            {"commission":D("5"),"transfer_fee":D("0.01"),"stamp_duty":D(0),"slippage":D("0.50"),"total":D("5.51")})

    def test_commission_includes_transfer_fee(self):
        cfg=fee_settings({"commission_includes_transfer_fee":True,"slippage_bps":0})
        item=trade_fees(cfg,"000001.SZ","2023-08-28","buy",D("100000"))
        self.assertEqual(item["total"],D("8.60"))
        with self.assertRaisesRegex(ValueError,"both"):
            fee_settings({"commission_includes_transfer_fee":True,"transfer_bps":"1"})

    def test_open_price_does_not_move_with_cash_slippage(self):
        self.data["costs"]["slippage_bps"]="5"
        r=simulate(self.data)
        fill=r["fills"][0]
        self.assertEqual((fill["price"],fill["shares"],fill["slippage"],fill["fee"]),
                         (D("10"),900,D("4.50"),D("4.50")))
        self.assertEqual(r["nav"][0]["cash"],D("995.50"))

    def test_policy_does_not_guess_earlier_period_or_other_market(self):
        cfg=fee_settings()
        with self.assertRaisesRegex(ValueError,"2016"):
            trade_fees(cfg,"600000.SH","2015-08-01","sell",D("1000"))
        with self.assertRaisesRegex(ValueError,"explicit rate"):
            trade_fees(cfg,"DEMO","2023-08-28","buy",D("1000"))

    def test_fractional_split_requires_explicit_event(self):
        a=self.data["actions"][0]
        a["share_ratio"]="1.5005"
        with self.assertRaisesRegex(ValueError,"fractional entitlement.*DEMO_A.*2020-01-06"):
            simulate(self.data)

    def test_fractional_reported_shares_cash_and_tax_not_double_counted(self):
        a=self.data["actions"][0]
        a["share_ratio"]="1.5005"
        a["fractional_settlement"]={"method":"reported","source":"synthetic statement",
                                    "shares_after":1500,"cash_net":"2.50"}
        r=simulate(self.data)
        self.assertEqual(r["nav"][2]["cash"],D("1002.50"))
        self.assertEqual(r["fractional_settlements"][0]["theoretical_shares"],D("1500.5"))
        sale=next(f for f in r["fills"] if f["side"]=="sell")
        self.assertEqual((sale["shares"],sale["dividend_tax"]),(1500,D(0)))
        a["fractional_settlement"]["shares_after"]=1501
        with self.assertRaisesRegex(ValueError,"full extra share"):
            simulate(self.data)

    def test_fractional_scenario_floor_and_ceil_are_audited(self):
        a=self.data["actions"][0]
        a["share_ratio"]="1.5005"
        for method,n in (("floor_scenario",1500),("ceil_scenario",1501)):
            a["fractional_settlement"]={"method":method,"source":"explicit sensitivity"}
            r=simulate(self.data)
            row=r["fractional_settlements"][0]
            self.assertEqual((row["method"],row["shares_after"],row["cash_net"]),(method,n,D(0)))
        a["fractional_settlement"]["cash_net"]="1"
        with self.assertRaisesRegex(ValueError,"do not mix"):
            simulate(self.data)

    def test_fractional_reported_total_must_match_entitlement(self):
        a=self.data["actions"][0]
        a["share_ratio"]="1.5005"
        a["fractional_settlement"]={"method":"reported","source":"synthetic statement",
                                    "shares_after":1510,"cash_net":"0"}
        with self.assertRaisesRegex(ValueError,"invalid share"):
            simulate(self.data)

    def test_reported_prices_override_invalid_calculation_inputs(self):
        bar={"limit_up":"10.99","limit_down":"9.01","limit_rule":{"pct":"bad"}}
        self.assertEqual(resolve_limits(bar,"2020-01-02","DEMO"),
                         (D("10.99"),D("9.01"),None))

    def test_fallback_half_up_tick_and_low_price_floor(self):
        rule={"pct":"0.10","tick":"0.01","source":"synthetic rule"}
        u,d,receipt=resolve_limits({"pre_close":"10.05","limit_rule":rule},"2020-01-02","DEMO")
        self.assertEqual((u,d),(D("11.06"),D("9.05")))
        self.assertEqual(receipt["estimated"],["limit_up","limit_down"])
        u,d,_=resolve_limits({"pre_close":"0.04","limit_rule":rule},"2020-01-02","DEMO")
        self.assertEqual((u,d),(D("0.05"),D("0.03")))
        u,d,_=resolve_limits({"pre_close":"0.01","limit_rule":rule},"2020-01-02","DEMO")
        self.assertEqual((u,d),(D("0.02"),D("0.01")))

    def test_missing_one_side_keeps_reported_other_side(self):
        bar={"pre_close":"10","limit_up":"11.01","limit_down":None,
             "limit_rule":{"pct":"0.10","tick":"0.01","source":"synthetic rule"}}
        u,d,receipt=resolve_limits(bar,"2020-01-02","DEMO")
        self.assertEqual((u,d),(D("11.01"),D("9.00")))
        self.assertEqual(receipt["estimated"],["limit_down"])

    def test_unknown_null_is_not_an_unrestricted_session(self):
        bar={"limit_up":None,"limit_down":None}
        with self.assertRaisesRegex(ValueError,"2020-01-02"):
            resolve_limits(bar,"2020-01-02","DEMO")
        bar["limit_status"]="unrestricted"
        self.assertEqual(resolve_limits(bar,"2020-01-02","DEMO"),(None,None,None))
        bar["limit_up"]="11"
        with self.assertRaisesRegex(ValueError,"conflicts"):
            resolve_limits(bar,"2020-01-02","DEMO")

    def test_reported_and_fallback_produce_same_execution(self):
        reported=deepcopy(self.data)
        b=next(b for b in reported["bars"] if (b["date"],b["symbol"])==("2020-01-03","DEMO_B"))
        b.pop("limit_rule",None)
        b.update(limit_up="11",limit_down="9")
        actual=simulate(self.data)
        expected=simulate(reported)
        self.assertEqual(len(actual["limit_fallbacks"]),1)
        self.assertEqual(expected["limit_fallbacks"],[])
        for key in ("fills","nav","unfilled","positions","metrics"):
            self.assertEqual(actual[key],expected[key])

    def test_fallback_conflict_with_raw_open_still_fails(self):
        b=next(b for b in self.data["bars"] if (b["date"],b["symbol"])==("2020-01-03","DEMO_B"))
        b["open"]="11.01"
        with self.assertRaisesRegex(ValueError,"outside supplied price limits.*2020-01-03"):
            simulate(self.data)
