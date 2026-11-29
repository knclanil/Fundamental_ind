"""Bounded independent market acquisition. No financial or membership mutations."""
import argparse, datetime as dt, gzip, json, math, os, time, re
from pathlib import Path
from database import DB
from tickers import ticker_for
from fleet import normalize_extended
from nse_index import NSEIndexClient

ROOT=Path(__file__).parent
# Explicit Yahoo aliases only; unsupported indices remain visible in coverage.
INDEX_TICKERS={'NIFTY_500':'^CRSLDX','NIFTY_50':'^NSEI','NIFTY_BANK':'^NSEBANK','NIFTY_IT':'^CNXIT','NIFTY_AUTO':'^CNXAUTO','NIFTY_FMCG':'^CNXFMCG','NIFTY_ENERGY':'^CNXENERGY','NIFTY_METAL':'^CNXMETAL','NIFTY_MEDIA':'^CNXMEDIA','NIFTY_PHARMA':'^CNXPHARMA','NIFTY_REALTY':'^CNXREALTY','NIFTY_PSU_BANK':'^CNXPSUBANK'}

# User supplied and inferred candidate aliases; validate instrument type before publication.
NEW_INDEX_TICKERS={'NIFTY_FINANCIAL_SERVICES': 'NIFTY_FIN_SERVICE.NS', 'NIFTY_OIL_GAS': 'NIFTY_OIL_AND_GAS.NS', 'NIFTY_ALPHA_INDEX': 'NIFTYALPHA50.NS', 'NIFTY_DIVIDEND_OPPORTUNITIES_50': 'NIFTYDIVOPP50.NS', 'NIFTY_LOW_VOLATILITY_50': 'NIFTYLOWVOL50.NS', 'NIFTY100_LOW_VOLATILITY_30': 'NIFTY100LOWVOL30.NS', 'NIFTY100_QUALITY_30': 'NIFTY100QUALTY30.NS', 'NIFTY200_ALPHA_30': 'NIFTY200ALPHA30.NS', 'NIFTY200_MOMENTUM_30': 'NIFTY200MOMENTM30.NS', 'NIFTY200_QUALITY_30': 'NIFTY200QUALTY30.NS', 'NIFTY200_VALUE_30': 'NIFTY200VALUE30.NS', 'NIFTY50_VALUE_20': 'NIFTY50VALUE20.NS', 'NIFTY500_GROWTH_50': 'NIFTY500GROWTH50.NS', 'NIFTY500_LOW_VOLATILITY_50': 'NIFTY500LOWVOL50.NS', 'NIFTY500_MOMENTUM_50': 'NIFTY500MOMENTM50.NS', 'NIFTY500_QUALITY_50': 'NIFTY500QUALTY50.NS', 'NIFTY500_VALUE_50': 'NIFTY500VALUE50.NS'}
INDEX_TICKERS.update(NEW_INDEX_TICKERS)

def install(db):
 db.init()
 for sql in (ROOT/'membership.sql').read_text().split(';'):
  if sql.strip(): db.run(sql)
 for sql in (ROOT/'market.sql').read_text().split(';'):
  if sql.strip(): db.run(sql)

def number(x):
 if x is None:return None
 x=float(x)
 return x if math.isfinite(x) else None

def parse(payload):
 cols=payload['columns']; result={}
 if 'Close' not in cols:raise ValueError('Missing Close')
 if len(payload['index'])!=len(payload['data']):raise ValueError('Invalid payload length')
 for date,values in zip(payload['index'],payload['data']):
  text=str(date); parsed=dt.datetime.fromisoformat(text.replace('Z','+00:00')); day=(parsed.astimezone(dt.timezone(dt.timedelta(hours=5,minutes=30))) if parsed.tzinfo else parsed).date().isoformat(); d=dict(zip(cols,values))
  o,h,l,c,a,v=[number(d.get(k)) for k in ('Open','High','Low','Close','Adj Close','Volume')]
  if c is None:continue
  if any(x is not None and x<=0 for x in (o,h,l,c,a)) or (v is not None and v<0) or (h is not None and l is not None and (h<l or any(x is not None and not l<=x<=h for x in (o,c)))):raise ValueError('Invalid OHLCV '+day)
  row=(day,o,h,l,c,a,v)
  if day in result and result[day]!=row:raise ValueError('Conflicting duplicate date')
  result[day]=row
 return sorted(result.values())

def publish(db,kind,entity,rows,source):
 table='ft_company_daily_price' if kind=='COMPANY' else 'ft_index_daily_price'
 stamp=dt.datetime.now(dt.timezone.utc).isoformat(); changed=0
 for start in range(0,len(rows),60):
  batch=rows[start:start+60]; args=tuple(x for r in batch for x in (entity,*r,source,stamp))
  changed+=len(db.run(f'INSERT INTO {table} VALUES '+','.join(['(?,?,?,?,?,?,?,?,?,?)']*len(batch))+' ON CONFLICT(entity_id,trading_date,source) DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,adjusted_close=excluded.adjusted_close,volume=excluded.volume,retrieved=excluded.retrieved WHERE open IS NOT excluded.open OR high IS NOT excluded.high OR low IS NOT excluded.low OR close IS NOT excluded.close OR adjusted_close IS NOT excluded.adjusted_close OR volume IS NOT excluded.volume RETURNING trading_date',args))
 return changed

def diagnostic(exc):
 text=str(exc)
 for key in ('TURSO_AUTH_TOKEN','TURSO_DATABASE_URL'):
  value=os.getenv(key)
  if value:text=text.replace(value,'[REDACTED]')
 return re.sub(r'https?://[^\s]+','[URL]',text)[:800]

def download(yf,ticker,start,end,deadline):
 for attempt in range(3):
  try:
   return yf.Ticker(ticker).history(start=start,end=end,auto_adjust=False,actions=False,timeout=20)
  except Exception as exc:
   msg=(type(exc).__name__+' '+str(exc)).lower()
   if not any(x in msg for x in ('timeout','connection','429','rate limit','ratelimit','502','503','504')) or attempt==2 or time.monotonic()+2**attempt>=deadline:raise
   time.sleep(2**attempt)

def run(db,limit=20,minutes=35,recovery_limit=5,yf=None,index_only=False,nse=None,mode="NORMAL",company_symbols=None):
 if mode not in ("NORMAL","FAILED_ONLY","MISSING_ONLY","FAILED_AND_MISSING"):raise ValueError("Invalid recovery mode")
 install(db); deadline=time.monotonic()+minutes*60; today=dt.datetime.now(dt.timezone(dt.timedelta(hours=5,minutes=30))).date(); cutoff=(today-dt.timedelta(days=400)).isoformat(); stamp=dt.datetime.now(dt.timezone.utc).isoformat()
 # Include all current constituents, not just the active benchmark universe.
 companies=db.run('SELECT c.id,c.symbol,t.ticker FROM dm_company c LEFT JOIN dm_ticker t ON t.company_id=c.id WHERE c.active=1 OR c.id IN (SELECT company_id FROM vw_index_constituents)')
 indices=db.run('SELECT id,code FROM dm_index');
 index_names=dict(db.run('SELECT id,name FROM dm_index'))
 if index_only:
  companies=[]
 if company_symbols is not None:
  companies=[r for r in companies if r[1] in company_symbols];indices=[]
 entities=[('COMPANY',i,t or ticker_for(s)) for i,s,t in companies]+[('INDEX',i,INDEX_TICKERS.get(s)) for i,s in indices]
 states={(k,i):(retry,pid,status) for k,i,retry,pid,status in db.run('SELECT kind,entity_id,next_retry,payload_id,status FROM misc_market_data_queue')}
 def due(entity):
  retry=states.get(entity[:2],(None,None,None))[0]
  return (entity[0]=='INDEX' and states.get(entity[:2],(None,None,None))[2]=='NO_CONFIGURED_INDEX_SOURCE') or not retry or dt.datetime.fromisoformat(retry.replace('Z','+00:00'))<=dt.datetime.fromisoformat(stamp)
 missing=set()
 if mode in ('MISSING_ONLY','FAILED_AND_MISSING'):
  # One bounded-history scan per table, not one scan per ticker.
  for kind,table in [('COMPANY','ft_company_daily_price'),('INDEX','ft_index_daily_price')]:
   if index_only and kind=='COMPANY':continue
   complete={i for i, in db.run(f'SELECT entity_id FROM {table} WHERE trading_date>=? AND trading_date<=? GROUP BY entity_id,source HAVING count(*)>=230 AND min(trading_date)<=? AND max(trading_date)>=?',(cutoff,today.isoformat(),(today-dt.timedelta(days=365)).isoformat(),(today-dt.timedelta(days=7)).isoformat()))}
   missing.update(e[:2] for e in entities if e[0]==kind and e[1] not in complete)
 def selected(e):
  failed=states.get(e[:2],(None,None,None))[2] not in (None,'AVAILABLE')
  return due(e) if mode=='NORMAL' else (failed and mode in ('FAILED_ONLY','FAILED_AND_MISSING')) or (e[:2] in missing and mode in ('MISSING_ONLY','FAILED_AND_MISSING'))
 eligible=[e for e in entities if selected(e)]
 eligible.sort(key=lambda x:(0 if x[0]=='INDEX' and x[2] and states.get(x[:2],(None,None,None))[2]=='NO_CONFIGURED_INDEX_SOURCE' else 1,states.get(x[:2],('',None,None))[0] or '',x[0],x[1]))
 failed=[e for e in eligible if states.get(e[:2],(None,None,None))[2] not in (None,'AVAILABLE','NO_CONFIGURED_INDEX_SOURCE') and e[2]]
 # Reserve a bounded recovery batch, then continue ordinary coverage.
 recovery=failed[:min(limit,recovery_limit)]
 entities=recovery+[e for e in eligible if e not in recovery and e not in failed]+failed[len(recovery):]
 if mode!='NORMAL':entities.sort(key=lambda e:(e[0]!='INDEX',states.get(e[:2],('',None,None))[0] or '',e[1]))
 report={'mode':mode,'eligible':len(companies)+len(indices),'due':len(eligible),'attempted':0,'changed':0,'errors':[],'warnings':[],'attempts':[]}
 if yf is None:
  import yfinance as yf
 if hasattr(yf,'config') and hasattr(yf.config,'debug'):yf.config.debug.hide_exceptions=False
 symbols={('COMPANY',i):s for i,s,t in companies}|{('INDEX',i):s for i,s in indices}
 for kind,i,ticker in entities:
  if report['attempted']>=limit or time.monotonic()>=deadline:break
  retry,pid,previous=states.get((kind,i),(None,None,None))
  if db.occupied()>=380000000 or db.storage()>=400000000:report['guard']='STORAGE_GUARD_TRIGGERED';break
  report['attempted']+=1; status='AVAILABLE'; delay=1; stage='SOURCE_MAPPING'; before=report['changed']; info={'kind':kind,'id':i,'symbol':symbols[(kind,i)],'ticker':ticker,'previous_status':previous}
  try:
   if kind=='INDEX':
    stage='DATABASE_COVERAGE'
    end=(today-dt.timedelta(days=int(dt.datetime.now(dt.timezone(dt.timedelta(hours=5,minutes=30))).hour<18))).isoformat()
    nse_source='NSE:'+symbols[(kind,i)]
    def coverage(source):
     return db.run('SELECT min(trading_date),max(trading_date),count(*) FROM ft_index_daily_price WHERE entity_id=? AND source=?',(i,source))[0]
    def window(c):
     first,last,count=c
     return cutoff if not first or count<230 or first>(today-dt.timedelta(days=365)).isoformat() else max(cutoff,(dt.date.fromisoformat(last)-dt.timedelta(days=7)).isoformat())
    def validate(rows,start,allow_partial=False):
     if not rows or any(r[4] is None or not math.isfinite(r[4]) or r[4]<=0 or (not allow_partial and any(v is None for v in r[1:4])) for r in rows):raise ValueError('Missing index price/history')
     if start==cutoff and len(rows)<230:raise ValueError('Incomplete index history: '+str(len(rows)))
     if rows[-1][0]<(today-dt.timedelta(days=7)).isoformat():raise ValueError('Stale index history')
     if any(not start<=r[0]<=end for r in rows):raise ValueError('Index date outside requested range')
    nc=coverage(nse_source); yc=coverage('YAHOO:'+ticker) if ticker else (None,None,0)
    source=nse_source
    if ticker and nc[2]<230:
     start=window(yc); stage='DOWNLOAD'
     try:
      if symbols[(kind,i)] in NEW_INDEX_TICKERS:
       meta=yf.Ticker(ticker).get_info()
       if meta.get('quoteType')!='INDEX' or meta.get('symbol')!=ticker:raise ValueError('Index instrument identity/type not confirmed')
      frame=download(yf,ticker,start,(dt.date.fromisoformat(end)+dt.timedelta(days=1)).isoformat(),deadline)
      rows=parse(normalize_extended(frame) or {'columns':['Close'],'index':[],'data':[]});validate(rows,start)
      rows=[(*r[:-1],None) for r in rows];source='YAHOO:'+ticker
     except Exception as exc:
      report['warnings'].append({**info,'stage':'YAHOO_FALLBACK','error':diagnostic(exc)})
    if source==nse_source:
     stage='NSE_DOWNLOAD';start=window(nc)
     if nse is None:nse=NSEIndexClient()
     rows=nse.history(index_names[i],start,end,deadline)
     for a,b in getattr(nse,'empty_windows',[]):
      report['warnings'].append({**info,'stage':'NSE_EMPTY_WINDOW','error':f'No valid close from {a} to {b}'})
     stage='VALIDATION';validate(rows,start,allow_partial=True)
    info['source']=source
    info['close_only_rows']=sum(all(v is None for v in r[1:4]) for r in rows)
    info['complete_ohlc_rows']=sum(all(v is not None for v in r[1:4]) for r in rows)
    stage='DATABASE_PUBLICATION';report['changed']+=publish(db,kind,i,rows,source)
   else:
    if not ticker:raise ValueError('NO_CONFIGURED_INDEX_SOURCE')
    stage='PAYLOAD_LOOKUP'
    if kind=='COMPANY' and pid is None:
     old=db.run("SELECT e.payload_id,hex(p.payload) FROM dm_snapshot s JOIN ft_extended e ON e.snapshot_id=s.id JOIN dm_payload p ON p.id=e.payload_id WHERE s.company_id=? AND s.ticker=? AND s.status='COMPLETE' AND e.module='prices' ORDER BY s.id DESC LIMIT 1",(i,ticker))
     if old:
      try:rows=parse(json.loads(gzip.decompress(bytes.fromhex(old[0][1]))))
      except Exception as exc:report['warnings'].append({**info,'stage':'PAYLOAD_PARSE','error':diagnostic(exc)})
      else:
       stage='PAYLOAD_PUBLICATION'; report['changed']+=publish(db,kind,i,[r for r in rows if r[0]>=cutoff],'YAHOO:'+ticker);pid=old[0][0]
    stage='DATABASE_COVERAGE'
    table='ft_company_daily_price' if kind=='COMPANY' else 'ft_index_daily_price'
    first,last,count=db.run(f'SELECT min(trading_date),max(trading_date),count(*) FROM {table} WHERE entity_id=? AND source=?',(i,'YAHOO:'+ticker))[0]
    start=cutoff if not first or ((kind=='INDEX' or mode in ('MISSING_ONLY','FAILED_AND_MISSING')) and count<230) or first>(today-dt.timedelta(days=365)).isoformat() else max(cutoff,(dt.date.fromisoformat(last)-dt.timedelta(days=7)).isoformat())
    stage='DOWNLOAD'
    if kind=='INDEX' and symbols[(kind,i)] in NEW_INDEX_TICKERS:
     meta=yf.Ticker(ticker).get_info()
     stage='VALIDATION'
     if meta.get('quoteType')!='INDEX' or meta.get('symbol')!=ticker:raise ValueError('Index instrument identity/type not confirmed')
     stage='DOWNLOAD'
    frame=download(yf,ticker,start,(today+dt.timedelta(days=int(dt.datetime.now(dt.timezone(dt.timedelta(hours=5,minutes=30))).hour>=18))).isoformat(),deadline)
    stage='VALIDATION'; rows=parse(normalize_extended(frame) or {'columns':['Close'],'index':[],'data':[]})
    if not rows:raise ValueError('EMPTY_OR_UNAVAILABLE')
    if kind=='INDEX':
     if any(any(v is None for v in r[1:5]) for r in rows):raise ValueError('Missing index OHLC')
     if start==cutoff and len(rows)<230:raise ValueError('Incomplete index history: '+str(len(rows)))
     if rows[-1][0]<(today-dt.timedelta(days=7)).isoformat():raise ValueError('Stale index history')
     rows=[(*r[:-1],None) for r in rows]
    stage='DATABASE_PUBLICATION';report['changed']+=publish(db,kind,i,rows,'YAHOO:'+ticker)
  except Exception as exc:
   status={'SOURCE_MAPPING':'NO_CONFIGURED_INDEX_SOURCE','DOWNLOAD':'SOURCE_UNAVAILABLE','NSE_DOWNLOAD':'SOURCE_UNAVAILABLE','VALIDATION':'VALIDATION_FAILED'}.get(stage,'DATABASE_FAILED');delay=7 if not ticker else 1
   report['errors'].append({**info,'stage':stage,'error_type':type(exc).__name__,'error':diagnostic(exc),'status':status})
  next_retry=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=delay)).isoformat()
  try:
   db.run('INSERT INTO misc_market_data_queue VALUES(?,?,?,?,?,?) ON CONFLICT(kind,entity_id) DO UPDATE SET status=excluded.status,next_retry=excluded.next_retry,payload_id=excluded.payload_id,last_attempt=excluded.last_attempt',(kind,i,status,next_retry,pid,stamp))
  except Exception as exc:
   report['errors'].append({**info,'stage':'QUEUE_PUBLICATION','error_type':type(exc).__name__,'error':diagnostic(exc),'status':'DATABASE_FAILED'});status='DATABASE_FAILED'
  report['attempts'].append({**info,'status':status,'changed':report['changed']-before})
  if status=='DATABASE_FAILED':report['guard']='DATABASE_FAILURE_STOP';break
 report['outcome']=report.get('guard') or ('PARTIAL_PROGRESS' if report['errors'] and report['changed'] else 'SOURCE_UNAVAILABLE' if report['errors'] else 'SUCCESS_NEW_DATA' if report['changed'] else 'SUCCESS_UNCHANGED' if report['attempted'] else 'NO_ELIGIBLE_WORK')
 report['unattempted_targets']=[{'kind':k,'id':i,'symbol':symbols[(k,i)],'ticker':t} for k,i,t in entities if (k,i) not in {(a['kind'],a['id']) for a in report['attempts']}]
 return report

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--limit',type=int,default=60);p.add_argument('--minutes',type=int,default=35);p.add_argument('--recovery-limit',type=int,default=5);p.add_argument('--index-only',action='store_true');p.add_argument('--mode',choices=['NORMAL','FAILED_ONLY','MISSING_ONLY','FAILED_AND_MISSING'],default='NORMAL');p.add_argument('--pilot',action='store_true');a=p.parse_args()
 if not os.getenv('TURSO_DATABASE_URL') or not os.getenv('TURSO_AUTH_TOKEN'):raise SystemExit('Missing database configuration')
 out=Path('reports/market');out.mkdir(parents=True,exist_ok=True);from universe import PILOT
 r=run(DB(),a.limit,a.minutes,a.recovery_limit,index_only=a.index_only,mode=a.mode,company_symbols=set(PILOT) if a.pilot else None);(out/'summary.json').write_text(json.dumps(r,indent=2));print(r)
