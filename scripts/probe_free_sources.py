# 免费行情源可用性探测（只读，不落库）
import json, sys, time, urllib.parse, urllib.request

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36',
      'Referer': 'https://quote.eastmoney.com/'}

def get(url, timeout=12, encoding='utf-8'):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return raw.decode(encoding, errors='replace')

def probe(name, fn):
    t0 = time.time()
    try:
        out = fn()
        print(f'[OK ] {name} ({time.time()-t0:.1f}s) {out}')
    except Exception as e:
        print(f'[ERR] {name} ({time.time()-t0:.1f}s) {type(e).__name__}: {str(e)[:160]}')

P = 'https://push2.eastmoney.com/api/qt/clist/get'
FIELDS = 'f2,f3,f5,f6,f8,f10,f12,f14,f20,f21,f62,f100,f103'

def em_all_stocks():
    q = urllib.parse.urlencode({'pn': 1, 'pz': 6000, 'po': 1, 'np': 1, 'fltt': 2, 'invt': 2,
        'fid': 'f3', 'fs': 'm:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23', 'fields': FIELDS})
    d = json.loads(get(f'{P}?{q}'))
    data = d['data']
    return f"total={data['total']} got={len(data['diff'])} sample={json.dumps(data['diff'][0], ensure_ascii=False)}"

def em_zt_pool():
    q = urllib.parse.urlencode({'ut': '7eea3edcaed734bea9cbfc24409ed989', 'dpt': 'wz.ztzt',
        'Pageindex': 0, 'pagesize': 20, 'sort': 'fbt:asc', 'date': '20261201'})
    d = json.loads(get(f'https://push2ex.eastmoney.com/getTopicZTPool?{q}'))
    pool = d.get('data') or {}
    return f"count={pool.get('tc')} sample={json.dumps((pool.get('pool') or [{}])[0], ensure_ascii=False)[:420]}"

def em_trends():
    q = urllib.parse.urlencode({'secid': '1.000001', 'fields1': 'f1,f2,f3,f4,f5,f6,f7,f8',
        'fields2': 'f51,f52,f53,f54,f55,f56,f57,f58', 'iscr': '0', 'ndays': 1})
    d = json.loads(get(f'https://push2his.eastmoney.com/api/qt/stock/trends/get?{q}'))
    t = d['data']['trends']
    return f"n={len(t)} first={t[0]} last={t[-1]}"

def em_kline():
    q = urllib.parse.urlencode({'secid': '1.000001', 'klt': 101, 'fqt': 0, 'lmt': 3, 'end': 20500101,
        'fields1': 'f1,f2,f3', 'fields2': 'f51,f52,f53,f54,f55,f56,f57'})
    d = json.loads(get(f'https://push2his.eastmoney.com/api/qt/stock/kline/get?{q}'))
    return f"name={d['data']['name']} klines={d['data']['klines']}"

def em_boards():
    q = urllib.parse.urlencode({'pn': 1, 'pz': 5, 'po': 1, 'np': 1, 'fltt': 2, 'invt': 2,
        'fid': 'f3', 'fs': 'm:90+t:2', 'fields': 'f3,f6,f12,f14,f104,f105,f128,f140'})
    d = json.loads(get(f'{P}?{q}'))
    return f"total={d['data']['total']} sample={json.dumps(d['data']['diff'][:2], ensure_ascii=False)}"

def em_index():
    q = urllib.parse.urlencode({'pn': 1, 'pz': 10, 'po': 1, 'np': 1, 'fltt': 2, 'invt': 2,
        'fid': 'f3', 'fs': 'i:1.000001,i:0.399001,i:0.399006,i:1.000688,i:0.399106', 'fields': 'f2,f3,f6,f12,f14,f104,f105,f106'})
    d = json.loads(get(f'{P}?{q}'))
    return json.dumps(d['data']['diff'], ensure_ascii=False)

def tx_quotes():
    s = get('https://qt.gtimg.cn/q=sh000001,sz399001,sz399006,sh000688,sh600522', encoding='gbk')
    return s.split('\n')[0][:260].strip()

def em_mkt_flow():
    q = urllib.parse.urlencode({'secid': '1.000001', 'secid2': '0.399001', 'klt': 1, 'fields1': 'f1,f2,f3,f4',
        'fields2': 'f51,f52,f53,f54,f55,f56', 'lmt': 120})
    d = json.loads(get(f'https://push2his.eastmoney.com/api/qt/stock/fflow/kline/get?{q}'))
    k = d['data']['klines']
    return f"n={len(k)} last={k[-1]}"

if __name__ == '__main__':
    for name, fn in [('em_index', em_index), ('em_all_stocks', em_all_stocks), ('em_zt_pool', em_zt_pool),
                     ('em_trends', em_trends), ('em_kline', em_kline), ('em_boards', em_boards),
                     ('tx_quotes', tx_quotes), ('em_mkt_flow', em_mkt_flow)]:
        probe(name, fn)
