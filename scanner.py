import json, urllib.request, urllib.parse, datetime, statistics, math
BASE='https://data-api.binance.vision/api/v3/'
SYMBOLS=[x+'USDC' for x in 'BTC ETH SOL BNB XRP LINK AVAX ADA'.split()]
def get(path, **params):
    with urllib.request.urlopen(BASE+path+'?'+urllib.parse.urlencode(params),timeout=15) as r:
        return json.load(r)
def ema(x,n):
    v=statistics.mean(x[:n])
    for p in x[n:]: v+=(p-v)*2/(n+1)
    return v
def rsi(x):
    d=[b-a for a,b in zip(x,x[1:])]
    g=statistics.mean(max(v,0) for v in d[:14])
    l=statistics.mean(max(-v,0) for v in d[:14])
    for v in d[14:]:
        g=(13*g+max(v,0))/14
        l=(13*l+max(-v,0))/14
    return 100-100/(1+g/l) if l else (100 if g else 50)
def candles(s,interval,ms,now):
    rows=[r for r in get('klines',symbol=s,interval=interval,limit=250) if r[6]<now]
    if len(rows)<200 or now-rows[-1][6]>ms or any(b[0]-a[0]!=ms for a,b in zip(rows,rows[1:])):
        raise ValueError('stale or incomplete candles')
    return rows
def closes(rows): return [float(r[4]) for r in rows]
def scan():
    now=get('time')['serverTime']
    print('Binance UTC',datetime.datetime.fromtimestamp(now/1000,datetime.timezone.utc))
    candidates=[]
    blockers=[]
    checked=0
    for s in SYMBOLS:
        try:
            info={s:get('exchangeInfo',symbol=s)['symbols'][0]}
            stats={s:get('ticker/24hr',symbol=s)}
            if info[s]['status']!='TRADING' or not info[s].get('isSpotTradingAllowed'): raise ValueError('spot unavailable')
            liquidity=float(stats[s]['quoteVolume'])
            if liquidity<1000000:
                checked+=1
                print(s,'WAIT liquidity filter')
                continue
            d,f,h=[candles(s,i,m,now) for i,m in [('1d',86400000),('4h',14400000),('1h',3600000)]]
            book=get('ticker/bookTicker',symbol=s)
            observed=get('time')['serverTime']
            bid,ask=float(book['bidPrice']),float(book['askPrice'])
            if not 0<bid<=ask or observed-now>180000: raise ValueError('invalid or stale quote')
            spread=(ask-bid)/ask
            if spread>0.001:
                checked+=1
                print(s,'WAIT spread filter')
                continue
            dc,fc,hc=map(closes,(d,f,h))
            strength=rsi(hc)
            volume=float(h[-1][5])/statistics.mean(float(r[5]) for r in h[-21:-1])
            support=min(float(r[3]) for r in h[-11:-1])
            resistance=max(float(r[2]) for r in h[-25:-1])
            bullish=dc[-1]>ema(dc,20)>ema(dc,50) and fc[-1]>ema(fc,20)>ema(fc,50)
            entry=ask*1.001  # conservative simulated entry friction
            stop=support
            target=max(float(r[2]) for r in f[-61:-1])
            fee=.001
            risk=entry-stop*.999+fee*(entry+stop*.999)
            reward=target*.999-entry-fee*(entry+target*.999)
            confirmed=hc[-1]>resistance and hc[-2]<=resistance and 50<=strength<=70 and volume>=1.2 and entry<=hc[-1]*1.003 and entry>=resistance and observed-h[-1][6]<=20*60000
            rr=reward/risk if risk>0 else 0
            valid=bullish and confirmed and stop<entry<target and rr>=2
            print(s,'candidate' if valid else 'WAIT','RSI',round(strength,2),'volume ratio',round(volume,2),'spread',spread,'quote volume',liquidity,'RR',round(rr,2))
            checked+=1
            if valid:
                candidates.append(dict(symbol=s,entry=entry,stop=stop,target=target,rr=rr,fee_assumption=fee,risk_per_unit=risk,reward_per_unit=reward,hour_close=h[-1][6],observed_ms=observed,rsi=strength,relative_volume=volume,spread=spread))
        except Exception as e:
            blockers.append(s)
            print(s,'WAIT data blocker',type(e).__name__,str(e))
    ranked=sorted(candidates,key=lambda x:x['rr'],reverse=True)
    print('Read-only analysis:',checked,'verified or excluded;',len(blockers),'data blockers;',len(ranked),'candidates')
    return ranked,blockers
if __name__=='__main__': scan()
