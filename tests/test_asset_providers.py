import datetime as dt
import asset_providers as p
import assets
from database import DB

def test_fred_monthly(tmp_path,monkeypatch):
 a=next(a for a in assets.registry() if a['provider']=='FRED')
 class Response:
  text='observation_date,'+a['ticker']+'\n2025-01-01,100\n2025-02-01,.\n2025-03-01,110\n'
  def raise_for_status(self):pass
 class Session:
  def get(self,*args,**kwargs):return Response()
 rows=p.fred(a,dt.date(2025,1,1),dt.date(2025,3,31),Session());assert len(rows)==2;assert rows[1][4]==110
 monkeypatch.setattr(assets,'registry',lambda:[a]);monkeypatch.setattr(p,'fred',lambda *args:rows)
 db=DB(str(tmp_path/'db'));result=assets.run(db,yf=object(),today=dt.date(2025,3,31));assert result['attempts'][0]['status']=='PARTIAL_HISTORY'
 assert db.run('SELECT count(*) FROM ft_asset_daily_price')==[(2,)]

def test_fixed_income_separate(tmp_path,monkeypatch):
 a=next(a for a in assets.registry() if a['provider']=='FIXED_NSE');monkeypatch.setattr(assets,'registry',lambda:[a])
 class NSE:
  def history(self,name,start,end,deadline):return [('2025-01-02',None,None,None,123.,None,None)]
 db=DB(str(tmp_path/'db'));assets.run(db,yf=object(),nse=NSE(),today=dt.date(2025,3,31));assert db.run('SELECT price_type,close FROM vw_asset_daily_prices')==[('TOTAL_RETURN_INDEX',123.)]

def test_mcx_identity():
 import pandas as pd,time
 class API:
  def get_spot_archive(self,*args,**kwargs):return pd.DataFrame([{'Commodity':'ZINC','Location':'X','Unit':'KG','Date':'02/01/2025','Spot Price (Rs.)':'123'}])
 rows,source=p.mcx({'ticker':'ZINC'},dt.date(2025,1,1),dt.date(2025,1,3),time.monotonic()+100,API());assert rows[0][0]=='2025-01-02';assert source=='MCX:SPOT:X:KG'
