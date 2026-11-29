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
def test_missing_ohlc_skips_only_affected_row(missing):
 d=dt.date(2026,11,27)
 row={'INDEX_NAME':'Nifty500 Growth 50','HistoricalDate':'27-Nov-2026','OPEN':'1,000','HIGH':1100,'LOW':900,'CLOSE':1050}
 bad={**row,'HistoricalDate':'26-Nov-2026','OPEN':missing}
 assert parse_rows([bad,row], 'Nifty500 Growth 50',d-dt.timedelta(days=1),d)==[('2026-11-27',1000,1100,900,1050,None,None)]
 with pytest.raises(ValueError):parse_rows([{**row,'CLOSE':'garbage'}], 'Nifty500 Growth 50',d,d)
