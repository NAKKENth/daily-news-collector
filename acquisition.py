"""Small, bounded additions to the existing acquisition pass."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import json
import re
from unicodedata import normalize
from urllib.parse import urlsplit
from xml.etree import ElementTree

from quality import clean_title

FEEDS = {
    'pc_ai-nvidia':'https://blogs.nvidia.com/feed/',
    'pc_ai-microsoft-windows':'https://blogs.windows.com/windowsexperience/feed/',
    'pc_ai-sk-hynix':'https://news.skhynix.com/feed/',
}
ECB = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml'

def with_feed(s):
    if s['kind']=='news' and s['id'] in FEEDS:
        return dict(s,direct_discovery=True,feed_candidates=[FEEDS[s['id']]],search_supplement=True)
    return s

def signature(row):
    # Only normalize typography and separators. Preserve numbers, +, %, and currency.
    t=normalize('NFKC',clean_title(row)).casefold()
    t=re.sub(r"(?<=\w)['’](?=\w)",'',t)
    return re.sub(r'[\s:：/|“”"‘’「」『』‐‑–—\-]+','',t).strip('。!?')

def match(row, pool, domain):
    key=signature(row)
    if len(key)<14 or not row.get('date_jst'):
        return None
    hits={}
    for ref in pool:
        host=(urlsplit(ref['url']).hostname or '').removeprefix('www.')
        if not domain or not (host==domain or host.endswith('.'+domain)):
            continue
        if ref.get('timestamp_basis') not in ('source_feed_published','article_published'):
            continue
        if abs((date.fromisoformat(row['date_jst'])-date.fromisoformat(ref['date_jst'])).days)>1:
            continue
        if signature(ref)==key:
            hits[ref['url']]=ref
    return next(iter(hits.values())) if len(hits)==1 else None

def cooldowns(db, now, blocked=()):
    row=db.execute("SELECT value FROM collector_state WHERE key='detail_cooldown'").fetchone()
    until={k:v for k,v in json.loads(row[0] if row else '{}').items() if v>now}
    until.update({host:now+6*3600 for host in blocked if host})
    db.execute("INSERT OR REPLACE INTO collector_state VALUES ('detail_cooldown',?)",(json.dumps(until),))
    db.commit()
    return set(until)

def rates(xml, day):
    target=date.fromisoformat(day)
    snapshots={}
    for node in ElementTree.fromstring(xml).iter():
        if not node.get('time'): continue
        d=date.fromisoformat(node.get('time'))
        if not target-timedelta(days=7)<=d<=target: continue
        amounts={'EUR':Decimal(1)}
        for c in node:
            if c.get('currency') not in ('JPY','USD','GBP','CNY','HKD','KRW','AUD','CAD','SGD','CHF'):continue
            amount=Decimal(c.attrib['rate'])
            if not amount.is_finite() or not Decimal('.0001')<amount<Decimal('1000000'):
                raise ValueError('Invalid exchange rate')
            amounts[c.get('currency')]=amount
        if 'JPY' in amounts and 'USD' in amounts:
            snapshots[d]={k:str((amounts['JPY']/v).quantize(Decimal('0.0001'))) for k,v in amounts.items() if k!='JPY'}
    if snapshots:
        d=max(snapshots)
        return {'day':str(d),'source':ECB,'jpy':snapshots[d]}

def exchange(get, day):
    # One shared snapshot; no stale or guessed rate on failure.
    try:
        r=get(ECB,timeout=(2,4),allow_redirects=False)
        if r.status_code==200 and len(r.content)<1000000:
            return rates(r.content,day)
    except (OSError,ValueError,KeyError,ElementTree.ParseError,InvalidOperation):
        pass
    return None

def supplemental_sources(db, when, health=()):
    """Remember broken optional feeds without suspending their regular searches."""
    key='optional_rss_resume'
    row=db.execute('SELECT value FROM collector_state WHERE key=?',(key,)).fetchone()
    cooldown={s:v for s,v in json.loads(row[0] if row else '{}').items() if v>when}
    for h in health:
        if h['source_id'] in FEEDS and any(str(e).startswith('direct RSS:') for e in h.get('errors',[])):
            cooldown[h['source_id']]=when+86400
    db.execute('INSERT OR REPLACE INTO collector_state VALUES (?,?)',(key,json.dumps(cooldown)))
    db.commit()
    return set(cooldown)

# Reuse the catalog's vetted sites. An undated listing only becomes a discovery
# hint after a baseline exists. Never reinterpret it as a publication.
INDEXES = {
    'motorsport-formula-1-official':'https://www.formula1.com/en/latest',
    'motorsport-super-gt-official':'https://supergt.net/news',
    'motorsport-racer':'https://racer.com/',
    'motorsport-autosport-web':'https://www.as-web.jp/',
    'motorsport-ewrc-results':'https://www.ewrc-results.com/',
    'pc_ai-artificial-analysis':'https://artificialanalysis.ai/blog',
    'pc_ai-openai-help':'https://help.openai.com/en/collections/3742473-chatgpt',
    'pc_ai-reuters-ai':'https://www.reuters.com/technology/artificial-intelligence/',
    'audio-headfonics':'https://headfonics.com/',
    'audio-sony-audio':'https://www.sony.com/en/SonyInfo/News/Press/',
    'audio-technics':'https://www.technics.com/global/news.html',
    'audio-moondrop':'https://moondroplab.com/en/products',
    'games_handhelds-trimui':'https://www.trimui.com/collections/all',
}
FEEDS.update({
    'motorsport-formula-1-official':'https://www.formula1.com/en/latest/all.xml',
    'motorsport-racer':'https://racer.com/feed/',
    'motorsport-autosport-web':'https://www.as-web.jp/feed',
})

def routes(s, held):
    result=s if s['id'] in held else with_feed(s)
    if s['id'] in INDEXES:
        result=dict(result,alternate_index=INDEXES[s['id']])
    return result
