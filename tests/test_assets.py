import datetime as dt
import assets
from database import DB

def test_registry():
 r=assets.registry();assert len(r)==89;assert len({a['code'] for a in r})==len(r)
 assert assets.cutoff(dt.date(2024,2,29))==dt.date(2019,2,28)

def test_additive_and_idempotent(tmp_path):
 db=DB(str(tmp_path/'test.db'));assets.setup(db);assets.setup(db)
 a=next(a for a in assets.registry() if a['code']=='GOLD');rows=[('2025-01-02',None,None,None,100.,None,None)]
 assert assets.save(db,a,None,rows,'YAHOO:GC=F')==1
 assert assets.save(db,a,None,rows,'YAHOO:GC=F')==0
 assert db.run("SELECT currency,price_type,close FROM vw_asset_daily_prices WHERE code='GOLD'")==[('USD','FUTURES_QUOTE',100.)]

def test_missing_source(tmp_path,monkeypatch):
 a=dict(next(a for a in assets.registry() if a['provider']=='MCX'),provider='CSV');monkeypatch.setattr(assets,'registry',lambda:[a]);db=DB(str(tmp_path/'test.db'))
 result=assets.run(db,yf=object(),imports=tmp_path);assert result['attempts'][0]['status']=='SOURCE_REQUIRED'

def test_index_backfill(tmp_path,monkeypatch):
 a=next(a for a in assets.registry() if a['code']=='NIFTY_MICROCAP_250');monkeypatch.setattr(assets,'registry',lambda:[a]);db=DB(str(tmp_path/'test.db'))
 today=dt.date(2026,11,29)
 class NSE:
  def history(self,name,start,end,deadline):
   assert start=='2021-11-29';assert end==today.isoformat()
   return [((today-dt.timedelta(days=i)).isoformat(),None,None,None,100.,None,None) for i in range(1826) if (today-dt.timedelta(days=i)).weekday()<5]
 result=assets.run(db,yf=object(),nse=NSE(),today=today);assert result['attempts'][0]['status']=='AVAILABLE'
 assert db.run('SELECT count(*) FROM ft_asset_daily_price')==[(0,)]
 assert db.run('SELECT count(*) FROM ft_index_daily_price')[0][0]>1150
