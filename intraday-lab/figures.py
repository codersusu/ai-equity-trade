"""Static research figures from the public return tables, without raw feeds."""
import os
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
from matplotlib import pyplot as plt
from matplotlib.font_manager import FontProperties, findfont
from matplotlib.ticker import FuncFormatter
import numpy as np
import pandas as pd

RESULTS=Path("results")
INK="#152d3c"
MUTED="#506574"
GRID="#dce4e7"
OBS="#086857"
MINUS="#a54327"
SECOND="#2f5696"
HUE="#d8ede7"
SANS="DejaVu Sans"
PREFIX="/usr/share/fonts/opentype/noto/NotoSansCJK-"


def letter(weight=False):
    key = "CJK_FONT_BOLD" if weight else "CJK_FONT"
    path = os.getenv(key, PREFIX+("Bold" if weight else "Regular")+".ttc")
    if Path(path).exists():
        return FontProperties(fname=path)
    return FontProperties(fname=findfont(FontProperties(family="Noto Sans CJK JP",
                  weight="bold" if weight else "normal"), fallback_to_default=False))


def label(fig,x,y,content,size=11,color=INK,bold=False,align="left"):
    fig.text(x,y,content,color=color,va="center",ha=align,
             fontproperties=letter(bold),fontsize=size)


def percent(x):
    return f"{x:+.2f}%".replace("-","−")


def new(figsize):
    plt.rcParams.update({"axes.unicode_minus":True,"font.family":SANS,"font.size":11,
                         "axes.spines.top":False,"axes.spines.left":False,"axes.spines.right":False,
                         "axes.spines.bottom":False,"xtick.color":MUTED,"ytick.color":MUTED,
                         "xtick.major.size":0,"ytick.major.size":0})
    return plt.figure(figsize=figsize,facecolor="white",dpi=135)


def labels_for_axis(ax):
    ax.yaxis.set_major_formatter(FuncFormatter(lambda x,pos:f"{x:g}%".replace("-","−")))
    ax.grid(axis="y",color=GRID,linewidth=.7)
    ax.set_axisbelow(True)
    ax.tick_params(pad=8,labelsize=10)
    ax.axhline(0,color="#96aab2",lw=.9,zorder=1)


def strength():
    daily=pd.read_csv(RESULTS/"daily.csv",parse_dates=["date"])
    x=daily[daily.rule.eq("B.S")].set_index("date").ret
    check=pd.read_csv(RESULTS/"holdout.csv").set_index("rule").loc["B.S"]
    event=pd.Timestamp("2025-04-09")
    assert x.idxmax()==event
    fig=new((12.6,7.35))
    label(fig,.044,.942,"一笔 QQQ 交易对三年净收益的影响",20,INK,True)
    label(fig,.044,.882,"B.S    三只指数 ETF 从 09:31 至 10:30 全涨时买入最强者，15:55 退出。买卖各延迟至少 15 秒。",11.6,MUTED)
    ax=fig.add_axes([.09,.373,.724,.421])
    ax.set_xlim(x.index.min(),x.index.max())
    ax.set_ylim(-4,20)
    ax.set_yticks([-4,0,4,8,12,16,20])
    ax.tick_params(axis="x",labelbottom=False)
    labels_for_axis(ax)
    label(fig,.044,.826,"累计净收益",11,INK,True)
    paths=[]
    actual=[check.total_pct,check.ex_top_day_pct,check.ex_top5_pct]
    for i,(k,title,c,style) in enumerate([(0,"全部交易",OBS,"-"),(1,"去掉该交易日",SECOND,(0,(5,2))),
                                         (5,"去掉最好五日",MINUS,(0,(2,1.3)))]):
        values=x.mask(x.index.isin(x.nlargest(k).index),0.)
        growth=(1+values).cumprod()
        paths.append(growth)
        y=(growth-1)*100
        assert np.isclose(y.iloc[-1],actual[i])
        start=(y.index>=event) if i else np.ones(len(y),bool)
        ax.plot(y.index[start],y.loc[start],color=c,lw=2.15 if not i else 1.7,
                linestyle=style,zorder=4-i,solid_capstyle="round")
        ax.scatter(y.index[-1],y.iloc[-1],s=28,c=c,zorder=7,clip_on=False)
        _,v=fig.transFigure.inverted().transform(ax.transData.transform((mdates.date2num(y.index[-1]),y.iloc[-1])))
        label(fig,.832,v+.016,title,10.5,c)
        label(fig,.832,v-.020,percent(y.iloc[-1]),13,c,True)
    jump=100*(paths[0].loc[event]-1)
    ax.axvline(event,color="#8997a2",ls=(0,(3,3)),lw=1,zorder=1)
    ax.scatter([event],[jump],s=48,facecolor="white",edgecolor=OBS,linewidth=2,zorder=5)
    ax.annotate("2025 年 4 月 9 日",xy=(event,jump),xytext=(pd.Timestamp("2024-08-20"),16.1),
                arrowprops=dict(arrowstyle="-",color=MUTED,lw=.85,shrinkA=5,shrinkB=6,
                                connectionstyle="angle,angleA=0,angleB=115,rad=3"),
                color=INK,fontproperties=letter(True),fontsize=11.2,ha="left")
    ax.text(pd.Timestamp("2024-08-20"),13.95,"当日账户净收益 "+percent(x.loc[event]*100),
            color=MUTED,fontproperties=letter(),fontsize=10.4)
    draw=100*(paths[0]/paths[0].cummax().clip(lower=1)-1)
    low=draw.idxmin()
    lower=fig.add_axes([.09,.139,.724,.154],sharex=ax)
    lower.set_ylim(-7.3,.3)
    lower.set_yticks([0,-3,-6])
    label(fig,.044,.333,"全部交易的日终回撤",11,INK,True)
    labels_for_axis(lower)
    lower.fill_between(draw.index,draw.values,0,color=HUE)
    lower.plot(draw.index,draw.values,color=OBS,lw=1.3)
    lower.scatter([low],[draw.min()],s=24,c=MINUS,zorder=4)
    ticks=pd.to_datetime(["2024-01-02","2024-07-01","2025-01-02","2025-07-01","2026-01-02","2026-07-01","2026-12-22"])
    lower.set_xticks(ticks,[d.strftime("%Y.%m") for d in ticks])
    lower.tick_params(labelsize=9.6)
    label(fig,.832,.253,"最大日终回撤",10.5,MUTED)
    label(fig,.832,.211,percent(draw.min()),13,MINUS,True)
    label(fig,.832,.17,low.strftime("%Y.%m.%d"),10,MUTED)
    label(fig,.044,.034,"2024.01.02 至 2026.12.22    初始 3 万美元，含空仓日。剔除操作把原路径对应日收益设为零，未重算后续股数。",9.6,MUTED)
    fig.savefig(RESULTS/"strength.png",dpi=135)
    plt.close(fig)


def intervals():
    h=pd.read_csv(RESULTS/"holdout.csv").set_index("rule")
    rows=[("B.S","全涨买最强"),("B.L","买唯一下跌者"),
          ("B.G.SPY","开盘信号 · SPY"),("B.G.QQQ","开盘信号 · QQQ"),("B.G.IWM","开盘信号 · IWM"),
          ("B.H.SPY","尾盘信号 · SPY"),("B.H.QQQ","尾盘信号 · QQQ"),("B.H.IWM","尾盘信号 · IWM"),
          ("A.G","开盘信号"),("A.H","尾盘信号"),("A.V","动态区间突破"),
          ("A.R","跳空后反弹"),("A.F","议息公告前")]
    fig=new((13.2,8.5))
    label(fig,.037,.944,"13 项美国 ETF 规则的留出期日均净收益",20,INK,True)
    label(fig,.037,.890,"点为含空仓日的日均净收益，横线为单项 95% 区块重采样区间。没有一项的区间下限高于零。",11.7,MUTED)
    ax=fig.add_axes([.292,.136,.410,.655])
    ax.set_xlim(-3.3,6.6)
    ax.set_ylim(-.6,13.3)
    ax.set_yticks([])
    ax.set_xticks([-3,-2,-1,0,1,2,3,4,5,6])
    ax.tick_params(pad=8,labelsize=10)
    ax.grid(axis="x",color=GRID,lw=.7)
    ax.axvline(0,color=INK,lw=1.15,zorder=1)
    for x,title,align in [(.037,"编号","left"),(.123,"交易条件","left"),(.49,"日均净收益（基点）","center"),
                           (.765,"活跃日","right"),(.866,"累计净收益","right"),(.962,"成本压力","right")]:
        label(fig,x,.823,title,10.8,INK,True,align)
    for i,(name,desc) in enumerate(rows):
        pos=12.8-i-(.85 if i>=8 else 0)
        _,fy=fig.transFigure.inverted().transform(ax.transData.transform((0,pos)))
        r=h.loc[name]
        c=OBS if name=="B.S" else INK
        accent=name=="B.S"
        ax.plot([r.low_bp,r.high_bp],[pos,pos],lw=2 if accent else 1.6,
                c=c if accent else "#6c828d",solid_capstyle="butt")
        ax.plot([r.low_bp,r.high_bp],[pos,pos],"|",c=c,ms=6.5)
        ax.scatter(r.mean_day_bp,pos,s=44 if accent else 28,marker="D" if accent else "o",
                   c=c,edgecolor="white",linewidth=.65,zorder=5)
        label(fig,.037,fy,name,10.8,c,accent)
        label(fig,.123,fy,desc,10.8,c,accent)
        label(fig,.765,fy,str(int(r.active)),10.8,c,accent,"right")
        for xx,value in ((.866,r.total_pct),(.962,r.stress_pct)):
            label(fig,xx,fy,percent(value),10.8,OBS if value>0 else MINUS,accent,"right")
        if i==7:
            fig.add_artist(plt.Line2D([.037,.963],[fy-.041,fy-.041],transform=fig.transFigure,
                                      color="#c5cfd4",lw=1))
    label(fig,.037,.054,"B 组为 2024.01 至 2026.12 的屏幕记录，A 组为 2020.01 至 2026.03 的 SPY 分钟线。两组累计收益覆盖不同年数。",9.6,MUTED)
    label(fig,.037,.024,"区块长度 20 个交易日，共重采样 20,000 次。压力将 ETF 往返价差及滑点由 2 个基点提高至 6 个，另计佣金及监管费。",9.6,MUTED)
    fig.savefig(RESULTS/"intervals.png",dpi=135)
    plt.close(fig)


def markets():
    """Three non-overlapping periods and latest trade economics for the same dates."""
    from matplotlib.patches import Rectangle

    data = pd.read_csv(RESULTS / "world_cycle" / "periods.csv").set_index(["symbol", "stage"])
    universe = [("美国", "SPY"), ("美国", "QQQ"), ("美国", "IWM"), ("加拿大", "XIU.TO"),
                ("德国", "EXS1.DE"), ("英国", "ISF.L"), ("日本", "1321.T"),
                ("香港", "2800.HK"), ("澳洲", "STW.AX")]
    stages = ("development", "validation", "holdout")
    assert set(data.index) == {(s, k) for _, s in universe for k in stages}
    fig = new((13.2, 7.6))
    label(fig,.037,.94,"换月日买开卖收，九只 ETF 的费后回报",20,INK,True)
    label(fig,.037,.877,"前两段没有一只实现正收益。2020 年以来，只有三只美国 ETF 的平均日内涨幅超过当地往返成本。",11.7,MUTED)
    for x,txt in ((.037,"市场"),(.108,"标的")):
        label(fig,x,.756,txt,11,INK,True)
    label(fig,.377,.808,"年化净收益",11.5,INK,True,"center")
    cx = [.262,.377,.492]
    for x,txt in zip(cx, ("2010–14","2015–19","2020–26.03"), strict=True):
        label(fig,x,.756,txt,10,MUTED,False,"center")
    label(fig,.77,.808,"2020 年至 2026 年 3 月，每笔基点",11.5,INK,True,"center")
    label(fig,.723,.755,"平均毛收益",10,MUTED,False,"center")
    label(fig,.862,.755,"往返成本",10,MUTED,False,"center")
    for x,marker,color in ((.668,"D",SECOND),(.817,"|",INK)):
        fig.add_artist(plt.Line2D([x],[.755],marker=marker,color=color,markersize=7 if marker=="D" else 12,
                                  markeredgewidth=1.6,linestyle="None",transform=fig.transFigure))
    ax = fig.add_axes([.59,.188,.37,.53])
    ax.set_xlim(-13,29)
    ax.set_ylim(-.5,8.5)
    ax.set_yticks([])
    ax.set_xticks([-8,0,8,16,24])
    ax.tick_params(pad=7,labelsize=10)
    ax.grid(axis="x",color=GRID,lw=.7)
    ax.axvline(0,color="#7d919a",lw=1.1,zorder=1)
    for i,(market, symbol) in enumerate(universe):
        y = 8-i
        fy = .188+.53*(y+.5)/9
        label(fig,.037,fy,market,11,INK)
        label(fig,.108,fy,symbol,11,INK,True)
        for x,key in zip(cx,stages,strict=True):
            value = data.loc[(symbol,key),"cagr_pct"]
            c = OBS if value>0 else MINUS
            cell = Rectangle((x-.055,fy-.026),.11,.052,edgecolor="none",facecolor=c,
                             transform=fig.transFigure,alpha=.045+min(.175,.013*abs(value)))
            fig.add_artist(cell)
            label(fig,x,fy,percent(value),11,c,True,"center")
        r = data.loc[(symbol,"holdout")]
        a,b = r.gross_bp,r.cost_bp
        ok = a>b
        ax.plot([a,b],[y,y],color=OBS if ok else "#bb8b7b",lw=2,zorder=2)
        ax.plot([a],[y],marker="D",color=SECOND,ms=6.5,zorder=4)
        ax.plot([b],[y],marker="|",color=INK,ms=12,mew=1.7,zorder=3)
        for price,isleft,col in [(a,not ok,SECOND),(b,ok,INK)]:
            txt = (f"{price:+.1f}" if col==SECOND else f"{price:.0f}").replace("-","−")
            ax.annotate(txt,(price,y),xytext=(-8 if isleft else 8,0),textcoords="offset points",
                        ha="right" if isleft else "left",va="center",color=col,fontsize=9.7)
    label(fig,.037,.082,"当地每月最后一个交易日和月初前三个交易日，短市只计数。按 252 个交易日复利，使用本币单位头寸，未计换汇与税。",10,MUTED)
    label(fig,.037,.042,"日线开收价仅为估算。近期英国及德国各缺两次有效定价，净值暂按零毛收益并扣成本，右侧毛均值仅含可配对日。",10,MUTED)
    fig.savefig(RESULTS/"markets.png",dpi=135)
    plt.close(fig)


if __name__=="__main__":
    strength()
    intervals()
    if (RESULTS/"world_cycle"/"periods.csv").exists():
        markets()
