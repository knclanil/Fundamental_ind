"""Nifty Indices historical API adapter; protocol documented by jugaad-data
(jugaad_data/nse/history.py). Independent implementation, bounded requests.
"""
import datetime as dt
import json
import math
import re
import time
import requests

URL = 'https://niftyindices.com/BackPage/getHistoricaldatatabletoString'

def key(name):
    return re.sub(r'[^A-Z0-9]', '', name.upper().replace('&', 'AND'))

def aliases(name):
    if name == 'Nifty Alpha Index':
        return ['Nifty Alpha 50', name]
    return [name]

def parse_rows(raw, name, start, end):
    if isinstance(raw, dict) and 'd' in raw:
        raw = raw['d']
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, list):
        raise ValueError('Unexpected NSE response schema')
    result = {}
    for item in raw:
        if key(item['INDEX_NAME']) not in {key(x) for x in aliases(name)}:
            raise ValueError('NSE index identity mismatch')
        value = item['HistoricalDate']
        day = None
        for fmt in ('%d-%b-%Y', '%d-%m-%Y', '%Y-%m-%d', '%d/%m/%Y', '%d %b %Y'):
            try:
                day = dt.datetime.strptime(value.strip(), fmt).date(); break
            except ValueError:
                pass
        if day is None or not start <= day <= end:
            raise ValueError('Invalid NSE trading date')
        def price(v):
            if v is None or str(v).strip().upper() in {'', '-', '--', 'NULL', 'N/A'}:
                return None
            x = float(str(v).replace(',', ''))
            if not math.isfinite(x) or x <= 0:
                raise ValueError('Invalid NSE price')
            return x
        o,h,l,c = (price(item.get(k)) for k in ('OPEN','HIGH','LOW','CLOSE'))
        if c is None:
            continue
        if (h is not None and any(v is not None and v > h for v in (o,l,c))) or (l is not None and any(v is not None and v < l for v in (o,c))):
            raise ValueError('Invalid NSE OHLC')
        row = (day.isoformat(),o,h,l,c,None,None)
        if day in result and result[day] != row:
            raise ValueError('Conflicting NSE duplicate date')
        result[day] = row
    return sorted(result.values())

class NSEIndexClient:
    def __init__(self, session=None):
        self.session = session or requests.Session()
        self.session.headers.update({'Referer':'https://niftyindices.com/reports/historical-data','Origin':'https://niftyindices.com','X-Requested-With':'XMLHttpRequest','Accept':'application/json','User-Agent':'Fundamental_ind historical index client'})
    def history(self, name, start, end, deadline):
        start,end = dt.date.fromisoformat(start),dt.date.fromisoformat(end)
        rows=[]; cursor=start
        self.empty_windows=[]
        while cursor <= end:
            stop=min(end,cursor+dt.timedelta(days=89))
            for candidate in aliases(name):
                remaining=deadline-time.monotonic()
                if remaining <= 1: raise TimeoutError('NSE acquisition deadline')
                payload={'cinfo':str({'name':candidate,'startDate':cursor.strftime('%d-%b-%Y'),'endDate':stop.strftime('%d-%b-%Y'),'indexName':candidate})}
                response=self.session.post(URL,json=payload,timeout=min(25,remaining/2))
                response.raise_for_status()
                chunk=parse_rows(response.json(),name,cursor,stop)
                if chunk: break
            if not chunk and (stop-cursor).days>=7:
                self.empty_windows.append((cursor.isoformat(),stop.isoformat()))
            rows.extend(chunk); cursor=stop+dt.timedelta(days=1)
        if not rows:
            raise ValueError(f'No valid NSE close in requested range {start} to {end}; empty windows: {self.empty_windows}')
        return rows
