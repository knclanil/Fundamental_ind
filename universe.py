"""Official constituent CSV; index names do not guarantee exact security counts."""
import csv,io,re,requests
from pathlib import Path
URL='https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv'
MICRO_URL='https://www.niftyindices.com/IndexConstituent/ind_niftymicrocap250_list.csv'
def parse(raw,minimum=500,maximum=510):
    reader=csv.DictReader(io.StringIO(raw.lstrip('\ufeff')))
    reader.fieldnames=[h.strip().lstrip('\ufeff') for h in (reader.fieldnames or [])]
    required={'Symbol','ISIN Code','Industry','Company Name'}
    if not required.issubset(reader.fieldnames or []):raise ValueError(f'Unexpected constituent CSV headers: {str(reader.fieldnames)[:250]}')
    result={}; placeholders={}; seen_isins=set()
    for r in reader:
        if not any(str(v or '').strip() for v in r.values()):continue
        if None in r or any(r.get(k) is None for k in required):
            raise ValueError(f'Malformed constituent row {reader.line_num}')
        s=r['Symbol'].strip().upper(); isin=r['ISIN Code'].strip().upper()
        industry=r['Industry'].strip() or 'UNKNOWN'
        name=r['Company Name'].strip()
        # Only explicitly identified synthetic corporate-action entries are excluded.
        if s.startswith('DUMMY') and re.fullmatch(r'DUM[A-Z0-9]{9}',isin) and name.upper().startswith('DUMMY '):
            if s in placeholders or isin in seen_isins or s in result:
                raise ValueError(f'Duplicate placeholder row {reader.line_num}: {s}')
            placeholders[s]=isin; seen_isins.add(isin)
            print(f'NOTICE: excluding non-investable placeholder row {reader.line_num}: {s}, {isin}, {name}',flush=True)
            continue
        if not re.fullmatch(r'[A-Z0-9&._-]+',s) or not re.fullmatch(r'IN[A-Z0-9]{10}',isin) or s in result or s in placeholders or isin in seen_isins or not name:
            raise ValueError(f'Invalid constituent row {reader.line_num}: symbol={s!r}, ISIN={isin!r}, name={name!r}')
        # Official index membership, not trading series, defines this universe.
        # Series can change (e.g. surveillance or newly listed securities).
        if 'Series' in r and (r['Series'] or '').strip().upper()!='EQ':
            print(f'NOTICE: retaining official constituent {s} at row {reader.line_num}; series={r["Series"]!r}',flush=True)
        result[s]=(isin,industry,name); seen_isins.add(isin)
    total=len(result)+len(placeholders)
    if not minimum<=total<=maximum or len(result)<minimum-5 or len({v[0] for v in result.values()})!=len(result):
        raise ValueError(f'Unexpected constituent inventory: {total} official rows, {len(placeholders)} placeholders, {len(result)} investable symbols, {len({v[0] for v in result.values()})} unique ISINs; expected {minimum}–{maximum}')
    print(f'Constituent inventory: {total} official rows, {len(result)} investable, {len(placeholders)} placeholders excluded',flush=True)
    return result

def fetch_source(url,minimum,maximum,filename):
    out=Path('reports/fleet');out.mkdir(parents=True,exist_ok=True)
    errors=[]
    for attempt in range(3):
        try:
            r=requests.get(url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/csv,*/*'},timeout=30);r.raise_for_status()
            text=r.content.decode('utf-8-sig')
            (out/filename).write_text(text,encoding='utf-8')
            members=parse(text,minimum,maximum)
            print(f'Official constituent count: {len(members)}',flush=True);return members
        except (requests.RequestException,ValueError,UnicodeError) as e:
            errors.append(f'{type(e).__name__}: {e}')
            if attempt<2:
                import time
                time.sleep(2**attempt)
    raise RuntimeError(f'Constituent refresh failed ({url}): '+'; '.join(errors))

def merge_members(*sources):
    merged={}; identities={}
    for source in sources:
        for symbol,record in source.items():
            isin=record[0]
            if symbol in merged and merged[symbol][0]!=isin:
                raise ValueError('Symbol/ISIN conflict: '+symbol)
            if isin in identities and identities[isin]!=symbol:
                raise ValueError('ISIN/symbol conflict: '+isin)
            identities[isin]=symbol
            merged.setdefault(symbol,record)
    return merged

PILOT = {
    "AARTIPHARM": ("INE0LRU01027", "Healthcare", "Aarti Pharmalabs Ltd."),
    "ABFRL": ("INE647O01011", "Consumer Services", "Aditya Birla Fashion and Retail Ltd."),
    "ABLBL": ("INE14LE01019", "Consumer Services", "Aditya Birla Lifestyle Brands Ltd."),
    "AVL": ("INE679V01027", "Consumer Services", "Aditya Vision Ltd."),
    "ADVENZYMES": ("INE837H01020", "Healthcare", "Advanced Enzyme Tech Ltd."),
}

def fetch():
    large=fetch_source(URL,500,510,'constituents.csv')
    micro=fetch_source(MICRO_URL,250,255,'microcap_constituents.csv')
    try:return merge_members(large,micro,{s:r for s,r in PILOT.items() if r[0] not in {v[0] for v in list(large.values())+list(micro.values())}})
    except ValueError as e:raise RuntimeError(str(e)) from e

def refresh(db,out):
    import json
    try:
        members=fetch()
    except RuntimeError as e:
        rows=db.run("SELECT c.symbol,c.isin,c.industry,c.name FROM dm_company c JOIN dm_ticker t ON t.company_id=c.id WHERE c.active=1 AND EXISTS (SELECT 1 FROM misc_queue q WHERE q.company_id=c.id AND q.dataset_group='CORE') AND EXISTS (SELECT 1 FROM misc_queue q WHERE q.company_id=c.id AND q.dataset_group='EXTENDED')")
        cached={s:(i,d,n) for s,i,d,n in rows}
        if not 500<=len(cached)<=775 or len({v[0] for v in cached.values()})!=len(cached):
            (out/'universe_status.json').write_text(json.dumps({'status':'BLOCKED','error':str(e),'cached_count':len(cached)}))
            raise
        (out/'universe_status.json').write_text(json.dumps({'status':'EXISTING_DATABASE_UNIVERSE','error':str(e),'count':len(cached)}))
        print('WARNING: '+str(e)+'; continuing existing queue without reseeding',flush=True)
        return None
    (out/'universe_status.json').write_text(json.dumps({'status':'LIVE_VALIDATED','count':len(members)}))
    return members
