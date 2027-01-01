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
    info={r['symbol']:r for r in get('exchangeInfo',symbols=json.dumps(SYMBOLS))['symbols']}
    books={r['symbol']:r for r in get('ticker/bookTicker',symbols=json.dumps(SYMBOLS))}
    stats={r['symbol']:r for r in get('ticker/24hr',symbols=json.dumps(SYMBOLS))}
    candidates=[]
    for s in SYMBOLS:
        try:
            if info[s]['status']!='TRADING' or not info[s].get('isSpotTradingAllowed'): raise ValueError('spot unavailable')
            bid,ask=float(books[s]['bidPrice']),float(books[s]['askPrice'])
            if not 0<bid<=ask: raise ValueError('invalid book')
            spread=(ask-bid)/ask
            liquidity=float(stats[s]['quoteVolume'])
            if spread>0.001 or liquidity<1000000: raise ValueError('spread or liquidity filter')
            d,f,h=[candles(s,i,m,now) for i,m in [('1d',86400000),('4h',14400000),('1h',3600000)]]
            dc,fc,hc=map(closes,(d,f,h))
            strength=rsi(hc)
            volume=float(h[-1][5])/statistics.mean(float(r[5]) for r in h[-21:-1])
            support=min(float(r[3]) for r in h[-11:-1])
            resistance=max(float(r[2]) for r in h[-25:-1])
            bullish=dc[-1]>ema(dc,20)>ema(dc,50) and fc[-1]>ema(fc,20)>ema(fc,50)
            entry=ask
            stop=support
            target=max(float(r[2]) for r in f[-61:-1])
            fee=.001
            risk=entry-stop+fee*(entry+stop)
            reward=target-entry-fee*(entry+target)
            confirmed=hc[-1]>resistance and hc[-2]<=resistance and 50<=strength<=70 and volume>=1.2 and entry<=hc[-1]*1.003
            rr=reward/risk if risk>0 else 0
            valid=bullish and confirmed and stop<entry<target and rr>=2
            print(s,'candidate' if valid else 'WAIT','RSI',round(strength,2),'volume ratio',round(volume,2),'spread',spread,'quote volume',liquidity,'RR',round(rr,2))
            if valid:
                candidates.append(dict(symbol=s,entry=entry,stop=stop,target=target,rr=rr,fee_assumption=fee,paper_position=min(150,5*entry/risk),real_position=min(60,1.92*entry/risk),hour_close=h[-1][6]))
        except Exception as e:
            print(s,'WAIT data blocker',type(e).__name__,str(e))
    print('VALIDATION ONLY; no alerts or orders; fee and portfolio state unverified')
    print(json.dumps(sorted(candidates,key=lambda x:x['rr'],reverse=True)))
if __name__=='__main__': scan()
