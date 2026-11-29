"""Separate provider series; never fill daily gaps with monthly observations."""
import csv,io,datetime as dt,math,time
import requests
from market import parse

def fred(a,start,end,session=requests):
 ticker=a['ticker']; response=session.get('https://fred.stlouisfed.org/graph/fredgraph.csv',params={'id':ticker,'cosd':start.isoformat(),'coed':end.isoformat()},timeout=30);response.raise_for_status()
 rows=[]
 for r in csv.DictReader(io.StringIO(response.text)):
  day=dt.date.fromisoformat(r.get('observation_date') or r['DATE']);v=r[ticker]
  if v in ('','.'):continue
  x=float(v)
  if not math.isfinite(x) or x<=0:raise ValueError('Invalid FRED value')
  if start<=day<=end:rows.append((day.isoformat(),None,None,None,x,None,None))
 return rows

def mcx(a,start,end,deadline,api=None):
 if api is None:
  from mcxdata import mcx as api
 import pandas as pd
 frames=[];cursor=start
 while cursor<=end:
  if time.monotonic()+30>=deadline:raise TimeoutError('MCX deadline')
  stop=min(end,cursor+dt.timedelta(days=89));frame=api.get_spot_archive(cursor.isoformat(),stop.isoformat(),commodity=a['ticker']);frames.append(frame);cursor=stop+dt.timedelta(days=1)
 frame=pd.concat(frames,ignore_index=True)
 if frame.empty:raise ValueError('Empty MCX history')
 frame=frame[frame['Commodity'].str.upper()==a['ticker']]
 # Avoid stitching different locations or quotation units. Require one series.
 pairs=frame[['Location','Unit']].drop_duplicates()
 if len(pairs)!=1:raise ValueError('MCX location/unit ambiguous; verified selection required')
 location,unit=pairs.iloc[0];rows={}
 for _,r in frame.iterrows():
  day=pd.to_datetime(r['Date'],dayfirst=True).date();x=float(str(r['Spot Price (Rs.)']).replace(',',''))
  if not math.isfinite(x) or x<=0:raise ValueError('Invalid MCX price')
  if day in rows and rows[day][4]!=x:raise ValueError('Conflicting MCX observations')
  if start<=day<=end:rows[day]=(day.isoformat(),None,None,None,x,None,None)
 return sorted(rows.values()),f'MCX:SPOT:{location}:{unit}'

def tv(a,start,end):
 from tvDatafeed import TvDatafeed,Interval
 from fleet import normalize_extended
 frame=TvDatafeed().get_hist(symbol=a['ticker'],exchange='MYX',interval=Interval.in_daily,n_bars=1800)
 if frame is None or frame.empty:raise ValueError('Empty FCPO history')
 if 'symbol' not in frame or not frame['symbol'].eq('MYX:'+a['ticker']).all():raise ValueError('FCPO identity mismatch')
 frame=frame.rename(columns=str.title)
 return [r for r in parse(normalize_extended(frame)) if start.isoformat()<=r[0]<=end.isoformat()]
