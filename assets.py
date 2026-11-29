"""Five-year price acquisition; no financial or rotation calculations."""
import argparse,csv,datetime as dt,json,os,time
from pathlib import Path
from database import DB
from market import install,parse,publish,diagnostic
from fleet import normalize_extended
from nse_index import NSEIndexClient
import asset_providers as providers
ROOT=Path(__file__).parent

def registry():return json.loads((ROOT/'asset_sources.json').read_text())
def cutoff(day):
 try:return day.replace(year=day.year-5)
 except ValueError:return day.replace(year=day.year-5,day=28)
def setup(db):
 install(db)
 for s in (ROOT/'assets.sql').read_text().split(';'):
  if s.strip():db.run(s)
 for a in registry():
  db.run('INSERT OR IGNORE INTO dm_asset_class VALUES(?)',(a['asset_class'],));iid=None
  if a['index']:
   db.run('INSERT OR IGNORE INTO dm_index(code,name,category) VALUES(?,?,?)',(a['code'],a['name'],'BENCHMARK' if a['asset_class']=='EQUITY' else 'REAL_ASSET'))
   iid=db.run('SELECT id FROM dm_index WHERE code=?',(a['code'],))[0][0]
  db.run('INSERT OR IGNORE INTO dm_asset VALUES(?,?,?,?,?,?,?,?)',(a['code'],a['name'],a['asset_class'],a['currency'],a['price_type'],a['provider'],a['ticker'],iid))
  db.run("INSERT OR IGNORE INTO misc_asset_queue(code,status) VALUES(?,'PENDING')",(a['code'],))
def csv_rows(path,a):
 with path.open() as f:
  rows=list(csv.DictReader(f))
 if not rows or any(r['code']!=a['code'] or r['currency']!=a['currency'] or r['price_type']!=a['price_type'] for r in rows):raise ValueError('CSV identity mismatch')
 cols=['Open','High','Low','Close','Adj Close','Volume']
 return parse(dict(columns=cols,index=[r['date'] for r in rows],data=[[r.get(k) or None for k in cols] for r in rows]))
def save(db,a,iid,rows,source):
 if iid is not None:return publish(db,'INDEX',iid,rows,source)
 changed=0;stamp=dt.datetime.now(dt.timezone.utc).isoformat()
 for i in range(0,len(rows),60):
  batch=rows[i:i+60];args=tuple(v for r in batch for v in (a['code'],*r,source,stamp))
  changed+=len(db.run('INSERT INTO ft_asset_daily_price VALUES '+','.join(['(?,?,?,?,?,?,?,?,?,?)']*len(batch))+' ON CONFLICT(entity_id,trading_date,source) DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,adjusted_close=excluded.adjusted_close,volume=excluded.volume,retrieved=excluded.retrieved WHERE open IS NOT excluded.open OR high IS NOT excluded.high OR low IS NOT excluded.low OR close IS NOT excluded.close OR adjusted_close IS NOT excluded.adjusted_close OR volume IS NOT excluded.volume RETURNING trading_date',args))
 return changed

def run(db,minutes=45,limit=100,yf=None,nse=None,today=None,imports=ROOT/'asset_imports'):
 setup(db);today=today or dt.date.today();start=cutoff(today);deadline=time.monotonic()+minutes*60;stamp=dt.datetime.now(dt.timezone.utc);results=[];outcome='FINISHED';nse=nse or NSEIndexClient()
 if yf is None:import yfinance as yf
 states={r[0]:r[1:] for r in db.run('SELECT code,status,next_retry,first_date,last_date,source FROM misc_asset_queue')};ids=dict(db.run('SELECT code,index_id FROM dm_asset'))
 for a in sorted(registry(),key=lambda a:(states[a['code']][0]!='PENDING', states[a['code']][1] or '')):
  code=a['code'];status,retry,first,last,oldsource=states[code];iid=ids[code];path=imports/(code+'.csv')
  if retry and retry>stamp.isoformat() and not (status=='SOURCE_REQUIRED' and path.exists()):continue
  if len(results)>=limit or time.monotonic()+30>=deadline:outcome='CONTINUE';break
  if db.occupied()>=380_000_000 or db.storage()>=400_000_000:outcome='STORAGE_GUARD';break
  source=None;err=None;rows=[];changed=0;count=0;first_date=last_date=None
  try:
   begin=max(start,dt.date.fromisoformat(last)-dt.timedelta(days=7)) if status=='AVAILABLE' and last else start
   if a['provider']=='FIXED_NSE':
    source='NSE:FIXED:'+code;rows=nse.history(a['name'],(begin if oldsource==source else start).isoformat(),today.isoformat(),deadline)
   elif a['provider']=='FRED':
    source='FRED:'+a['ticker'];rows=providers.fred(a,start,today)
   elif a['provider']=='MCX':
    rows,source=providers.mcx(a,start,today,deadline)
   elif a['provider']=='TV':
    source='TRADINGVIEW:MYX:'+a['ticker'];rows=providers.tv(a,start,today)
   elif a['provider']=='CSV':
    if not path.exists():raise FileNotFoundError('Verified benchmark CSV required')
    rows=csv_rows(path,a);source='CSV:'+code
   else:
    if a['ticker'] and (not a['index'] or oldsource!='NSE:'+code):
     try:
      t=yf.Ticker(a['ticker']);frame=t.history(start=(begin if oldsource=='YAHOO:'+a['ticker'] else start).isoformat(),end=(today+dt.timedelta(days=1)).isoformat(),auto_adjust=False,actions=False,timeout=20,raise_errors=True);meta=t.history_metadata
      expected={'PRICE_INDEX':'INDEX','FX_RATE':'CURRENCY','FUTURES_QUOTE':'FUTURE'}[a['price_type']]
      if meta.get('currency')!=a['currency'] or meta.get('instrumentType')!=expected:raise ValueError('Yahoo instrument metadata mismatch')
      rows=parse(normalize_extended(frame));source='YAHOO:'+a['ticker']
      if not rows:raise ValueError('Empty Yahoo history')
     except Exception:
      if not a['index']:raise
      rows=[]
    if not rows and a['index']:
     source='NSE:'+code;rows=nse.history(a['name'],(begin if oldsource==source else start).isoformat(),today.isoformat(),deadline)
   rows=[r for r in rows if start.isoformat()<=r[0]<=today.isoformat()]
   if not rows:raise ValueError('No observations in requested range')
  except FileNotFoundError as e:status='SOURCE_REQUIRED';err=diagnostic(e)
  except Exception as e:status='RETRY_PENDING';err=diagnostic(e)
  else:
   changed=save(db,a,iid,rows,source);table='ft_index_daily_price' if iid is not None else 'ft_asset_daily_price'
   first_date,last_date,count=db.run(f'SELECT min(trading_date),max(trading_date),count(*) FROM {table} WHERE entity_id=? AND source=? AND trading_date>=? AND trading_date<=?',(iid if iid is not None else code,source,start.isoformat(),today.isoformat()))[0]
   monthly=a.get('frequency')=='MONTHLY'
   status='AVAILABLE' if first_date<= (start+dt.timedelta(days=40 if monthly else 10)).isoformat() and last_date>=(today-dt.timedelta(days=65 if monthly else 7)).isoformat() and count>=(58 if monthly else 1150) else 'PARTIAL_HISTORY'
  next_retry=(stamp+dt.timedelta(days=(7 if a.get('frequency')=='MONTHLY' else 1) if status=='AVAILABLE' else 7 if status in ('SOURCE_REQUIRED','PARTIAL_HISTORY') else 1)).isoformat()
  db.run('UPDATE misc_asset_queue SET status=?,next_retry=?,first_date=coalesce(?,first_date),last_date=coalesce(?,last_date),sessions=CASE WHEN ?>0 THEN ? ELSE sessions END,source=coalesce(?,source),error=? WHERE code=?',(status,next_retry,first_date,last_date,count,count,source if count else None,err,code));results.append(dict(code=code,status=status,changed=changed,error=err,first=first_date,last=last_date,sessions=count))
 summary=dict(outcome=outcome,requested_start=start.isoformat(),requested_end=today.isoformat(),attempts=results,queue=db.run('SELECT status,count(*) FROM misc_asset_queue GROUP BY status'))
 return summary
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--minutes',type=int,default=45);p.add_argument('--limit',type=int,default=100);args=p.parse_args()
 if not os.getenv('TURSO_DATABASE_URL') or not os.getenv('TURSO_AUTH_TOKEN'):raise SystemExit('Missing Turso credentials')
 report=Path('reports/assets');report.mkdir(parents=True,exist_ok=True);summary=run(DB(),args.minutes,args.limit);(report/'summary.json').write_text(json.dumps(summary,indent=2));print(summary)
