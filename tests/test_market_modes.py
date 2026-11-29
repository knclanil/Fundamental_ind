import datetime as dt
from market import run,install,publish
from database import DB

def test_recovery_modes(tmp_path):
 db=DB(str(tmp_path/'db'));install(db)
 today=dt.datetime.now(dt.timezone(dt.timedelta(hours=5,minutes=30))).date()
 for i in range(1,5):
  db.run('INSERT INTO dm_company(id,isin,symbol) VALUES(?,?,?)',(i,str(i),'TEST'+str(i)))
  db.run('INSERT INTO misc_market_data_queue VALUES(?,?,?,?,?,?)',('COMPANY',i,'SOURCE_UNAVAILABLE' if i==1 else 'AVAILABLE','2099-01-01T00:00:00+00:00',None,None))
 rows=[((today-dt.timedelta(days=d)).isoformat(),10,10,10,10,None,100) for d in range(400) if (today-dt.timedelta(days=d)).weekday()<5]
 for i in (1,4):publish(db,'COMPANY',i,rows,'YAHOO:TEST'+str(i)+'.NS')
 publish(db,'COMPANY',3,rows[:1],'YAHOO:TEST3.NS')
 for mode,expected in [('NORMAL',set()),('FAILED_ONLY',{1}),('MISSING_ONLY',{2,3}),('FAILED_AND_MISSING',{1,2,3})]:
  r=run(db,limit=0,mode=mode,yf=object())
  assert {a['id'] for a in r['unattempted_targets']}==expected
