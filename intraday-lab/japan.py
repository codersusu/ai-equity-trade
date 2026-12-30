"""Cost sensitivity of one post-selected Japanese signal. No new promotion."""
from argparse import ArgumentParser

import numpy as np
import pandas as pd

from japan_cost import TICKERS, reference, summarize
from linkage import STAGES, acquire, frame
from market import OUT, RAW, spy_history, valid_ohlc, yahoo
from sources import verify
from stats import (circular, compounds, holm, performance)

SAVE=OUT/"japan"


def compare(inputs, periods=STAGES):
    us, bars, _ = spy_history()
    clock = frame("1321.T",us,bars["SPY"],periods[-1][-1])
    quotes = summarize(inputs)
    quotes.to_csv(SAVE/"costs.csv",index=False,float_format="%.8g")
    inputs[["month","ticker","source_row","roundtrip_10m_bp"]].to_csv(
        SAVE/"monthly.csv",index=False,float_format="%.8g")
    medians=quotes.set_index("symbol").median_roundtrip_10m_bp
    rows, annual, exposures, paired, tail = [], [], [], [], []
    for period,first,last in periods:
        data=clock.loc[first:last]
        active=data.shock.le(-.01)
        good={}
        peer={}
        for ticker in TICKERS:
            name=ticker+".T"
            local=yahoo(RAW/f"{name}_1d.json").reindex(data.index)
            ok=pd.Series(valid_ohlc(local),index=data.index)
            ret=local.close/local.open-1
            known=active&ok
            missing=active&~ok
            good[name]=known
            peer[name]=ret
            for tag,cost in [("gross",0),("domestic",5),("double",10),("offshore",22),
                             ("jpx_reference",medians[name])]:
                r=ret.where(known,0.)-active.astype(float)*cost/10000
                stats=performance(r)
                y=r.groupby(r.index.year).apply(lambda s: compounds(s.to_numpy()))
                severe=r.mask(missing,-.05-cost/10000)
                out = dict(symbol=name,stage=period,scenario=tag,cost_bp=cost,
                           signals=int(active.sum()),known=int(known.sum()),
                           unresolved=int(missing.sum()),gross_bp=ret[known].mean()*1e4,
                           median_gross_bp=ret[known].median()*1e4,
                           win_known_pct=100*(r[known]>0).mean(),
                           positive_years=int((y>0).sum()),years=len(y),best_year=y.idxmax(),
                           ex_best_year_pct=100*compounds(r[r.index.year!=y.idxmax()]),
                           ex_top5_pct=100*compounds(r.drop(r.nlargest(5).index)),
                           ex_best_pct=100*compounds(r.drop(r.idxmax())),
                           outage_5pct_pct=100*compounds(severe),**stats,**circular(r))
                rows.append(out)
                if tag!="domestic":
                    continue
                for year,g in r.groupby(r.index.year):
                    annual.append(dict(symbol=name,stage=period,year=year,
                                       signals=int(active.loc[g.index].sum()),**performance(g)))
                if period=="holdout":
                    exposures.append(pd.DataFrame(dict(date=r.index,symbol=name,active=active.astype(int),
                                                       unknown=missing.astype(int),ret=r)))
                    for side,pick in [("best",r.nlargest(5)),("worst",r.nsmallest(5))]:
                        tail.extend(dict(symbol=name,side=side,date=t,return_pct=x*100)
                                    for t,x in pick.items())
        all_known=pd.DataFrame(good).all(axis=1)
        same=pd.DataFrame(peer).loc[all_known]
        avg=same.mean(axis=1)
        for name in same.columns:
            pair=same[name]-same["1321.T"]
            r=(same[name]-.0005).reindex(data.index,fill_value=0)
            paired.append(dict(stage=period,symbol=name,signals=int(active.sum()),paired=len(same),
                               gross_bp=same[name].mean()*1e4,
                               corr_to_1321=same[name].corr(same["1321.T"]),
                               mean_delta_bp=pair.mean()*1e4,median_abs_delta_bp=pair.abs().median()*1e4,
                               equal_gross_bp=avg.mean()*1e4,paired_5bp_pct=compounds(r)*100))
    table=pd.DataFrame(rows)
    include=table.stage.eq("holdout")&table.scenario.eq("domestic")
    table.loc[include,"holm_3_p"]=holm(table.loc[include,"p"].values)
    for result, key in [(table,"summary"),(pd.DataFrame(annual),"years"),(pd.DataFrame(tail),"tails"),
                       (pd.DataFrame(paired),"paired"),(pd.concat(exposures),"daily")]:
        result.to_csv(SAVE/f"{key}.csv",index=False,float_format="%.12g" if key=="daily" else "%.8g")
    baseline=pd.read_csv(OUT/"linkage"/"periods.csv")
    comparison=baseline[baseline.rule.eq("L.D.1321.T")].set_index("stage")
    t=table.loc[table.symbol.eq("1321.T")&table.scenario.eq("offshore")].set_index("stage")
    for field in ("signals","unresolved","total_pct","gross_bp"):
        np.testing.assert_allclose(t[field],comparison.loc[t.index,field],rtol=1e-6)


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--offline",action="store_true")
    args=cli.parse_args()
    verify(args.offline,["spy"])
    acquire(args.offline)
    SAVE.mkdir(exist_ok=True,parents=True)
    compare(reference(args.offline))
