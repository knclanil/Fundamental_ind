from audit import Audit,reconcile
from database import DB
import assets
import pytest

def test_empty_schema(tmp_path):
    db=DB(':memory:');assets.setup(db)
    before=db.local.total_changes
    result=Audit(db,tmp_path).run()
    assert result['status']=='COMPLETE_WITH_LIMITATIONS',result
    assert db.local.total_changes==before

def test_budget(tmp_path):
    db=DB(':memory:');a=Audit(db,tmp_path,0)
    assert a.run()['status']=='PARTIAL'
    with pytest.raises(ValueError):a.query('DELETE FROM dm_company')

def test_reconcile():
    rows=[('A','ANNUAL','2025-03-31',m,'INR',v) for m,v in [('Total Assets','100'),('Total Liabilities Net Minority Interest','60'),('Total Equity Gross Minority Interest','40')]]
    assert list(reconcile(rows))[0][-2:] == ('PASS_DIAGNOSTIC','0')
    assert list(reconcile(rows[:-1]))[0][-2]=='NOT_EVALUABLE'
    assert list(reconcile(rows+[(*rows[0][:-1],'200')]))[0][-2]=='NOT_EVALUABLE'
