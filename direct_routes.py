"""Bounded public discovery routes. Third-party backups never impersonate a failed publisher."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
import re
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

TRIM='games_handhelds-trimui'
SONY='audio-sony-audio'
PRODUCT=re.compile(r'/pages/trimui-(?:brick|smart|model|flip|pro)[a-z0-9-]*/?$',re.I)
HOME='https://trimui.com/'
SONY_JP='https://www.sony.jp/headphone/whatsnew/'
SITEMAP=HOME+'sitemap.xml'
API=HOME+'products.json?limit=100'
FEEDS={
    TRIM:'https://trimui.com/blogs/news.atom',
    'pc_ai-google-ai':'https://blog.google/innovation-and-ai/technology/ai/rss/',
    'pc_ai-samsung-semiconductor':'https://news.samsung.com/global/feed',
    'pc_ai-intel':'https://newsroom.intel.com/feed/',
    'motorsport-planetf1':'https://www.planetf1.com/feed',
}
# ID, publisher, URL and topic filter for coverage by an independent newsroom.
BACKUPS={
    'audio-headfonics':('audio-headfonesty','Headphonesty','https://www.headphonesty.com/feed/',
                        r'\b(?:iem[s]?|in.ear|earbuds?|earphones?|headphones?|dac|amplifier)\b'),
    'pc_ai-reuters-ai':('pc_ai-wired-ai','WIRED AI','https://www.wired.com/feed/tag/ai/latest/rss',r'.'),
    'motorsport-ewrc-results':('motorsport-dirtfish-wrc','DirtFish WRC','https://dirtfish.com/rally/wrc/feed/',r'.'),
}
FILTERS={
    'pc_ai-samsung-semiconductor':r'\b(?:DRAM|HBM\w*|SSD|NAND|foundry|semiconductor\w*|LPDDR\w*|Exynos|GDDR\w*)\b',
    TRIM:r'\b(?:brick|smart|handheld|console|model s)\b',
}


def host(url):
    return (urlsplit(url).hostname or '').lower().removeprefix('www.')


def listing(src,stamp,endpoint,links):
    from collector import canonical_url,stable_id
    seen={}
    for url,title in links:
        url=canonical_url(url)
        title=' '.join(title.split())[:250]
        if not url or len(title)<4 or host(url)!=host(endpoint):
            continue
        seen[url]=dict(id=stable_id(url,src['group']),group=src['group'],topic=src['topic'],
            source_id=src['id'],source=src['label'],source_role=src['role'],title=title,url=url,
            publisher=src['label'],description='',published_utc=None,date_jst=None,
            timestamp_basis='listing_seen',link_role='listing_candidate',first_seen_utc=stamp,
            listing_endpoint=endpoint)
    if not 0<len(seen)<=250:
        raise ValueError('no usable product or announcement links')
    return list(seen.values())


def page(src,stamp,url,fetch):
    data,final=fetch(url,accept='text/html')
    if host(final)!=host(url):
        raise ValueError('unexpected site')
    soup=BeautifulSoup(data,'html.parser')
    links=[]
    for a in soup.select('a[href]'):
        link=urljoin(final,a['href'])
        path=urlsplit(link).path
        title=a.get_text(' ',strip=True) or a.get('aria-label','')
        if url==HOME and PRODUCT.fullmatch(path):
            links.append((link,title or path.split('/')[-1].replace('-',' ')))
        elif url==SONY_JP and re.search(r'/CorporateCruise/Press/\d{6}/',path,re.I):
            links.append((link,title))
    return listing(src,stamp,url,links)


def products(src,stamp,fetch):
    raw,final=fetch(API,accept='application/json')
    if host(final)!='trimui.com':
        raise ValueError('unexpected product host')
    rows=json.loads(raw)['products']
    links=[(HOME+'products/'+p['handle'],p['title']) for p in rows[:100]
           if re.fullmatch('[a-z0-9-]+',p.get('handle','')) and
           re.search(FILTERS[TRIM],p.get('title',''),re.I)]
    return listing(src,stamp,API,links)


def sitemap(src,stamp,fetch):
    def locations(url):
        raw,final=fetch(url,accept='application/xml')
        if host(final)!='trimui.com':
            raise ValueError('unexpected sitemap host')
        root=ET.fromstring(raw)
        return [n.text.strip() for n in root.findall('./*/{*}loc') if n.text][:1000]
    urls=locations(SITEMAP)
    child=next((x for x in urls if re.fullmatch(
        r'https://(?:www\.)?trimui\.com/sitemap_pages_\d+\.xml(?:\?[^#]*)?',x)),None)
    if child:
        urls=locations(child)
    # lastmod is not a publication date. All listing paths use baseline suppression.
    return listing(src,stamp,HOME,[(x,urlsplit(x).path.rstrip('/').split('/')[-1].replace('-',' ').upper())
                                  for x in urls if PRODUCT.fullmatch(urlsplit(x).path)])


def feed(src,stamp,fetch,backup=False):
    from collector import parse_rss,validate_feed
    sid=src['id']
    if backup:
        key,label,url,pattern=BACKUPS[sid]
        src=dict(src,id=key,label=label,role='specialist',include_any=[])
    else:
        url,pattern=FEEDS[sid],FILTERS.get(sid,r'.')
    data,final=fetch(url,accept='application/rss+xml, application/atom+xml, application/xml')
    if host(final)!=host(url):
        raise ValueError('unexpected feed host')
    validate_feed(data)
    rows=parse_rss(data,dict(src,kind='rss'),stamp)
    return [r for r in rows if host(r['url'])==host(url)
            and re.search(pattern,r['title']+' '+r['description'],re.I)]


def smoke():
    from collector import fetch,now_utc
    catalog={s['id']:s for s in json.load(open('sources.json'))['sources']}
    stamp=now_utc().isoformat()
    checks=[(sid,'rss',feed,(fetch,)) for sid in FEEDS]
    checks.extend((sid,'independent',feed,(fetch,True)) for sid in BACKUPS)
    checks.extend([(TRIM,'nav',page,(HOME,fetch)),(TRIM,'sitemap',sitemap,(fetch,)),
                   (TRIM,'catalog',products,(fetch,)),(SONY,'jp',page,(SONY_JP,fetch))])
    def probe(item):
        sid,method,fn,args=item
        try:
            result=str(len(fn(catalog[sid],stamp,*args)))
        except Exception as exc:
            status=re.search(r'\b[45]\d\d\b',str(exc))
            result=type(exc).__name__+(' '+status[0] if status else '')
        return f'Route {sid} {method} {result}'
    with ThreadPoolExecutor(max_workers=4) as pool:
        for report in pool.map(probe,checks):
            print(report,flush=True)


if __name__=='__main__':
    smoke()
