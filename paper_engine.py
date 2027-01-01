"""Paper trial and informational real-money candidates. No authenticated Binance requests or real orders."""
import json
import math
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import scanner

STATE=pathlib.Path("paper_state.json")
MESSAGE=pathlib.Path(os.environ.get("RUNNER_TEMP","/tmp"))/"paper-alert.txt"
GREECE=ZoneInfo("Europe/Athens")
FEE=.001
SLIP=.001
START=500.0
MIN_POSITION=100.0
MAX_POSITION=150.0
MAX_RISK=5.0
WEEK_CAP=15.0
DRAWDOWN=50.0
MAX_TRADES=5
MINUTE=60000
REAL_MIN=40.0
REAL_MAX=60.0
REAL_RISK=1.92
REAL_WEEK_CAP=5.76

def timestamp(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).astimezone(GREECE).strftime("%Y-%m-%d %H:%M:%S %Z")

def week(ms):
    d=datetime.fromtimestamp(ms/1000,timezone.utc).astimezone(GREECE).isocalendar()
    return f"{d.year}-W{d.week:02d}"

def initial_state():
    return {"version":1,"balance_eur":START,"peak_eur":START,"history":[],"open":None,"last_signal_hour":0}

def read_state():
    # A missing or corrupt ledger is not permission to start over.
    s=json.loads(STATE.read_text())
    if s.get("version")!=1 or not isinstance(s["history"],list) or len(s["history"])>MAX_TRADES:
        raise ValueError("Invalid paper ledger")
    if not all(math.isfinite(float(s[k])) for k in ("balance_eur","peak_eur")):
        raise ValueError("Invalid paper balance")
    if s["peak_eur"]<s["balance_eur"] or s["peak_eur"]<START:
        raise ValueError("Invalid paper peak")
    return s

def persist(s):
    tmp=STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s,indent=2,sort_keys=True,allow_nan=False)+"\n")
    tmp.replace(STATE)

def eur_quote():
    # Use contemporaneous Binance exchange quotes, no guessed EUR/USDC rate.
    for pair,inverse in (("EURUSDC",False),("USDCEUR",True)):
        try:
            q=scanner.get("ticker/bookTicker",symbol=pair)
        except urllib.error.HTTPError as e:
            if e.code==400:
                continue
            raise
        b,a=float(q["bidPrice"]),float(q["askPrice"])
        if 0<b<=a and (a-b)/a<=.005:
            mid=(a+b)/2
            return (1/mid if inverse else mid),pair
    raise ValueError("No verified EUR/USDC conversion quote")

def weekly_loss(s,now):
    return sum(max(0,-float(t["pnl_eur"])) for t in s["history"] if week(t["exit_ms"])==week(now))

def risk_terms(entry,stop,target):
    # Exit friction is modeled as 0.1% below each trigger.
    loss=entry-stop*(1-SLIP)+FEE*(entry+stop*(1-SLIP))
    gain=target*(1-SLIP)-entry-FEE*(entry+target*(1-SLIP))
    return loss,gain

def make_position(s,c,fx,now):
    if s["open"] or len(s["history"])>=MAX_TRADES or s["peak_eur"]-s["balance_eur"]>=DRAWDOWN:
        return None
    if c["hour_close"]<=s["last_signal_hour"] or now-c["hour_close"]>20*MINUTE:
        return None
    entry,stop,target=(c[k] for k in ("entry","stop","target"))
    loss,gain=risk_terms(entry,stop,target)
    if not 0<stop<entry<target or not 0<loss or gain/loss<2 or not fx>0:
        return None
    budget=min(MAX_RISK,WEEK_CAP-weekly_loss(s,now),DRAWDOWN-(s["peak_eur"]-s["balance_eur"]))
    size=min(MAX_POSITION,s["balance_eur"]/(1+FEE),budget*entry/loss)
    # Round down to cents, fail closed if minimum position cannot fit the risk budget.
    size=math.floor(size*100)/100
    if size<MIN_POSITION:
        return None
    qty=size*fx/entry
    return {**c,"entry_ms":now,"next_ms":now//MINUTE*MINUTE,"fx":fx,"size_eur":size,"qty":qty,
            "risk_eur":qty*loss/fx,"reward_eur":qty*gain/fx,"rr":gain/loss}

def real_preview(s,c,now):
    # Only public market data and configured limits are used. No account data,
    # balances, fills or actual losses are inferred or written to this public repo.
    if c["hour_close"]<=s.get("last_real_candidate_hour",0) or not 0<=now-c["hour_close"]<=20*MINUTE:
        return None
    entry,stop,target=(c[k] for k in ("entry","stop","target"))
    loss,gain=risk_terms(entry,stop,target)
    if not all(math.isfinite(x) for x in (entry,stop,target,loss,gain)) or not 0<stop<entry<target or loss<=0 or gain/loss<2:
        return None
    size=math.floor(min(REAL_MAX,REAL_RISK*entry/loss)*100)/100
    if size<REAL_MIN:
        return None
    qty=size/entry
    return {**c,"size_usdc":size,"qty_estimate":qty,"risk_usdc":qty*loss,"reward_usdc":qty*gain,
            "rr":gain/loss,"target_fees_usdc":qty*FEE*(entry+target*(1-SLIP)),
            "stop_fees_usdc":qty*FEE*(entry+stop*(1-SLIP))}

def real_message(p,now,completed):
    return (
        f"REAL-MONEY CANDIDATE {p['symbol']} — WAIT FOR MANUAL ACCOUNT CHECK / APPROVAL\n"
        f"Observed {timestamp(now)}; 1H close {timestamp(p['hour_close'])}\n"
        f"Indicative entry {p['entry']:.8g} | Stop trigger {p['stop']:.8g} | Target trigger {p['target']:.8g} USDC\n"
        f"Illustrative position {p['size_usdc']:.2f} USDC; estimated base quantity {p['qty_estimate']:.8g} before exchange rounding.\n"
        f"Planned loss {p['risk_usdc']:.2f} USDC; potential net gain {p['reward_usdc']:.2f} USDC; R/R {p['rr']:.2f}:1.\n"
        f"Estimated fees at stop {p['stop_fees_usdc']:.3f}, at target {p['target_fees_usdc']:.3f} USDC (0.1% each side; 0.1% modeled friction each side). Gaps and slippage may exceed planned loss.\n"
        f"RSI14 {p['rsi']:.2f}, relative volume {p['relative_volume']:.2f}x; bullish daily/4H and hourly breakout.\n"
        f"Expires {timestamp(p['hour_close']+20*MINUTE)} or earlier if entry/conditions change. Source https://data-api.binance.vision/api/v3/.\n"
        f"Account state UNVERIFIED. Confirm available USDC incl. fees, no other open position, actual fees and exchange minimums/rounding, and weekly realized losses plus planned risk no more than {REAL_WEEK_CAP:.2f} USDC. Recalculate after price changes; require net R/R >=2 and risk <=1.92. Otherwise WAIT.\n"
        f"Paper trial {completed}/{MAX_TRADES}; strategy not proven. Spot only, no leverage. No order has been placed."
    )

def exit_for_bar(p,row):
    start=int(row[0]); op,hi,lo=map(float,row[1:4])
    stop,target=p["stop"],p["target"]
    # Entry minute may contain pre-entry movement. Count a possible stop conservatively;
    # do not count a target in that partial minute. For subsequent bars stop wins
    # when both triggers occur, and a gap below the stop uses the lower opening price.
    partial=start<p["entry_ms"]
    if lo<=stop:
        return (stop if partial else min(stop,op))*(1-SLIP),"stop"
    if not partial and hi>=target:
        return target*(1-SLIP),"target"
    return None

def update_open(s,now):
    p=s["open"]
    if p is None:
        return None
    cursor=p["next_ms"]
    final_open=(now//MINUTE-1)*MINUTE
    # If the service was down, replay the missing history, never skip gaps.
    for _ in range(20):
        if cursor>final_open:
            break
        rows=scanner.get("klines",symbol=p["symbol"],interval="1m",startTime=cursor,endTime=now-1,limit=1000)
        closed=[r for r in rows if int(r[6])<now]
        if not closed:
            raise ValueError("Missing exit candles")
        for r in closed:
            if int(r[0])!=cursor or int(r[6])!=cursor+MINUTE-1:
                raise ValueError("Gap in exit candles")
            out=exit_for_bar(p,r)
            cursor+=MINUTE
            if out:
                price,why=out
                pnl=p["qty"]*(price-p["entry"]-FEE*(price+p["entry"]))/p["fx"]
                record={**p,"exit_ms":int(r[6]),"exit":price,"exit_reason":why,"pnl_eur":pnl}
                s["history"].append(record)
                s["balance_eur"]+=pnl
                s["peak_eur"]=max(s["peak_eur"],s["balance_eur"])
                s["open"]=None
                return record
        p["next_ms"]=cursor
    if cursor<=final_open:
        raise ValueError("Exit replay backlog; do not open new trade")
    return None

def send_text(message):
    token=os.environ.get("BOT_TOKEN","").strip()
    chat=os.environ.get("CHAT_ID","").strip()
    if not token or not chat:
        raise SystemExit("Missing Telegram secrets")
    data=urllib.parse.urlencode({"chat_id":chat,"text":message}).encode()
    try:
        with urllib.request.urlopen("https://api.telegram.org/bot"+token+"/sendMessage",data=data,timeout=15) as r:
            result=json.load(r)
        if not result.get("ok"):
            raise ValueError("Rejected")
    except Exception as e:
        # Never include the request URL or credentials in logs.
        raise SystemExit("Telegram delivery failed: "+type(e).__name__+" status "+str(getattr(e,"code","unknown"))) from None
    print("Telegram accepted notification")

def run(heartbeat=False):
    MESSAGE.unlink(missing_ok=True)
    s=read_state()
    before=json.dumps(s,sort_keys=True)
    now=scanner.get("time")["serverTime"]
    closed=update_open(s,now)
    candidates,blockers=scanner.scan()
    # Do not silently interpret API blockers as no setups.
    message=[]
    if closed:
        message.append(f"PAPER CLOSED {closed['symbol']} ({closed['exit_reason']})\n"
                       f"Simulated P/L EUR {closed['pnl_eur']:+.2f}; balance EUR {s['balance_eur']:.2f}.\n"
                       f"Completed {len(s['history'])}/{MAX_TRADES}. No actual trade.")
        if len(s["history"])>=MAX_TRADES:
            message.append("Initial paper trial completed. New entries paused pending review.")
    if not heartbeat and not blockers and candidates:
        # Recheck the highest ranked candidate once; both portfolios use the
        # identical refreshed market quote. Their state/eligibility is separate.
        c=dict(candidates[0])
        b=scanner.get("ticker/bookTicker",symbol=c["symbol"])
        now=scanner.get("time")["serverTime"]
        bid,ask=float(b["bidPrice"]),float(b["askPrice"])
        if 0<bid<=ask and (ask-bid)/ask<=.001 and abs(ask*(1+SLIP)/c["entry"]-1)<=.001:
            c["entry"]=ask*(1+SLIP)
            c["observed_ms"]=now
            # A real candidate is a market-data preview, not confirmation of
            # account eligibility. Deduplication records only the candle ID.
            real=real_preview(s,c,now)
            if real:
                message.append(real_message(real,now,len(s["history"])))
                s["last_real_candidate_hour"]=real["hour_close"]
            if not s["open"] and len(s["history"])<MAX_TRADES:
                try:
                    fx,fxpair=eur_quote()
                except Exception as e:
                    # An unavailable EUR conversion blocks paper sizing only.
                    fx=0
                    fxpair=""
                    print("Paper conversion unavailable",type(e).__name__)
                p=make_position(s,c,fx,now)
                if p:
                    s["open"]=p
                    s["last_signal_hour"]=p["hour_close"]
                    fees=p["qty"]*FEE*(p["entry"]+p["target"]*(1-SLIP))/fx
                    message.append(
                        f"PAPER BUY CANDIDATE {p['symbol']} — simulation recorded, NOT a real order\n"
                        f"Observed {timestamp(now)}; 1H close {timestamp(p['hour_close'])}\n"
                        f"Entry {p['entry']:.8g} | Stop trigger {p['stop']:.8g} | Target trigger {p['target']:.8g} USDC\n"
                        f"Paper position EUR {p['size_eur']:.2f}; risk EUR {p['risk_eur']:.2f}; reward EUR {p['reward_eur']:.2f}; R/R {p['rr']:.2f}:1\n"
                        f"Target-case fees EUR {fees:.2f} (assumed 0.1% per side); modeled 0.1% slippage per side. Gaps may exceed risk.\n"
                        f"RSI14 {p['rsi']:.2f}, relative volume {p['relative_volume']:.2f}x; bullish daily/4H and hourly breakout.\n"
                        f"Expiration {timestamp(p['hour_close']+20*MINUTE)}. Source Binance Spot https://data-api.binance.vision/api/v3/; FX {fxpair}, fixed at entry for simulation.\n"
                        "Paper portfolio only; no live order."
                    )
    if heartbeat:
        try:
            fx,fxpair=eur_quote()
            fx_status=f"EUR conversion verified ({fxpair})"
        except Exception:
            fx_status="EUR conversion unavailable; new paper entries blocked"
        # Test on push is explicitly labeled, not a buy signal.
        message.insert(0,"SCANNER SETUP TEST — not a trade signal.\n"
                       f"Market scan: {8-len(blockers)}/8 checked or filtered; {len(blockers)} data blockers; "
                       f"{len(candidates)} technical candidates. {fx_status}.\n"
                       "15-minute scheduled paper testing and separate informational real-money candidates are configured. "
                       "Real account status is unverified; manual checks and approval required. No real orders.")
        s["last_setup_test_ms"]=now
    if json.dumps(s,sort_keys=True)!=before:
        persist(s)
    if message:
        # Workflow commits the ledger BEFORE sending. This sacrifices automatic
        # retry after ambiguous delivery, rather than risk a second alert/trade.
        MESSAGE.write_text("\n\n".join(message))
    print("Paper ledger: closed",len(s["history"]),"open",bool(s["open"]),"alerts",len(message))
    if blockers:
        print("Data blockers:",",".join(blockers))

def self_test():
    from copy import deepcopy
    s=initial_state()
    now=1800000000000
    c={"symbol":"TESTUSDC","hour_close":now-600000,"entry":100.0,"stop":98.0,"target":106.0}
    p=make_position(s,c,1.1,now)
    assert p and MIN_POSITION<=p["size_eur"]<=MAX_POSITION and p["risk_eur"]<=MAX_RISK and p["rr"]>=2
    t=deepcopy(s);t["open"]=p
    assert make_position(t,c,1.1,now) is None
    t=deepcopy(s);t["last_signal_hour"]=c["hour_close"]
    assert make_position(t,c,1.1,now) is None
    t=deepcopy(s);t["history"]=[{"exit_ms":now,"pnl_eur":-15.0}]
    assert make_position(t,c,1.1,now) is None
    t=deepcopy(s);t["peak_eur"]=550.0
    assert make_position(t,c,1.1,now) is None
    t=deepcopy(s);t["history"]=[{"exit_ms":now,"pnl_eur":1.0}]*5
    assert make_position(t,c,1.1,now) is None
    assert make_position(s,c,1.1,now+3600000) is None
    assert make_position(s,{**c,"target":101.0},1.1,now) is None
    r=[now+MINUTE,97,107,96,100]
    out=exit_for_bar(p,r)
    assert out[1]=="stop" and out[0]<97
    assert exit_for_bar(p,[now+MINUTE,100,107,99,106])[1]=="target"
    assert exit_for_bar(p,[now+MINUTE,100,105,99,104]) is None
    assert exit_for_bar({**p,"entry_ms":now+1},[now,100,107,99,106]) is None
    r=real_preview(s,c,now)
    assert r and REAL_MIN<=r["size_usdc"]<=REAL_MAX and r["risk_usdc"]<=REAL_RISK and r["rr"]>=2
    t=deepcopy(s);t["last_real_candidate_hour"]=c["hour_close"]
    assert real_preview(t,c,now) is None
    assert real_preview(s,c,now+3600000) is None
    assert real_preview(s,{**c,"stop":90.0,"target":130.0},now) is None  # below minimum position
    assert real_preview(s,{**c,"target":101.0},now) is None
    t=deepcopy(s);t["open"]=p
    assert real_preview(t,c,now) is not None  # independent of paper position
    print("Paper safeguards and real-candidate sizing, expiry, independence and duplicate tests passed")

if __name__=="__main__":
    if "--self-test" in sys.argv:
        self_test()
    elif "--send" in sys.argv:
        if MESSAGE.exists():
            send_text(MESSAGE.read_text())
            MESSAGE.unlink()
        else:
            print("No new alert")
    else:
        run("--heartbeat" in sys.argv)
