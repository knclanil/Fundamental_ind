"""Read-only database evidence. No initialization or acquisition calls."""
import argparse, csv, json, os, sqlite3, time
from pathlib import Path
from decimal import Decimal, InvalidOperation
from database import DB

class Audit:
    def __init__(self, db, out, max_queries=60, seconds=900):
        self.db, self.out = db, Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.limit, self.deadline = max_queries, time.monotonic()+seconds
        self.calls=0; self.results={}
    def query(self, sql):
        if not sql.lstrip().upper().startswith(('SELECT ', 'WITH ', 'PRAGMA ')):
            raise ValueError('Read-only audit')
        if self.calls>=self.limit or time.monotonic()>=self.deadline:
            raise RuntimeError('Audit budget exhausted')
        self.calls+=1
        return self.db.run(sql)
    def report(self, name, columns, sql):
        try:
            rows=self.query(sql)
            self.write(name,columns,rows)
            self.results[name]={'status':'COMPLETE','rows':len(rows)}
            return rows
        except Exception as exc:
            # Avoid leaking connection URLs or credentials in evidence.
            self.results[name]={'status':'ERROR','error_type':type(exc).__name__}
            return []
    def write(self,name,columns,rows):
        with (self.out/(name+'.csv')).open('w',newline='') as f:
            w=csv.writer(f);w.writerow(columns.split(','));w.writerows(rows)
    def run(self):
        self.report('database_inventory','type,name,table,sql',"SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name")
        for p in ('page_count','page_size','freelist_count'):
            self.report(p,'value','PRAGMA '+p)
        self.report('company_coverage','symbol,active,ticker,core,extended',"SELECT c.symbol,c.active,t.ticker,a.status,b.status FROM dm_company c LEFT JOIN dm_ticker t ON t.company_id=c.id LEFT JOIN misc_queue a ON a.company_id=c.id AND a.dataset_group='CORE' LEFT JOIN misc_queue b ON b.company_id=c.id AND b.dataset_group='EXTENDED' ORDER BY c.symbol")
        self.report('extended_coverage','symbol,module,status,next_retry,last_attempt',"SELECT c.symbol,m.module,m.status,m.next_retry,m.last_attempt FROM misc_module m JOIN dm_company c ON c.id=m.company_id WHERE c.active=1")
        self.report('financial_coverage','symbol,frequency,statement,periods,first,last,metric_count',"SELECT symbol,frequency,statement,count(DISTINCT period_end),min(period_end),max(period_end),sum(metric_count) FROM (SELECT c.symbol,p.frequency,p.period_end,m.statement,count(DISTINCT f.metric_id) metric_count FROM ft_financials f JOIN dm_company c ON c.id=f.company_id JOIN dm_period p ON p.id=f.period_id JOIN dm_metric m ON m.id=f.metric_id WHERE EXISTS(SELECT 1 FROM ft_source_reference r JOIN dm_snapshot s ON s.id=r.snapshot_id WHERE r.fact_id=f.id AND s.status='COMPLETE') GROUP BY c.symbol,p.frequency,p.period_end,m.statement) GROUP BY symbol,frequency,statement")
        self.report('missing_financials','symbol,frequency,statement',"WITH expected(frequency,statement) AS (VALUES ('ANNUAL','PNL'),('ANNUAL','BS'),('ANNUAL','CF'),('QUARTERLY','PNL'),('QUARTERLY','BS'),('QUARTERLY','CF'),('TTM','PNL'),('TTM','CF')), actual AS (SELECT DISTINCT symbol,frequency,statement FROM (SELECT c.symbol,p.frequency,p.period_end,m.statement,count(DISTINCT f.metric_id) metric_count FROM ft_financials f JOIN dm_company c ON c.id=f.company_id JOIN dm_period p ON p.id=f.period_id JOIN dm_metric m ON m.id=f.metric_id WHERE EXISTS(SELECT 1 FROM ft_source_reference r JOIN dm_snapshot s ON s.id=r.snapshot_id WHERE r.fact_id=f.id AND s.status='COMPLETE') GROUP BY c.symbol,p.frequency,p.period_end,m.statement)) SELECT c.symbol,e.frequency,e.statement FROM dm_company c CROSS JOIN expected e LEFT JOIN actual a ON a.symbol=c.symbol AND a.frequency=e.frequency AND a.statement=e.statement WHERE c.active=1 AND a.symbol IS NULL")
        self.report('financial_conflicts','symbol,statement,metric,frequency,period_end,variants',"SELECT symbol,statement,metric,frequency,period_end,variants FROM vw_fund_cells WHERE variants>1")
        self.report('provenance_gaps','fact_id,company_id',"SELECT f.id,f.company_id FROM ft_financials f WHERE NOT EXISTS(SELECT 1 FROM ft_source_reference r WHERE r.fact_id=f.id)")
        self.report('market_coverage','kind,entity_id,code,source,first,last,sessions,volume_sessions', 'SELECT * FROM vw_market_data_coverage')
        self.report('market_queue','kind,entity_id,status,next_retry,last_attempt','SELECT kind,entity_id,status,next_retry,last_attempt FROM misc_market_data_queue')
        self.report('asset_coverage','code,source,first,last,sessions,status,next_retry',"SELECT a.code,p.source,min(p.trading_date),max(p.trading_date),count(DISTINCT p.trading_date),q.status,q.next_retry FROM dm_asset a LEFT JOIN vw_asset_daily_prices p ON p.code=a.code LEFT JOIN misc_asset_queue q ON q.code=a.code GROUP BY a.code,p.source")
        self.report('membership_coverage','code,category,expected,actual,last_success,status',"SELECT i.code,i.category,d.expected,count(DISTINCT m.company_id),d.last_success,d.status FROM dm_index i LEFT JOIN dm_data_source d ON d.index_id=i.id LEFT JOIN vw_index_constituents m ON m.index_id=i.id GROUP BY i.id,d.id")
        for table in ('ft_company_daily_price','ft_index_daily_price','ft_asset_daily_price'):
            self.report(table+'_quality','entity_id,source,invalid_rows',f"SELECT entity_id,source,count(*) FROM {table} WHERE close<=0 OR volume<0 OR high<low OR (high IS NOT NULL AND close>high) OR (low IS NOT NULL AND close<low) OR (high IS NOT NULL AND open>high) OR (low IS NOT NULL AND open<low) GROUP BY entity_id,source")
        rows=self.report('reconciliation_inputs','symbol,frequency,period_end,metric,unit,native_value',"SELECT DISTINCT symbol,frequency,period_end,metric,unit,native_value FROM vw_fund_observations WHERE (statement='BS' AND metric IN ('Total Assets','Total Liabilities Net Minority Interest','Total Equity Gross Minority Interest')) OR (statement='CF' AND metric IN ('Beginning Cash Position','End Cash Position','Changes In Cash','Effect Of Exchange Rate Changes'))")
        self.write('reconciliation','symbol,frequency,period_end,unit,check,status,delta',reconcile(rows))
        summary={'version':'10.2','status':'PARTIAL' if any(x['status']=='ERROR' for x in self.results.values()) else 'COMPLETE_WITH_LIMITATIONS','queries':self.calls,'reports':self.results,'limitations':['No independent source comparison','No trading-calendar or listing-date completeness check','Reconciliation is diagnostic; reporting scope unknown','Query count and time limits are not Turso row-read quota limits','No TTM recomputation or full foreign-key integrity scan']}
        (self.out/'summary.json').write_text(json.dumps(summary,indent=2))
        return summary

def reconcile(rows):
    groups={}
    for symbol,freq,end,metric,unit,value in rows:
        groups.setdefault((symbol,freq,end,unit),{}).setdefault(metric,set()).add(value)
    for key,g in groups.items():
        for name,terms in [('BS',{'Total Assets':1,'Total Liabilities Net Minority Interest':-1,'Total Equity Gross Minority Interest':-1}),('CF',{'End Cash Position':1,'Beginning Cash Position':-1,'Changes In Cash':-1})]:
            if not any(t in g for t in terms):continue
            if key[-1] not in ('INR','USD') or any(len(g.get(t,()))!=1 for t in terms):
                yield (*key,name,'NOT_EVALUABLE','');continue
            try:
                values=[Decimal(next(iter(g[t])))*s for t,s in terms.items()]
                if not all(v.is_finite() for v in values):raise InvalidOperation
                delta=sum(values); tolerance=max(Decimal(1),max(map(abs,values))*Decimal('0.0001'))
                yield (*key,name,'PASS_DIAGNOSTIC' if abs(delta)<=tolerance else 'REVIEW',str(delta))
            except (InvalidOperation,TypeError):yield (*key,name,'NOT_EVALUABLE','')

def main():
    p=argparse.ArgumentParser();p.add_argument('--local');p.add_argument('--out',default='audit-evidence');p.add_argument('--max-queries',type=int,default=60);p.add_argument('--seconds',type=int,default=900);a=p.parse_args()
    if a.local:
        db=DB(':memory:');db.local.close();db.local=sqlite3.connect(Path(a.local).resolve().as_uri()+'?mode=ro',uri=True)
    else:
        if not os.getenv('TURSO_DATABASE_URL') or not os.getenv('TURSO_AUTH_TOKEN'):p.error('Turso credentials required')
        db=DB()
    result=Audit(db,a.out,a.max_queries,a.seconds).run();print(json.dumps(result));return int(result['status']=='PARTIAL')
if __name__=='__main__':raise SystemExit(main())
