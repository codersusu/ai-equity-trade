"""Audit the published results. Python standard library only, no network.

Default mode checks the accounting identities and the reported decision,
including Holm's adjustment. It cannot certify raw prices or actual fills.
See crossaudit.py to reproduce the ETF path from the retail recording.
"""
from collections import Counter, defaultdict
from csv import DictReader
from hashlib import sha256
from math import isclose, prod, sqrt
from pathlib import Path
from statistics import fmean, median, stdev

DIRECTORY = Path(__file__).resolve().parent / "results"
PREVIEW = "6ef0b85820e22c24e789dec1fcae3558a29ff1dc73fde6037c0e8a5a9def7ffe"
REGISTERED = ({"A."+x for x in "FGHRV"} | {"B.S", "B.L"} |
              {f"B.{x}.{s}" for x in "GH" for s in ("IWM", "QQQ", "SPY")} |
              {"C."+x for x in "XYZ"} |
              {f"D.{x}.{s}" for x in "UD" for s in
               ("SPY", "IWM", "QQQ", "1321.T", "2800.HK", "STW.AX", "ISF.L", "XIU.TO", "EXS1.DE")})


def read(name):
    with (DIRECTORY / (name+".csv")).open(encoding="utf-8", newline="") as f:
        return list(DictReader(f))


def check(ok, *message):
    if not ok:
        raise ValueError(message)


def close(x, y, *context):
    check(isclose(float(x), float(y), abs_tol=2e-7, rel_tol=2e-7), *context, x, y)


def indexed(rows, *keys):
    result = {}
    for row in rows:
        k = tuple(row[key] for key in keys)
        k = k[0] if len(k) == 1 else k
        check(k not in result, "duplicate", k)
        result[k] = row
    return result


def total(r):
    return 100 * (prod(1+y for y in r) - 1)


def metrics(r):
    wealth, peak, dd = 1., 1., 0.
    for y in r:
        wealth *= 1+y
        peak = max(peak, wealth)
        dd = min(dd, wealth / peak - 1)
    return dict(total_pct=(wealth-1)*100, cagr_pct=100*(wealth**(252/len(r))-1),
                days=len(r), mean_day_bp=1e4*fmean(r), max_dd_pct=dd*100,
                sharpe=fmean(r)*sqrt(252)/stdev(r) if stdev(r) else None,
                best_day_pct=max(r)*100, worst_day_pct=min(r)*100)


def verify():
    # Ignore line ending conversions on different Git clients.
    lines = (DIRECTORY / "periods.csv").read_text(encoding="utf-8").splitlines()
    preview = "".join(s+"\n" for s in lines if s.split(",")[1] != "holdout")
    check(sha256(preview.encode()).hexdigest() == PREVIEW, "pre-test digest")
    summary = indexed(read("holdout"), "rule")
    stages = indexed(read("periods"), "rule", "period")
    scenarios = indexed(read("stress"), "rule", "scenario")
    years = indexed(read("years"), "rule", "period", "year")
    ci = indexed(read("uncertainty"), "rule", "block")
    cost = indexed(read("costs"), "rule")
    check(set(summary) == REGISTERED and len(summary) == 34 and len(stages) == 102, "coverage")
    daily, orders = defaultdict(list), defaultdict(list)
    for row in read("daily"):
        daily[row["rule"]].append(row)
    for row in read("orders"):
        orders[row["rule"], row["date"]].append(row)
    check(set(daily) == REGISTERED, "daily coverage")
    misses = Counter(row["rule"] for row in read("missed"))
    max_p, n_orders, passed = 0., 0, []
    for rank, (name, h) in enumerate(sorted(summary.items(), key=lambda item: float(item[1]["p"]))):
        max_p = min(1., max(max_p, float(h["p"]) * (len(summary)-rank)))
        close(max_p, h["holm_p"], name, "Holm")
        for field in ("low_bp", "high_bp", "p"):
            close(h[field], ci[name, "20"][field], name, field)
        for scenario in ("stress", "frictionless", "late", "stress_late", "price_only",
                         "no_commission", "10k", "half_size", "then_settlement", "outage_5pct",
                         "5s", "300s"):
            if h[scenario+"_pct"]:
                close(h[scenario+"_pct"], scenarios[name, scenario]["total_pct"], name, scenario)
        valid = stages[name, "validation"]
        close(h["validation_pct"], valid["total_pct"], name, "validation")
        rows = daily[name]
        r = [float(z["ret"]) for z in rows]
        dates = [z["date"] for z in rows]
        check(dates == sorted(set(dates)), name, "date order")
        s = stages[name, "holdout"]
        check((dates[0], dates[-1]) == (s["first"], s["last"]), name, "dates")
        for label in ("trades", "active", "signals", "unresolved", "missed", "net_bp",
                      "gross_bp", "win_pct", "mean_exposure_pct"):
            close(h[label], s[label], name, label)
            close(h[label], scenarios[name, "base"][label], name, label)
        for label, value in metrics(r).items():
            for record in (h, s, scenarios[name, "base"]):
                close(record[label], value, name, label)
        close(h["mean_exposure_pct"], 100*fmean(float(z["exposure"]) for z in rows), name)
        close(h["active"], sum(int(z["fills"])>0 for z in rows), name, "active")
        close(h["signals"], sum(int(z["orders"]) for z in rows), name, "signals")
        close(h["trades"], sum(int(z["fills"]) for z in rows), name, "fills")
        close(h["missed"], misses[name], name, "misses")
        close(h["signals"], int(h["trades"])+misses[name], name, "orders")
        by_year = defaultdict(list)
        fills = []
        for z, x in zip(rows, r, strict=True):
            day = z["date"]
            by_year[day[:4]].append(x)
            check(0 <= int(z["fills"]) <= int(z["orders"]) <= (3 if name[0] == "C" else 1),
                  name, day, "quantity")
            check(0 <= float(z["exposure"]) <= 1, name, day, "exposure")
            if int(z["fills"]) == 0:
                check(x == float(z["exposure"]) == 0, name, day, "inactive")
            if name[0] == "D":
                continue
            t = orders.pop((name, day), [])
            check(len(t) == int(z["fills"]) == len(set(a["symbol"] for a in t)), name, day)
            close(x, sum(float(a["contribution"]) for a in t), name, day, "contribution")
            for a in t:
                check(0 < int(a["qty"]) and
                      60*int(a["decision_min"]) < int(a["entry_sec"]) < int(a["exit_sec"]) <= 23400,
                      name, day, "timing")
                check(float(a["net_bp"]) < float(a["gross_bp"]), name, day, "costs")
            fills.extend(t)
        if name[0] != "D":
            n_orders += len(fills)
            close(h["unresolved"], sum(int(z["outage"]) for z in fills), name)
            close(h["win_pct"], 100*fmean(float(z["net_bp"]) > 0 for z in fills), name)
            for label in ("gross_bp", "net_bp"):
                close(h[label], fmean(float(z[label]) for z in fills), name, label)
            close(300*total(r), cost[name]["net_total_usd"], name, "net dollars")
            c = cost[name]
            fee = sum(float(c[k+"_bp"]) for k in ("commission","regulatory","spread","slip","outage_cost"))
            check(abs(float(c["gross_bp"])-fee-float(c["pnl_bp"])) < 2e-5, name, "cost bridge")
        for y, part in by_year.items():
            for k, v in metrics(part).items():
                a = years[name, "holdout", y][k]
                if v is not None:
                    close(a, v, name, y, k)
                else:
                    check(a == "", name, y, k)
        best = max(by_year, key=lambda y: total(by_year[y]))
        check(h["best_year"] == best, name, "best year")
        if len(by_year)>1:
            close(h["ex_best_year_pct"], total(x for y, p in by_year.items() if y != best for x in p), name)
        close(h["ex_top_day_pct"], total(sorted(r)[:-1]), name, "drop one")
        close(h["ex_top5_pct"], total(sorted(r)[:-5]), name, "drop five")
        required = dict(in_scope=name[0] in "AB", validation=float(valid["total_pct"]) > 0,
                        activity=int(h["active"])>=100, annual=float(h["cagr_pct"])>=3,
                        sharpe=float(h["sharpe"])>=1, family=max_p<.05,
                        cost=float(h["stress_pct"])>0, delay=float(h["late_pct"] or 0)>0,
                        top_days=float(h["ex_top5_pct"])>0,
                        top_year=float(h["ex_best_year_pct"] or 0)>0,
                        exit_known=int(h["unresolved"])==0)
        failed = ",".join(k for k, yes in required.items() if not yes)
        check(failed == h["failed"] and h["advance"] == str(not failed), name, "decision")
        if not failed:
            passed.append(name)
    check(not orders, "unreconciled orders")
    print("Preliminary digest matches. Reconciled", len(summary), "holdouts,",
          sum(map(len, daily.values())), "rule-days and", n_orders, "US round trips.")
    print("Frictionless positive", sum(float(h["frictionless_pct"])>0 for h in summary.values()),
          "base positive", sum(float(h["total_pct"])>0 for h in summary.values()),
          "eligible", passed)


def series(rows, h, tag, field="ret"):
    days = [z["date"] for z in rows]
    check(days == sorted(set(days)), tag, "duplicate or out-of-order date")
    r = [float(z[field]) for z in rows]
    for k, value in metrics(r).items():
        if value is not None:
            close(h[k], value, tag, k)
    if "ex_top5_pct" in h:
        close(h["ex_top5_pct"], total(sorted(r)[:-5]), tag)
    if "ex_best_year_pct" in h:
        years = defaultdict(list)
        for day, y in zip(days,r, strict=True):
            years[day[:4]].append(y)
        best = max(years, key=lambda a: total(years[a]))
        check(h["best_year"] == best, tag)
        close(h["ex_best_year_pct"], total(y for year,g in years.items() if year!=best for y in g), tag)
    return r


def holm_family(rows, column, n):
    check(len(rows)==n, "family size", column)
    floor=0.
    for i,z in enumerate(sorted(rows,key=lambda a:float(a["p"]))):
        floor=max(floor,min(1.,(n-i)*float(z["p"])))
        close(floor,z[column],column)


def capacity(rule,folder=""):
    data = read(folder+rule+"_participation_daily")
    summary = indexed(read(folder+rule+"_participation"),"pricing")
    check(set(summary)=={"ohlc4","adverse"},rule,"participation")
    for mode,h in summary.items():
        rows = [z for z in data if z["pricing"]==mode]
        r = series(rows,h,(rule,mode))
        equity = 30000.
        for x,z in zip(r,rows, strict=True):
            close(x*equity,z["pnl"],rule,mode,z["date"])
            equity += float(z["pnl"])
        close(equity-30000,h["net_usd"],rule,mode)
        close(sum(int(z["fills"]) for z in rows),h["trades"],rule,mode)
        close(int(h["trades"])+int(h["zero_buys"]),h["requested_orders"],rule,mode)
        close(float(h["best_symbol_usd"])+float(h["other_symbols_usd"]),h["net_usd"],rule,mode)


def retail():
    venues=read("execution_605_venues")
    totals=indexed(read("execution_605"),"Symbol","OrderSize","type")
    cells=defaultdict(list)
    for row in venues:
        cells[row["Symbol"],row["OrderSize"],row["type"]].append(row)
    check(len(cells)==48,"Rule 605 venue coverage")
    for k,rows in cells.items():
        for col in ("orders","shares","executed_shares"):
            close(sum(float(z[col]) for z in rows),totals[k][col],k,col)
        for col in ("effective_bp","approx_quoted_bp","approx_effective_bp"):
            usable=[z for z in rows if z[col] and float(z["executed_shares"])>0]
            if not usable:
                check(not totals[k][col],k,col)
                continue
            avg=sum(float(z[col])*float(z["executed_shares"]) for z in usable)
            avg/=sum(float(z["executed_shares"]) for z in usable)
            check(abs(float(totals[k][col])-avg)<1.1e-6,k,col)
    t=indexed(read("opportunity"),"scenario","case")
    h=indexed(read("holdout"),"rule")["B.S"]
    for (name,case),z in t.items():
        cap, net=float(z["capital"]), float(z["net_usd"])
        close(100*net/cap,z["net_pct"],name,case)
        close(net-99*int(z["months"]),z["less_data_usd"],name,case)
        close(net-float(z["cash_proxy_usd"]),z["no_interest_vs_cash_usd"],name,case)
        if case=="all":
            close(z["net_pct"],h["total_pct" if name=="base" else name+"_pct"],name)
    capacity("C.X")
    print("Reconciled ETF execution aggregates, cash comparisons and C.X capacity.")


def hourly():
    records = indexed(read("hourly_audit"), "symbol", "date")
    summary = indexed(read("holdout"), "rule")
    quality = indexed([x for x in read("world_quality") if x["period"] == "holdout"], "symbol")
    paths = defaultdict(list)
    for z in read("daily"):
        if z["rule"].startswith("D."):
            paths[z["rule"]].append(z)
    check(len(paths) == 18 and len(quality) == 9, "hourly universe")
    check(set(records) == {(key[4:], row["date"]) for key,g in paths.items() for row in g},
          "hourly coverage")
    for rule, rows in paths.items():
        name = rule[4:]
        h = summary[rule]
        c = float(quality[name]["cost_bp"]) / 1e4
        free, stress, accident, relaxed = [], [], [], []
        unknown = 0
        for row in rows:
            key = name, row["date"]
            a = records[key]
            active = a["trigger"] == rule
            check(a["trigger"] in {"D.U."+name, "D.D."+name, "flat", "partial", "absent"},
                  rule, key)
            if a["trigger"].startswith("D."):
                check(a["signal_bar"] in ("ok", "no_volume"), key)
                for prefix, states in [("", {"ok"}), ("price_only_", {"ok", "no_volume"})]:
                    target = ("unfilled" if a["entry_bar"] not in states else
                              "unresolved" if a["exit_bar"] not in states else "complete")
                    check(a[prefix+"status"] == target, rule, key)
            else:
                check(a["status"] == a["price_only_status"] == "none", key)
            filled = active and a["status"] in ("complete", "unresolved")
            outage = active and a["status"] == "unresolved"
            close(active, row["orders"], rule, key)
            close(filled, row["fills"], rule, key)
            close(filled, row["exposure"], rule, key)
            ret = float(row["ret"])
            alt = float(a["price_only_ret"]) if active else 0.
            if outage:
                close(ret, -c, rule, key)
                unknown += 1
            if a["status"] == a["price_only_status"]:
                close(alt, ret, rule, key)
            free.append(ret + c*filled)
            stress.append(ret - c*filled)
            accident.append(ret - .05*outage)
            relaxed.append(alt)
        close(unknown, h["unresolved"], rule)
        for label, returns in [("frictionless", free), ("stress", stress),
                               ("outage_5pct", accident), ("price_only", relaxed)]:
            close(total(returns), h[label+"_pct"], rule, label)
    print("Reconciled", len(records), "hourly instrument-days and 18 sets of volume and cost scenarios.")


def international():
    p=DIRECTORY/"linkage"/"periods.csv"
    header,*body=p.read_text(encoding="utf-8").splitlines()
    ix=header.split(",").index("stage")
    preview=[header]+[s for s in body if s.split(",")[ix]!="holdout"]
    check(len(preview)==21 and sha256(("\n".join(preview)+"\n").encode()).hexdigest()==
          "d214466d7f5f80840d7a7fe599220d9f2b53cdc3e013aaf8d56fcda8d637697b","spillover preview")
    days=defaultdict(list)
    for z in read("linkage/daily"):
        days[z["rule"]].append(z)
    summary=indexed(read("linkage/summary"),"rule")
    holm_family(summary.values(),"holm_10_p",10)
    check(set(days)==set(summary),"linkage coverage")
    for symbol in ("1321.T","EXS1.DE","ISF.L","2800.HK","STW.AX"):
        events = read("linkage/clock_"+symbol)
        indexed(events,"us_day")
        local=indexed(events,"local_day")
        for a in events:
            check(60<=int(a["lead_minutes"])<=5760 and
                  1<=int(a["minutes_after_ny_open"])<=384 and a["us_day"]<a["local_day"],
                  symbol,"invalid timestamp",a)
        for direction in "UD":
            key="L."+direction+"."+symbol
            h,rows=summary[key],days[key]
            r=series(rows,h,key)
            ordered={d for d,a in local.items() if a["direction"]==direction}
            check({z["date"] for z in rows if int(z["orders"])}==ordered,key,"clock")
            close(len(ordered),h["signals"],key)
            c=float(h["cost_bp"])/1e4
            close(total(x+c*int(z["orders"]) for x,z in zip(r,rows, strict=True)),h["free_pct"],key)
            close(total(x-c*int(z["orders"]) for x,z in zip(r,rows, strict=True)),h["stress_pct"],key)
            close(total(x-.05*int(z["unresolved"]) for x,z in zip(r,rows, strict=True)),h["outage_5pct_pct"],key)
            for x,z in zip(r,rows, strict=True):
                expected=int(z["date"] in ordered and local[z["date"]]["valid"]=="False")
                close(z["unresolved"],expected,key,z["date"])
                if not int(z["orders"]):
                    check(x==0,key,z["date"])
                if expected:
                    close(x,-c,key,z["date"])
    jp=defaultdict(list)
    for z in read("japan/daily"):
        jp[z["symbol"]].append(z)
    j=indexed([z for z in read("japan/summary") if z["stage"]=="holdout"],"symbol","scenario")
    cost=indexed(read("japan/costs"),"symbol")
    months=read("japan/monthly")
    indexed(months,"ticker","month")
    check(len(j)==15 and len(jp)==3 and len(months)==93,"Japan coverage")
    ref=days["L.D.1321.T"]
    holm_family([j[s,"domestic"] for s in jp],"holm_3_p",3)
    for s,rows in jp.items():
        observed=[float(z["roundtrip_10m_bp"]) for z in months if z["ticker"]==s]
        check(len(observed)==31,s)
        close(median(observed),cost[s]["median_roundtrip_10m_bp"],s)
        check([(z["date"],z["active"]) for z in rows]==[(z["date"],z["orders"]) for z in ref],
              s,"shock date mismatch")
        for tag,fee in [("gross",0),("domestic",5),("double",10),("offshore",22),
                        ("jpx_reference",median(observed))]:
            h=j[s,tag]
            close(h["cost_bp"],fee,s,tag)
            zpath=[dict(z,ret=float(z["ret"])+(5-fee)*int(z["active"])/1e4) for z in rows]
            r=series(zpath,h,(s,tag))
            if s=="1321.T" and tag=="offshore":
                for x,y in zip(r,ref, strict=True):
                    close(x,y["ret"],s,tag)
    print("Reconciled 10 clock-aligned paths and all 15 Japanese fee scenarios.")


def overlap():
    paths=defaultdict(list)
    for z in read("overlap/daily"):
        paths[z["signal"],z["fill"]].append(z)
    picks=indexed(read("overlap/selection"),"date")
    summary=indexed(read("overlap/summary"),"signal","fill")
    check(set(paths)==set(summary)=={(s,f) for s in "CM" for f in "CM"},"tape matrix")
    for key,rows in paths.items():
        h=summary[key]
        series(rows,h,key)
        close(sum(int(z["fills"]) for z in rows),h["trades"],key)
        close(sum(int(z["orders"]) for z in rows),h["signals"],key)
        close(int(h["signals"])-int(h["trades"]),h["missed"],key)
        check({z["date"] for z in rows}==set(picks),key,"dates")
        for z in rows:
            a=picks[z["date"]]
            close(z["orders"],a[key[0]+"_n"],key,z["date"])
            c,m=([x for x in a[k].split("|") if x] for k in "CM")
            for u,source in ((c,"C"),(m,"M")):
                check(len(u)==int(a[source+"_n"])==len(set(u))<=3,key,z["date"])
            close(a["intersection"],len(set(c)&set(m)),key)
            close(a["union"],len(set(c)|set(m)),key)
            check((a["identical_set"]=="True")==bool(c and set(c)==set(m)),key)
            check((a["identical_rank"]=="True")==bool(c and c==m),key)
    for z in read("overlap/matched"):
        check(z["symbol"] in picks[z["date"]][z["signal"]].split("|"),z)
    feed=read("overlap/quality")
    check(len(indexed(feed,"symbol"))==68,"source comparison coverage")
    for z in feed:
        check(0<=int(z["matched"])<=min(int(z["C_minutes"]),int(z["M_minutes"]))
              <=int(z["expected"]),z)
    print("Reconciled the four same-quarter signal and execution paths.")


def identity():
    stats = indexed(read("identity/summary"), "date")
    rows = read("identity/issues")
    check(sorted(stats) == ["2015-09-30","2016-09-30","2017-09-29","2018-09-28","2019-09-30"],
          "reporting dates")
    check({z["date"] for z in rows} == set(stats), "identity coverage")
    for d, h in stats.items():
        items = [z for z in rows if z["date"] == d]
        members = indexed([x for x in items if x["symbol"]], "symbol")
        holdings = indexed([x for x in items if x["line"]], "line")
        groups = Counter(z["method"] for z in items)
        check(h["stated_value_reconciled"] == "True", d, "statement")
        check(sorted(int(k) for k in holdings) == list(range(1, len(holdings)+1)), d, "lines")
        close(len(members), h["members"], d)
        close(len(holdings), h["holdings"], d)
        for status in ("manual", "filing_only", "index_only"):
            close(groups[status], h[status], d, status)
        common = [z for z in items if z["line"] and z["symbol"]]
        close(len(common), h["pairs"], d)
        seen = [x for x in common if x["observed"] == "1"]
        close(len(seen), h["observed"], d)
        close(sum(int(z["last_minute"]) == 389 for z in seen), h["at_1559"], d)
        diffs = sorted(abs(float(x["difference_bp"])) for x in seen)
        close(median(diffs), h["median_abs_bp"], d)
        index = (len(diffs)-1)*.95
        lo = int(index)
        close(diffs[lo]+(index-lo)*(diffs[lo+1]-diffs[lo]), h["p95_abs_bp"], d)
        close(max(diffs), h["max_abs_bp"], d)
        close(sum(x > 100 for x in diffs), h["above_1pct"], d)
    print("Reconciled the five annual holdings and historical price comparison tables.")


def transfer():
    pool=defaultdict(list)
    for row in read("transfer/daily"):
        pool[row["rule"]].append(row)
    summary=indexed(read("transfer/summary"),"rule")
    submitted={"T.S","T.X","T.Y","T.Z","T.G.QQQ","T.H.QQQ","T.G.IWM","T.H.IWM"}
    check(set(pool)==set(summary)==submitted,"early transfer coverage")
    holm_family(summary.values(),"holm_8_p",8)
    years=indexed(read("transfer/years"),"rule","year")
    fees=indexed(read("transfer/costs"),"rule")
    scenarios=indexed(read("transfer/stress"),"rule","scenario")
    t=defaultdict(list)
    for a in read("transfer/orders"):
        t[a["rule"],a["date"]].append(a)
    for rule,rows in pool.items():
        h=summary[rule]
        r=series(rows,h,rule)
        check(rows[0]["date"]=="2015-01-02" and rows[-1]["date"]=="2019-12-31",rule)
        for k in ("stress","stress_late","frictionless","then_settlement","half_size","10k","late"):
            close(h[k+"_pct"],scenarios[rule,k]["total_pct"],rule,k)
        close(300*total(r),fees[rule]["net_total_usd"],rule)
        annual=defaultdict(list)
        count=unknown=0
        for z,x in zip(rows,r, strict=True):
            d=z["date"]
            annual[d[:4]].append(x)
            orders=t.pop((rule,d),[])
            check(int(z["fills"])==len(orders)==len({a["symbol"] for a in orders}),rule,d)
            close(x,sum(float(a["contribution"]) for a in orders),rule,d)
            count+=len(orders)
            check(0<=len(orders)<=int(z["orders"])<=(3 if rule in {"T.X","T.Y","T.Z"} else 1),rule,d)
            check(0<=float(z["exposure"])<=1,rule,d)
            for a in orders:
                unknown+=int(a["outage"])
                check(0<60*int(a["decision_min"])<int(a["entry_sec"])<int(a["exit_sec"])<=23400
                      and int(a["qty"])>0 and float(a["net_bp"])<float(a["gross_bp"]),rule,d)
        close(h["trades"],count,rule)
        close(h["unresolved"],unknown,rule)
        close(h["signals"],sum(int(z["orders"]) for z in rows),rule)
        for y,vals in annual.items():
            close(years[rule,y]["total_pct"],total(vals),rule,y)
    check(not t,"unreconciled transfer orders")
    capacity("T.X","transfer/")
    members=indexed(read("transfer/members"),"symbol")
    months=indexed(read("transfer/coverage"),"month")
    check(len(members)==660 and len(months)==61,"historical coverage")
    for label,field in [("member_days","member_days"),("observed_days","observed_member_days")]:
        close(sum(int(a[label]) for a in members.values()),sum(int(a[field]) for a in months.values()),label)
    timing=indexed(read("transfer/cycle_summary"),"source")
    cases=read("transfer/cycle_daily")
    check(set(timing)=={"SPY","QQQ","IWM","A.SPY"},"early turnover")
    holm_family([z for k,z in timing.items() if k!="A.SPY"],"holm_3_p",3)
    for k,h in timing.items():
        series([z for z in cases if z["source"]==k],h,k)
    print("Reconciled 8 early transfers, orders, member counts, T.X capacity and calendar checks.")


def cycle():
    p=DIRECTORY/"cycle"/"periods.csv"
    lines=p.read_text(encoding="utf-8").splitlines()
    preview=[s for s in lines if s.split(",")[1]!="holdout"]
    check(len(preview)==17 and sha256(("\n".join(preview)+"\n").encode()).hexdigest()==
          "eefd7b63f2f8d31e8f3eb9890f63088422b350be489c22a5c7c5b829733a12ab","cycle preview")
    daily=defaultdict(list)
    for z in read("cycle/daily"):
        daily[z["rule"]].append(z)
    orders=indexed(read("cycle/orders"),"rule","date")
    summary=indexed(read("cycle/summary"),"rule")
    holm_family(summary.values(),"holm_4_p",4)
    for name,h in summary.items():
        rows=daily[name]
        r=series(rows,h,name)
        for z,y in zip(rows,r, strict=True):
            if int(z["fills"]):
                a=orders.pop((name,z["date"]))
                check(z["scheduled"]==z["full"]=="1",name,z["date"])
                delay=0 if name.startswith("M.A") else 15
                check(300+delay<=int(a["entry_sec"])<23100 and 23100+delay<=int(a["exit_sec"])<=23400,
                      name,z["date"],"cycle timing")
                close(y,a["contribution"],name,z["date"])
            else:
                check(y==0,name,z["date"])
        close(h["scheduled"],sum(int(z["scheduled"]) for z in rows),name)
        close(h["trades"],sum(int(z["fills"]) for z in rows),name)
    check(not orders,"cycle orders")
    long=indexed(read("cycle/monthly_summary"),"symbol","sample")
    months=read("cycle/monthly")
    indexed(months,"symbol","month")
    for s in ("SPY","QQQ","IWM"):
        rates=[]
        for z in months:
            if z["symbol"]==s:
                y=float(z["turn_bp"])-float(z["other_bp"])
                close(y,z["diff_bp"],s,z["month"])
                rates.append(y)
        close(len(rates),long[s,"long"]["retained"],s)
        close(fmean(rates),long[s,"long"]["mean_diff_bp"],s)
    paths=read("cycle/control_daily")
    published={z["date"]:z for z in read("daily") if z["rule"]=="B.S"}
    check(len(paths)==len(published),"B.S controls")
    for z in paths:
        close(z["winner"],published[z["date"]]["ret"],z["date"])
        check(int(z["positive"])<=int(z["eligible"]),"invalid signal set")
    for h in read("cycle/control_summary"):
        series(paths,h,h["strategy"],field=h["strategy"])
        close(h["without_Apr9_pct"],total(float(z[h["strategy"]]) for z in paths
                                          if z["date"]!="2025-04-09"),h["strategy"])
    for z in read("cycle/control_pairs"):
        vals=[float(row[z["first"]])-float(z["scale"])*float(row[z["second"]])
              if z["case"]=="all" or row["date"]!="2025-04-09" else 0. for row in paths]
        close(fmean(vals)*1e4,z["mean_day_delta_bp"],z["comparison"],z["case"])
    print("Reconciled the four calendar paths, 239 paired months and B.S controls.")


def quotes():
    coverage=indexed(read("quotes/coverage"),"symbol")
    measures=indexed(read("quotes/windows"),"symbol","window")
    slots=indexed(read("quotes/clock"),"symbol","date","slot")
    check(set(coverage)=={"IVE","WDC"} and len(measures)==10,"quote sample coverage")
    for s,h in coverage.items():
        all_day=measures[s,"all"]
        close(int(h["all_rows"])-int(h["short_rows"]),all_day["prints"],s)
        for field in ("prints","usable","crossed","locked","observed_minutes"):
            close(sum(int(z[field]) for (symbol,window),z in measures.items()
                      if s==symbol and window!="all"),all_day[field],s,field)
    pairs=defaultdict(list)
    for z in read("quotes/paired"):
        s,d=z["symbol"],z["date"]
        x,y=slots[s,d,z["first"]],slots[s,d,z["last"]]
        close(.5*(float(x["spread_bp"])+float(y["spread_bp"])),z["two_half_spreads_bp"],s,d)
        close(x["wait_s"],z["buy_wait_s"],s,d)
        close(y["wait_s"],z["sell_wait_s"],s,d)
        pairs[s,z["first"],z["last"]].append(z)
    for key,h in indexed(read("quotes/cost"),"symbol","first","last").items():
        rows=pairs[key]
        close(h["observed"],len(rows),key)
        close(h["within12_both"],sum(max(int(z["buy_wait_s"]),int(z["sell_wait_s"]))<=12
                                     for z in rows),key)
        close(h["median_half_spreads_bp"],median(float(z["two_half_spreads_bp"]) for z in rows),key)
    check(len(pairs)==8,"quote slot coverage")
    print("Reconciled quote timing, coverage, half-spreads and instrument totals.")


def world_cycle():
    days=defaultdict(list)
    for z in read("world_cycle/daily"):
        days[z["symbol"]].append(z)
    summary=indexed(read("world_cycle/summary"),"symbol")
    check(set(days)==set(summary),"cross-market coverage")
    holm_family(summary.values(),"holm_9_p",9)
    us=indexed([z for z in read("cycle/long_history") if z["sample"]=="recent"
                and z["window"]=="turn"],"symbol")
    for s,h in summary.items():
        rows=days[s]
        r=series(rows,h,s)
        cost=float(h["cost_bp"])/1e4
        close(sum(int(z["order"]) for z in rows),h["orders"],s)
        close(sum(int(z["unknown"]) for z in rows),h["unresolved"],s)
        for label,fee in (("low_fee_pct",.0005),("gross_pct",0.),("stress_pct",2*cost)):
            close(total(x+(cost-fee)*int(z["order"]) for x,z in zip(r,rows, strict=True)),h[label],s,label)
        close(total(x-.05*int(z["unknown"]) for x,z in zip(r,rows, strict=True)),h["outage_5pct_pct"],s)
        for z in rows:
            if z["unknown"]=="1":
                close(z["ret"],-cost,s,z["date"])
            if z["order"]=="0":
                close(z["ret"],0,s,z["date"])
        if s in us:
            close(h["total_pct"],us[s]["proxy_3bp_total_pct"],s)
    print("Reconciled nine local turn-of-the-month paths, costs and missing auctions.")


def stability():
    daily=defaultdict(list)
    for z in read("stability/daily"):
        daily[z["rule"],z["variant"]].append(z)
    summary=indexed(read("stability/summary"),"rule","variant")
    check(set(daily)==set(summary),"perturbation coverage")
    check(Counter(a for a,b in summary)=={"B.S":9,"C.X":7,"M.B.QQQ":5},"fixed counts")
    baselines=defaultdict(list)
    for z in read("daily")+read("cycle/daily"):
        if z["rule"] in ("B.S","C.X","M.B.QQQ"):
            baselines[z["rule"]].append(z)
    for k,h in summary.items():
        rows=daily[k]
        series(rows,h,k)
        close(total(float(z["stress"]) for z in rows),h["stress_pct"],k)
        close(total(float(z["accident"]) for z in rows),h["outage_5pct_pct"],k)
        close(100*int(h["intersection"])/int(h["union"]),h["same_pct"],k)
        close(sum(int(z["orders"]) for z in rows),h["signals"],k)
        close(sum(int(z["fills"]) for z in rows),h["trades"],k)
        if k[1]=="original":
            ref=baselines[k[0]]
            check([z["date"] for z in rows]==[z["date"] for z in ref],k)
            for x,y in zip(rows,ref, strict=True):
                close(x["ret"],y["ret"],k,x["date"])
                check(x["orders"]==y["orders"] and x["fills"]==y["fills"],k,x["date"])
    print("Reconciled three original ledgers and 18 one-at-a-time variations.")


def growth():
    """Separate economic precision from the historical advancement screen."""
    eligible={r["rule"]:r for r in read("holdout") if r["rule"].startswith(("A.","B."))}
    summary=indexed(read("precision/summary"),"rule")
    intervals=indexed(read("precision/bounds"),"rule","block")
    mc=indexed(read("precision/mc"),"rule","block")
    check(set(summary)==set(eligible) and len(eligible)==13,"growth family")
    expected={(name,str(n)) for name in eligible for n in (5,20,60)}
    check(set(intervals)==set(mc)==expected,"growth coverage")
    for name,row in summary.items():
        close(row["cagr_pct"],eligible[name]["cagr_pct"],name)
        close(row["target_pct"],3,name)
        tops=[]
        for n in ("5","20","60"):
            h,t=intervals[name,n],mc[name,n]
            check(int(h["replications"])==200000 and h["days"]==eligible[name]["days"],name,n)
            check(t["rank_low"]=="261" and t["rank_high"]=="329",name,n,"order statistics")
            close(h["alpha"],.05/34,name)
            close(h["cagr_pct"],row["cagr_pct"],name)
            for method in ("basic","percentile"):
                v=float(h[method+"_upper_pct"])
                check(float(t[method+"_mc_low_pct"])<=v<=float(t[method+"_mc_high_pct"]),name,n,method)
                tops.append(v)
            close(max(tops[-2:]),h["higher_upper_pct"],name,n)
            if n=="20":
                close(h["low_pct"],row["low_20_pct"],name)
                close(h["high_pct"],row["high_20_pct"],name)
        close(row["largest_upper_pct"],max(tops),name)
        check(row["all_six_below"]==str(max(tops)<3),name)
    print("Reconciled the 13 growth estimates and 39 pairs of upper endpoints.")


def prints():
    """Rebuild the order universe and match counts from the published audit."""
    keys=("rule","date","symbol")
    def key(r):
        return tuple(r[k] for k in keys)
    flags={(r["date"],r["symbol"]) for r in read("transfer/flags") if r["rule"]=="T.X"}
    requested=[r for r in read("orders") if r["rule"] in {"B.S","C.X"}]
    requested.extend(dict(r,symbol="QQQ") for r in read("cycle/orders") if r["rule"]=="M.B.QQQ")
    requested.extend(r for r in read("transfer/orders")
                     if r["rule"]=="T.X" and (r["date"],r["symbol"]) in flags)
    model=indexed(requested,*keys)
    observed=read("prints/events")
    report=indexed(observed,*keys)
    check(set(model)==set(report) and len(report)==529,"TRF orders")
    groups=defaultdict(list)
    months=defaultdict(set)
    counts=Counter()
    for r in observed:
        k=key(r)
        for col in ("qty","entry_sec","exit_sec","gross_bp"):
            close(r[col],model[k][col],col,k)
        ok=r["date"]<"2026-12-01"
        check(r["available"]==str(int(ok)),k,"publication lag")
        if ok:
            m=r["date"][:7].replace("-","")
            months[m].add((r["date"],r["symbol"]))
            counts[m]+=1
        groups[r["rule"]].append(r)
        for offset in ("early","same","late"):
            lags=[r[f"{offset}_{leg}_lag"] for leg in ("entry","exit")]
            check(all(t=="" or (ok and 0<=int(t)<60) for t in lags),k,offset,"timing")
            check(bool(r[offset+"_delta_bp"])==all(z!="" for z in lags),k,offset,"pairing")
        for leg in ("entry","exit"):
            lag=r["same_"+leg+"_lag"]
            a,b=[r[f"{leg}_shares_{h}"] for h in (12,60)]
            if ok:
                check(0<=float(a)<=float(b) and (float(b)>0)==(lag!="")
                      and (float(a)>0)==(lag!="" and int(lag)<12),k,"volume",leg)
            else:
                check(a==b=="",k,"unpublished")
    coverage=read("prints/coverage")
    registered={r["file"] for r in DictReader((DIRECTORY.parent/"print_inputs.csv").read_text(
        encoding="utf-8").splitlines())}
    check(len(coverage)==len(months)==len(registered)==39 and set(indexed(coverage,"file"))==registered
          and sum(counts.values())==522,"TRF coverage")
    for r in coverage:
        m=r["file"][6:12]
        check(int(r["orders"])==counts[m] and int(r["symbol_days"])==len(months[m]) and
              0<=int(r["window_prints"])<=int(r["same_day_prints"])<=int(r["rows"]),m,"TRF totals")
    def compare_errors(h,pairs,col):
        changes=[float(r[col]) for r in pairs]
        check(len(changes)==int(h["pairs"]),col,"TRF denominator")
        fields=["mean_delta_bp","med_delta_bp","med_abs_bp","p95_abs_bp","max_abs_bp"]
        if not changes:
            check(all(h[q]=="" for q in fields),col,"empty")
            return
        a=sorted(abs(y) for y in changes)
        i,j=divmod(95*(len(a)-1),100)
        quantile=(a[i]*(100-j)+a[min(i+1,len(a)-1)]*j)/100
        values=[fmean(changes),median(changes),median(a),quantile,max(a)]
        for field,v in zip(fields,values,strict=True):
            close(h[field],v,h["rule"],field)
    clock=indexed(read("prints/clock"),"rule","offset_sec")
    summary=indexed(read("prints/summary"),"rule","seconds")
    check(len(clock)==12 and len(summary)==8 and len(groups)==4,"TRF groups")
    for name,pool in groups.items():
        available=[z for z in pool if z["available"]=="1"]
        for n in (12,60):
            h=summary[name,str(n)]
            sizes=(len(pool),len(available),len(pool)-len(available))
            check(sizes==tuple(int(h[k]) for k in ("orders","published","unpublished")),name,n)
            eligible=set(map(key,available))
            for side in ("entry","exit"):
                times={key(r):int(r["same_"+side+"_lag"]) for r in available
                       if r["same_"+side+"_lag"] and int(r["same_"+side+"_lag"])<n}
                eligible.intersection_update(times)
                close(h[side+"_hits"],len(times),name,n)
                if times:
                    close(h[side+"_med_lag"],median(times.values()),name,n)
            sample=[report[idx] for idx in eligible]
            compare_errors(h,sample,"same_delta_bp")
            large=sum(all(float(r[f"{leg}_shares_{n}"])>=int(r["qty"]) for leg in ("entry","exit"))
                      for r in sample)
            check(large==int(h["both_at_least_order_size"]),name,n,"order size")
        shifts=[("early",-60),("same",0),("late",60)]
        complete=[z for z in available if all(z[a+"_delta_bp"] for a,_ in shifts)]
        for off,sec in shifts:
            compare_errors(clock[name,str(sec)],complete,off+"_delta_bp")
    print("Reconciled 529 order references, 39 TRF files, both time windows and shifted clocks.")


def policy_prints():
    """The NYSE TRF slice must agree with the separate pooled event audit."""
    facilities={"ADF","Carteret","Chicago","NYSE_TRF"}
    files=indexed(read("prints/policy_files"),"facility")
    check(set(files)==facilities,"event venues")
    records=indexed(read("prints/policy_event"),"facility","seconds")
    check(set(records)=={(k,v) for k in facilities|{"pooled"} for v in ("1","12","60")},
          "event window count")
    qqq=indexed(read("prints/events"),"rule","date","symbol")["B.S","2025-04-09","QQQ"]
    file=indexed(read("prints/coverage"),"file")["FNYXsh202504.zip"]
    check(file["rows"]==files["NYSE_TRF"]["rows"],"two readers disagree on TRF totals")
    for v in facilities:
        check(0<=int(files[v]["event_prints"])<=int(files[v]["rows"]),v,"policy volume")
    for horizon in (1,12,60):
        h=str(horizon)
        pooled=records["pooled",h]
        for side in ("entry","exit"):
            candidates=[records[z,h][side+"_lag"] for z in facilities]
            lag=min([int(z) for z in candidates if z!=""],default=None)
            check(pooled[side+"_lag"]==("" if lag is None else str(lag)),h,side,"pooled first second")
            for col in ("_shares","_prints"):
                close(sum(float(records[z,h][side+col]) for z in facilities),pooled[side+col],h,side)
            original=qqq["same_"+side+"_lag"]
            expected=original if original!="" and int(original)<horizon else ""
            check(expected==records["NYSE_TRF",h][side+"_lag"],h,side,"aggregate TRF")
            if horizon>1:
                close(qqq[f"{side}_shares_{h}"],records["NYSE_TRF",h][side+"_shares"],h,side)
        for v in facilities|{"pooled"}:
            r=records[v,h]
            for side in ("entry","exit"):
                wait=r[side+"_lag"]
                count=int(r[side+"_prints"])
                check((count>0)==(float(r[side+"_shares"])>0)==(wait!=""),h,v,side)
                if wait:
                    check(0<=int(wait)<horizon,h,v,side,"late")
            complete=r["entry_lag"]!="" and r["exit_lag"]!=""
            check(complete==(r["gross_bp"]!="")== (r["delta_bp"]!=""),h,v,"missing")
            if complete:
                close(float(r["gross_bp"])-float(qqq["gross_bp"]),r["delta_bp"],h,v)
                if v=="NYSE_TRF":
                    close(r["delta_bp"],qqq["same_delta_bp"],h,v,"price discrepancy")
                if horizon<60:
                    close(r["gross_bp"],records[v,"60"]["gross_bp"],h,v,"first observed price")
    print("Reconciled the four separate event-date facilities and the pooled QQQ result.")


if __name__ == "__main__":
    from argparse import ArgumentParser
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--most",action="store_true",help="also check retail, international, calendar and quote paths")
    cli.add_argument("--all",action="store_true",help="also check retail, international and large archives")
    opts=cli.parse_args()
    verify()
    if opts.most or opts.all:
        retail()
        hourly()
        international()
        cycle()
        quotes()
        world_cycle()
        stability()
        growth()
    if opts.all:
        overlap()
        transfer()
        identity()
        prints()
        policy_prints()
