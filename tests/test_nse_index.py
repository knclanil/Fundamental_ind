import datetime as dt
import pytest
from nse_index import parse_rows, NSEIndexClient
from market import run, install, publish
from database import DB

def test_parse():
 d=dt.date(2026,11,27); row={'INDEX_NAME':'Nifty500 Value 50','HistoricalDate':'27-Nov-2026','OPEN':'1,000','HIGH':1100,'LOW':900,'CLOSE':1050}
 assert parse_rows([row], 'Nifty500 Value 50',d,d)==[('2026-11-27',1000,1100,900,1050,None,None)]
 with pytest.raises(ValueError):parse_rows([row], 'Nifty IT',d,d)
 with pytest.raises(ValueError):parse_rows([{**row,'LOW':1200}], 'Nifty500 Value 50',d,d)

class Yahoo:
 def Ticker(self,ticker):return self
 def get_info(self):return {'quoteType':'INDEX','symbol':'NIFTY500VALUE50.NS'}
 def history(self,**kw):raise RuntimeError('404')
class NSE:
 def history(self,name,start,end,deadline):
  assert name=='Nifty500 Value 50'
  a,b=map(dt.date.fromisoformat,(start,end))
  return [((a+dt.timedelta(days=i)).isoformat(),100,110,90,105,None,None) for i in range((b-a).days+1) if (a+dt.timedelta(days=i)).weekday()<5]

def test_fallback(tmp_path):
 db=DB(str(tmp_path/'db'));install(db)
 db.run("INSERT INTO dm_index VALUES(1,'NIFTY500_VALUE_50','Nifty500 Value 50','FACTOR')")
 r=run(db,yf=Yahoo(),nse=NSE(),index_only=True)
 assert r['changed']>=230 and not r['errors'] and r['warnings'][0]['stage']=='YAHOO_FALLBACK'
 assert r['attempts'][0]['source']=='NSE:NIFTY500_VALUE_50'
 assert db.run('SELECT DISTINCT source FROM vw_factor_daily_performance')==[('NSE:NIFTY500_VALUE_50',)]
 db.run("UPDATE misc_market_data_queue SET next_retry=NULL")
 assert run(db,yf=Yahoo(),nse=NSE(),index_only=True)['changed']==0

def test_provider_selection(tmp_path):
 db=DB(str(tmp_path/'db'));install(db)
 db.run("INSERT INTO dm_index VALUES(1,'NIFTY500_VALUE_50','Nifty500 Value 50','FACTOR')")
 rows=[('2026-11-27',100,110,90,105,None,None)]
 publish(db,'INDEX',1,rows,'YAHOO:X');publish(db,'INDEX',1,rows,'NSE:X')
 assert db.run('SELECT source FROM vw_index_market_performance')==[('NSE:X',)]

@pytest.mark.parametrize('missing', ['-', '--', '', None, 'N/A', 'NULL'])
def test_missing_open_preserves_close(missing):
 d=dt.date(2026,11,27)
 row={'INDEX_NAME':'Nifty500 Growth 50','HistoricalDate':'27-Nov-2026','OPEN':'1,000','HIGH':1100,'LOW':900,'CLOSE':1050}
 bad={**row,'HistoricalDate':'26-Nov-2026','OPEN':missing}
 assert parse_rows([bad,row], 'Nifty500 Growth 50',d-dt.timedelta(days=1),d)==[('2026-11-26',None,1100,900,1050,None,None),('2026-11-27',1000,1100,900,1050,None,None)]
 with pytest.raises(ValueError):parse_rows([{**row,'CLOSE':'garbage'}], 'Nifty500 Growth 50',d,d)

class WindowSession:
 def __init__(self, chunks):
  self.headers={}; self.chunks=iter(chunks); self.calls=0
 def post(self,*args,**kwargs):
  self.calls+=1; data=next(self.chunks)
  class Response:
   def raise_for_status(self): pass
   def json(self): return data
  return Response()

def test_empty_window_does_not_abort_later_history():
 import time
 row={'INDEX_NAME':'Nifty500 Growth 50','HistoricalDate':'01-Apr-2026','OPEN':100,'HIGH':110,'LOW':90,'CLOSE':105}
 session=WindowSession([[],[row]])
 client=NSEIndexClient(session)
 assert client.history('Nifty500 Growth 50','2026-01-01','2026-04-02',time.monotonic()+30)==[('2026-04-01',100,110,90,105,None,None)]
 assert client.empty_windows==[('2026-01-01','2026-03-31')]
 assert session.calls==2

def test_all_empty_history_rejected():
 import time
 client=NSEIndexClient(WindowSession([[],[]]))
 with pytest.raises(ValueError,match='No valid NSE close'):
  client.history('Nifty500 Growth 50','2026-01-01','2026-04-10',time.monotonic()+30)

def test_actual_growth_csv(tmp_path):
 import csv
 from pathlib import Path
 with (Path(__file__).parent/'fixtures/growth50.csv').open() as f:
  raw=[{'INDEX_NAME':r['Index Name'],'HistoricalDate':r['Date'],**{k.upper():r[k] for k in ('Open','High','Low','Close')}} for r in csv.DictReader(f)]
 rows=parse_rows(raw,'Nifty500 Growth 50',dt.date(2025,12,1),dt.date(2026,11,29))
 assert len(rows)>=230 and all(r[1:4]==(None,None,None) for r in rows)
 assert rows[-1][4]==34171.48
 db=DB(str(tmp_path/'growth'));install(db)
 db.run("INSERT INTO dm_index VALUES(11,'NIFTY500_GROWTH_50','Nifty500 Growth 50','FACTOR')")
 class Growth:
  def history(self,name,start,end,deadline):
   return [r for r in rows if start<=r[0]<=end]
 # Freeze acquisition date to the supplied export's as-of date.
 import market
 from unittest.mock import patch
 class Clock(dt.datetime):
  @classmethod
  def now(cls,tz=None):return cls(2026,11,29,20,tzinfo=tz)
 with patch.object(market.dt,'datetime',Clock):
  result=run(db,yf=Yahoo(),nse=Growth(),index_only=True,mode='FAILED_AND_MISSING')
 assert not result['errors'] and result['changed']==len(rows)
 assert db.run('SELECT DISTINCT data_quality FROM vw_index_price_quality')==[('CLOSE_ONLY',)]
 assert db.run('SELECT ma200 FROM vw_factor_daily_performance ORDER BY trading_date DESC LIMIT 1')[0][0]>0
 assert publish(db,'INDEX',11,rows,'NSE:NIFTY500_GROWTH_50')==0
