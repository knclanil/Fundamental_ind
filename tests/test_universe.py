import pytest,json
import universe
from database import DB
from fleet import seed

def test_headers():
 text=' Company Name , Industry , Symbol , ISIN Code \n'+''.join(f'Name,Industry,S{i},INE{i:09d}\n' for i in range(501))
 assert len(universe.parse(text))==501
 with pytest.raises(ValueError):universe.parse('<html>blocked</html>')
 with pytest.raises(ValueError):universe.parse(text.splitlines()[0]+'\n'+text.splitlines()[1])

def test_fallback(tmp_path,monkeypatch):
 db=DB(str(tmp_path/'db'));db.init()
 def fail():raise RuntimeError('source unavailable')
 monkeypatch.setattr(universe,'fetch',fail)
 with pytest.raises(RuntimeError):universe.refresh(db,tmp_path)
 seed(db,{f'S{i}':(f'INE{i:09d}','Industry','Name') for i in range(501)})
 before=db.run('SELECT * FROM misc_queue')
 assert universe.refresh(db,tmp_path) is None
 assert db.run('SELECT * FROM misc_queue')==before
 assert json.loads((tmp_path/'universe_status.json').read_text())['status']=='EXISTING_DATABASE_UNIVERSE'

def test_microcap_expansion(tmp_path,monkeypatch):
 db=DB(str(tmp_path/'expanded'));db.init()
 large={f'S{i}':(f'INE{i:09d}','Industry','Name') for i in range(501)}
 micro={f'S{i}':(f'INE{i:09d}','Industry','Name') for i in range(501,751)}
 seed(db,large)
 cid=db.run("SELECT id FROM dm_company WHERE symbol='S0'")[0][0]
 db.run("UPDATE misc_queue SET status='PUBLISHED_UNVERIFIED' WHERE company_id=?",(cid,))
 merged=universe.merge_members(large,micro)
 seed(db,merged);seed(db,merged)
 assert db.run('SELECT count(*) FROM dm_company WHERE active=1')==[(751,)]
 assert db.run('SELECT count(*) FROM misc_queue')==[(1502,)]
 assert db.run('SELECT status FROM misc_queue WHERE company_id=?',(cid,))==[('PUBLISHED_UNVERIFIED',)]*2
 assert len(universe.merge_members(large,{'S0':large['S0']}))==501
 with pytest.raises(ValueError):universe.merge_members(large,{'S0':micro['S501']})
 def fail():raise RuntimeError('microcap unavailable')
 monkeypatch.setattr(universe,'fetch',fail)
 assert universe.refresh(db,tmp_path) is None
 assert db.run('SELECT count(*) FROM dm_company WHERE active=1')==[(751,)]

def test_five_company_pilot(tmp_path,monkeypatch):
 db=DB(str(tmp_path/'pilot'));db.init()
 large={f'S{i}':(f'INE{i:09d}','Industry','Name') for i in range(501)}
 seed(db,large)
 seed(db,universe.PILOT,deactivate=False)
 seed(db,universe.PILOT,deactivate=False)
 assert db.run('SELECT count(*) FROM dm_company WHERE active=1')==[(506,)]
 assert db.run('SELECT count(*) FROM misc_queue')==[(1012,)]
 monkeypatch.setattr(universe,'fetch_source',lambda *a:large)
 assert universe.fetch()==universe.merge_members(large,universe.PILOT)


def test_full_source_and_diagnostics(monkeypatch):
 large={f'S{i}':(f'INE{i:09d}','Industry','Name') for i in range(501)}
 micro=dict(universe.PILOT)
 micro.update({f'M{i}':(f'INE{i:09d}','Industry','Name') for i in range(501,746)})
 monkeypatch.setattr(universe,'fetch_source',lambda url,*a:large if url==universe.URL else micro)
 assert len(universe.fetch())==751
 header='Company Name,Industry,Symbol,Series,ISIN Code\n'
 assert universe.parse(header+'Name,,abc,EQ,INE000000001\n,,,,\n',1,1)=={'ABC':('INE000000001','UNKNOWN','Name')}
 with pytest.raises(ValueError,match='row 2'):universe.parse(header+'Name,Industry,ABC,EQ,BAD\n',1,1)

@pytest.mark.parametrize('series',['BE','BZ','T',''])
def test_official_non_eq_constituent_retained(series,capsys):
 header='Company Name,Industry,Symbol,Series,ISIN Code\n'
 row=f'Bagmane,Realty,BAGMANE,{series},INE000000001\n'
 assert universe.parse(header+row,1,1)=={'BAGMANE':('INE000000001','Realty','Bagmane')}
 assert 'retaining official constituent BAGMANE' in capsys.readouterr().out
 with pytest.raises(ValueError):universe.parse(header+row.replace('INE000000001','BAD'),1,1)

DUMMY='Dummy Inox Green Ltd.,Industry,DUMMYINXGN,EQ,DUM510W01014\n'
HEADER='Company Name,Industry,Symbol,Series,ISIN Code\n'

def test_placeholder_excluded_and_counted(tmp_path):
 rows=''.join(f'Name,Industry,M{i},EQ,INE{i:09d}\n' for i in range(249))
 members=universe.parse(HEADER+rows+DUMMY,250,255)
 assert len(members)==249 and 'DUMMYINXGN' not in members
 db=DB(str(tmp_path/'dummy'));db.init();seed(db,members)
 assert db.run('SELECT count(*) FROM misc_queue')==[(498,)]
 assert db.run("SELECT count(*) FROM dm_company WHERE symbol='DUMMYINXGN'")==[(0,)]
 with pytest.raises(ValueError):universe.parse(HEADER+""+DUMMY,250,255)

@pytest.mark.parametrize('row',[DUMMY.replace('DUMMYINXGN','INXGN'),DUMMY.replace('Dummy Inox','Inox'),DUMMY.replace('DUM510W01014','BAD'),DUMMY+DUMMY])
def test_malformed_or_duplicate_placeholder_rejected(row):
 with pytest.raises(ValueError):universe.parse(HEADER+row,1,5)
