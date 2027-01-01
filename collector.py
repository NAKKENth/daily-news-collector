#!/usr/bin/env python3
"""Four-lane public-source news candidate collector.
Does not claim that a feed timestamp equals the original event date or that a hit is newsworthy.
The ChatGPT editor must verify individual source links before summarizing.
"""
from __future__ import annotations

import argparse
import direct_routes as routes
import news_observe as obs
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import threading
import ipaddress
import socket
from urllib.parse import urljoin
from quality import organize, page_metadata, title_key, triage
from archive_v03 import coverage, publish, dump
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

JST = ZoneInfo('Asia/Tokyo')
UTC = timezone.utc
USER_AGENT = 'DailyNewsCandidateCollector/0.3 (public-source research, contact: repository owner)'
MAX_PER_SOURCE = 100
MAX_PAGES = 3
NEWS_LOCK = threading.Lock()
NEWS_LAST = 0.0
NEWS_PAUSE_UNTIL = 0.0
NEWS_INTERVAL = 2.0
NEWS_BLOCKED = False
NEWS_429_COUNT = 0
NEWS_RETRY_EPOCH = 0.0
ENRICH_BLOCKED_HOSTS = set()
ENRICH_HOST_LOCK = threading.Lock()
MAX_AGE_DAYS = 5
PATH_ROOT = Path(__file__).resolve().parent
TOPIC_WORDS = {
    'ai': '(AI OR Gemini OR Claude OR ChatGPT OR OpenAI OR model)',
    'smartphones': '(smartphone OR Android OR Pixel OR phone)',
    'handhelds': '(handheld OR Retroid OR AYANEO OR ANBERNIC OR Linux OR Steam Deck)',
    'racing_games': '("racing game" OR "Assetto Corsa" OR Forza OR iRacing OR Gran Turismo OR WRC OR racing)',
    'azur_lane': '("Azur Lane" OR アズールレーン)',
    'peripherals': '(controller OR wheel OR peripheral OR gamepad OR FFB)',
    'portable_dac': '(DAC OR USB audio OR headphone amp)',
    'bluetooth_dac': '(DAC OR Bluetooth OR receiver)',
    'tws': '(earbuds OR TWS OR headphones OR AirPods OR Bluetooth)',
}
TRACKER_QUERY = {'utm_source','utm_medium','utm_campaign','utm_content','utm_term','fbclid','gclid','ref','source','campaign'}
GROUP_ORDER = ('motorsport','pc_ai','games_handhelds','audio')
GROUP_TITLES = {'motorsport':'モータースポーツ','pc_ai':'PC・AI・スマートフォン','games_handhelds':'ゲーム・ハンドヘルド','audio':'オーディオ'}


def now_utc():
    return datetime.now(UTC)


def iso_utc(value):
    """Convert RSS/Atom/GitHub timestamps to UTC ISO strings; None if unknown."""
    if value is None or not str(value).strip():
        return None
    try:
        t = datetime.fromisoformat(str(value).strip().replace('Z','+00:00'))
    except (TypeError, ValueError):
        try:
            t = parsedate_to_datetime(str(value))
        except (TypeError, ValueError, IndexError):
            return None
    if t.tzinfo is None:
        return None  # no timezone: cannot assign a JST publication day safely
    return t.astimezone(UTC).isoformat(timespec='seconds')


def local_day(iso):
    if not iso:
        return None
    return datetime.fromisoformat(iso).astimezone(JST).strftime('%Y-%m-%d')


def canonical_url(url):
    if not isinstance(url,str):
        return ''
    p = urlparse(url.strip())
    if p.scheme not in ('https','http') or not p.netloc:
        return ''
    host = p.netloc.lower()
    cleanq = [(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if k.lower() not in TRACKER_QUERY and not k.lower().startswith('utm_')]
    path = re.sub('/+', '/', p.path).rstrip('/') or '/'
    return urlunparse((p.scheme,host,path,'',urlencode(cleanq),'')).strip()


def stable_id(url, group=""):
    # Same story can legitimately be relevant to multiple independent briefing lanes.
    return hashlib.sha256((group+"|"+canonical_url(url)).encode('utf-8')).hexdigest()[:24]


def node_text(el, *names):
    for n in names:
        v = el.findtext(n)
        if v and v.strip():return v.strip()
    # RDF/RSS 1.0 titles and links are commonly namespace-qualified.
    local_names={x.rsplit('}',1)[-1] for x in names}
    for child in el:
        if child.tag.rsplit('}',1)[-1] in local_names and child.text and child.text.strip():
            return child.text.strip()
    return ''


def simplify_html(s,limit=350):
    t = BeautifulSoup(s or '', 'html.parser').get_text(' ', strip=True)
    return re.sub(r'\s+', ' ', t).strip()[:limit]


def parse_rss(xml_bytes, source, retrieved_at):
    """Parse RSS 2.0 or Atom safely; do not fetch external entities."""
    root = ET.fromstring(xml_bytes)
    name = root.tag.rsplit('}',1)[-1].lower()
    found=[]
    if name == 'rss' or name=='rdf':
        elems=[el for el in root.iter() if el.tag.rsplit('}',1)[-1]=='item']
        for el in elems[:500]:
            title=simplify_html(node_text(el,'title'),250)
            link=node_text(el,'link')
            if not link:
                guid=el.find('guid')
                link=(guid.text or '').strip() if guid is not None else ''
            published=iso_utc(node_text(el,'pubDate','{http://purl.org/dc/elements/1.1/}date'))
            description=node_text(el,'description','{http://purl.org/rss/1.0/modules/content/}encoded')
            pub_el=el.find('source')
            publisher=(pub_el.text or '').strip() if pub_el is not None else source['label']
            found.append((title,link,published,description,publisher,'source_feed_published'))
    elif name=='feed':
        ns='{http://www.w3.org/2005/Atom}'
        for el in root.findall(ns+'entry')[:500]:
            title=simplify_html(node_text(el,ns+'title'),250)
            links=el.findall(ns+'link')
            link=next((x.attrib.get('href','') for x in links if x.attrib.get('rel','alternate')=='alternate'), '') or next((x.attrib.get('href','') for x in links if x.attrib.get('rel','') in ('','alternate')),'')
            published=iso_utc(node_text(el,ns+'published'))
            updated=iso_utc(node_text(el,ns+'updated'))
            if not published and updated: published=updated
            description=node_text(el,ns+'summary',ns+'content')
            found.append((title,link,published,description,source['label'],'source_feed_published' if node_text(el,ns+'published') else 'source_feed_updated'))
    else:
        raise ValueError('not an RSS/Atom feed: '+name)

    result=[]
    for title,url,published,description,publisher,basis in found:
        url=canonical_url(url)
        if not title or not url:
            continue
        include_any=source.get('include_any') or []
        if include_any and not any(w.casefold() in (title+' '+simplify_html(description)).casefold() for w in include_any):
            continue
        is_gnews=source['kind']=='news'
        item={
            'id':stable_id(url,source['group']),'group':source['group'],'topic':source['topic'],
            'source_id':source['id'],'source':source['label'],'source_role':source['role'],
            'title':title,'url':url,'publisher':publisher or source['label'],
            'description':simplify_html(description),
            'published_utc':published,'date_jst':local_day(published),
            'timestamp_basis':'google_news_index' if is_gnews else basis,
            'link_role':'discovery_link' if is_gnews else 'source_article',
            'first_seen_utc':retrieved_at,
        }
        result.append(item)
    return result


def parse_gh_releases(raw,source,retrieved_at):
    out=[]
    for rel in raw:
        if rel.get('draft'):continue
        url=rel.get('html_url','')
        ts=iso_utc(rel.get('published_at'))
        if not canonical_url(url):continue
        name=rel.get('name') or rel.get('tag_name') or 'Release'
        out.append(dict(id=stable_id(url,source['group']),group=source['group'],topic=source['topic'],source_id=source['id'],source=source['label'],source_role='developer',title=name,url=canonical_url(url),publisher=source['repository'],description=simplify_html(rel.get('body','')),published_utc=ts,date_jst=local_day(ts),timestamp_basis='github_release_published',link_role='original',first_seen_utc=retrieved_at,prerelease=bool(rel.get('prerelease'))))
    return out


def parse_gh_pulls(raw,source,retrieved_at):
    out=[]
    for pr in raw:
        merged=iso_utc(pr.get('merged_at'))
        if not merged: continue
        url=pr.get('html_url','')
        if not canonical_url(url):continue
        out.append(dict(id=stable_id(url,source['group']),group=source['group'],topic=source['topic'],source_id=source['id'],source=source['label'],source_role='developer',title='Merged PR #'+str(pr.get('number'))+': '+str(pr.get('title','')),url=canonical_url(url),publisher=source['repository'],description=simplify_html(pr.get('body','')),published_utc=merged,date_jst=local_day(merged),timestamp_basis='github_pr_merged',link_role='original',first_seen_utc=retrieved_at))
    return out


# One shared cooldown per failing host per run. A new DNS lookup must pass
# the complete public-address check before any connection is attempted.
HOST_LOCK=threading.Lock()
HOST_FAILURES=Counter()
HOST_WAIT={}

def host_pause(host, delay=0):
    with HOST_LOCK:
        HOST_FAILURES[host]+=1
        if delay or HOST_FAILURES[host]>=3:
            HOST_WAIT[host]=max(HOST_WAIT.get(host,0),time.monotonic()+max(delay,10))

def host_limits(db, *, save=False):
    # Keep long server-requested backoffs across scheduled and rescue runs.
    key='http_retry_after'
    now,mono=time.time(),time.monotonic()
    if save:
        future={h:now+end-mono for h,end in HOST_WAIT.items() if h and end>mono}
        db.execute('INSERT OR REPLACE INTO collector_state VALUES (?,?)',(key,json.dumps(future)))
    else:
        row=db.execute('SELECT value FROM collector_state WHERE key=?',(key,)).fetchone()
        for h,end in json.loads(row[0] if row else '{}').items():
            if end>now:
                HOST_WAIT[h]=mono+end-now

def safe_public_url(url):
    p=urlparse(url)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.port not in (None,80,443):raise ValueError('unsafe URL')
    # Public URLs only. Re-check each redirect, do not pass tokens to other hosts.
    for info in socket.getaddrinfo(p.hostname,p.port or (443 if p.scheme=='https' else 80),type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(info[4][0]).is_global:raise ValueError('non-public address')
    return url


def fetch(url, *, token=None, accept='*/*', is_news=False):
    global NEWS_LAST, NEWS_PAUSE_UNTIL, NEWS_BLOCKED, NEWS_429_COUNT, NEWS_RETRY_EPOCH
    last=None
    for i in range(3):
        try:
            u=url
            host=None
            for _ in range(6):
                host=urlparse(u).hostname
                wait=HOST_WAIT.get(host,0)-time.monotonic()
                if wait>0:
                    if wait>10 or not i:
                        raise RuntimeError('host cooldown: '+str(host))
                    time.sleep(wait)
                safe_public_url(u)
                headers={'User-Agent':USER_AGENT,'Accept':accept}
                if token and urlparse(u).hostname=='api.github.com':
                    headers.update(Authorization='Bearer '+token, **{'X-GitHub-Api-Version':'2022-11-28'})
                if urlparse(u).hostname=='news.google.com':
                    with NEWS_LOCK:
                        if NEWS_BLOCKED:raise ValueError('Google News deferred: rate limit/cooldown')
                        time.sleep(max(0,NEWS_LAST+NEWS_INTERVAL-time.monotonic()))
                        resp=requests.get(u,headers=headers,timeout=(6,15),allow_redirects=False,stream=True)
                        NEWS_LAST=time.monotonic()
                        if resp.status_code==429:
                            retry=resp.headers.get('Retry-After','')
                            try: delay=float(retry)
                            except ValueError:
                                try: delay=parsedate_to_datetime(retry).timestamp()-time.time()
                                except (ValueError,TypeError,OverflowError):delay=1800
                            NEWS_429_COUNT+=1; NEWS_BLOCKED=True
                            NEWS_RETRY_EPOCH=time.time()+max(1800,delay)
                        elif resp.ok:NEWS_429_COUNT=0
                else:
                    resp=requests.get(u,headers=headers,timeout=(6,15),allow_redirects=False,stream=True)
                with resp:
                    if resp.is_redirect and resp.headers.get('Location'):
                        u=urljoin(u,resp.headers['Location']);continue
                    if resp.status_code==429 and host!='news.google.com':
                        retry=resp.headers.get('Retry-After','')
                        try: delay=int(retry)
                        except ValueError:
                            try: delay=parsedate_to_datetime(retry).timestamp()-time.time()
                            except (ValueError,TypeError,OverflowError): delay=1800
                        host_pause(host,max(60,delay))
                    resp.raise_for_status()
                    chunks=[];n=0
                    for chunk in resp.iter_content(65536):
                        n+=len(chunk)
                        if n>5_000_000:raise ValueError('response over 5 MB')
                        chunks.append(chunk)
                    with HOST_LOCK:
                        HOST_FAILURES.pop(host,None)
                    return b''.join(chunks),u
            raise ValueError('too many redirects')
        except (requests.RequestException,ValueError,OSError) as e:
            last=str(e)[:250]
            status=getattr(getattr(e,'response',None),'status_code',None)
            if status in (401,403,404,410,429) or (isinstance(e,ValueError) and last!='non-public address'):break
            host_pause(host)
            if i<2:time.sleep(2**i*2)
    raise RuntimeError(last or 'request failed')


def request_data(url, *, token=None, is_json=False):
    raw,_=fetch(url,token=token,accept='application/vnd.github+json' if is_json else 'application/rss+xml, application/atom+xml, application/xml;q=0.9')
    return json.loads(raw) if is_json else raw


def validate_feed(raw):
    if ET.fromstring(raw).tag.rsplit('}',1)[-1].lower() not in ('rss','rdf','feed'):raise ValueError('not a feed')

def discover_feed(s):
    # Try explicitly configured feed, then HTML-declared RSS/Atom (not guessed URLs).
    for candidate in s.get('feed_candidates',[]):
        try:
            raw=request_data(candidate); validate_feed(raw); return raw,candidate
        except Exception:pass
    home=s.get('homepage')
    if not home:raise RuntimeError('no homepage')
    raw,final=fetch(home,accept='text/html')
    soup=BeautifulSoup(raw,'html.parser')
    links=[urljoin(final,x['href']) for x in soup.find_all('link',href=True) if x.get('type') in ('application/rss+xml','application/atom+xml','application/rdf+xml')]
    for candidate in list(dict.fromkeys(links))[:2]:
        try:
            data=request_data(candidate); validate_feed(data); return data,candidate
        except Exception:pass
    raise RuntimeError('no usable declared feed')


def direct_listing(s,retrieved_at):
    out=[];errors=[]
    for endpoint in s.get('listing_urls',[]):
        try:
            raw,final=fetch(endpoint,accept='text/html');soup=BeautifulSoup(raw,'html.parser');found={}
            host=lambda u:(urlparse(u).hostname or '').removeprefix('www.')
            for a in soup.select('a[href]'):
                if a.find_parent(['nav','footer','header']):continue
                u=canonical_url(urljoin(final,a.get('href','')));path=urlparse(u).path
                if not u or host(u)!=host(final) or u==canonical_url(final):continue
                if not (re.search(r'/(?:products?|product-page|blogs/[^/]+|news|article|post|press|press-release|detail|pages|archives)/[^/]+',path,re.I) or re.search(r'/newsinfo/\d+\.html|/\d{4}/\d{2}/|/news/[^/]+|/newsinfo/[^/]+',path,re.I) or a.find_parent('article')
                        or (s.get('alternate_index') and re.search(r'/(?:latest/article|blog|articles|collections/[^/]+/products|product|competition|results)/[^/]+|/\d{4}-\d{2}-\d{2}/?$|/\d{4}/[^/]+\.html',path,re.I))):continue
                title=simplify_html(a.get_text(' ',strip=True) or a.get('title') or a.get('aria-label') or (a.find('img') or {}).get('alt',''),250)
                if s.get('include_any') and not any(w.casefold() in (title+' '+path).casefold() for w in s['include_any']):continue
                if len(title)<5 or re.fullmatch(r'learn more|read more|view details|shop now|more|详情',title,re.I):continue
                # Store cards can have multiple links to the same product.
                # Do not let a trailing review/account/price anchor replace the
                # real product name. If only a weak anchor exists, preserve URL.
                weak=lambda t: bool(re.fullmatch(r'be the first to review|review(?:s)?|register|account|(?:from )?[$€£¥]\s*[\d,.]+|詳細|レビュー', t, re.I))
                previous=found.get(u)
                if previous and (not weak(previous['title']) and weak(title) or weak(previous['title'])==weak(title) and len(previous['title'])>=len(title)):continue
                found[u]=dict(id=stable_id(u,s['group']),group=s['group'],topic=s['topic'],source_id=s['id'],source=s['label'],source_role=s['role'],title=title,url=u,publisher=s['label'],description='',published_utc=None,date_jst=None,timestamp_basis='listing_seen',link_role='listing_candidate',first_seen_utc=retrieved_at,listing_endpoint=endpoint)
            if not found:raise ValueError('listing selector found no candidate links')
            if len(found)>500:raise ValueError('listing over 500 links; narrow selector')
            out.extend(found.values())
        except Exception as e:errors.append(endpoint+': '+str(e)[:120])
    if not out:raise RuntimeError('; '.join(errors) or 'no listing')
    return out,errors


def source_endpoint(s):
    if s['kind']=='rss':return s['feed_url']
    if s['kind']=='news':
        q=s.get('query') or 'site:'+s['domain']+' when:4d'
        # Explicit site search generates *discovery candidates* only. Google News might omit articles.
        if not s.get('query') and s['topic'] in TOPIC_WORDS:
            q+=' '+TOPIC_WORDS[s['topic']]
        locale=s.get('locale','en')
        lang,region={'ja':('ja','JP'),'de':('de','DE'),'fi':('fi','FI'),'it':('it','IT'),'zh-TW':('zh-TW','TW')}.get(locale,('en-US','US'));args={'q':q,'hl':lang,'gl':region,'ceid':region+':'+('en' if locale=='en' else lang)}
        return 'https://news.google.com/rss/search?'+urlencode(args)
    if s['kind']=='github_releases':return 'https://api.github.com/repos/'+s['repository']+'/releases?per_page=100'
    if s['kind']=='github_merged_pr':return 'https://api.github.com/repos/'+s['repository']+'/pulls?state=closed&sort=updated&direction=desc&per_page=100'
    return None


def collect_one(s,retrieved_at, token, defer_search=False):
    base={'source_id':s['id'],'group':s['group']}
    if s.get('_monitor_only'):
        return [],dict(base,status='skipped',items=0,monitor_only=True)
    if s.get('_search_only'):
        # search_pass executes the request under its normal budget and host limit.
        return [],dict(base,status='deferred',items=0,method='news',direct_methods=[],
                       errors=[],error='',hit_cap=False,search_needed=True,search_only=True)
    url=source_endpoint(s)
    if not url:return [],dict(base,status='manual',items=0)
    items=[];errors=[];methods=[];fallback_atom=False
    def add(xs,method):
        items.extend(xs);methods.append(method)
    if s['kind'].startswith('github_'):
        try:
            for page in range(1,MAX_PAGES+1):
                raw=request_data(url+'&page='+str(page),token=token,is_json=True)
                parser=parse_gh_releases if s['kind']=='github_releases' else parse_gh_pulls
                add(parser(raw,s,retrieved_at),s['kind'])
                if len(raw)<100:break
                dates=[iso_utc(x.get('updated_at') or x.get('published_at')) for x in raw]
                if all(d and datetime.fromisoformat(d)<datetime.fromisoformat(retrieved_at)-timedelta(days=MAX_AGE_DAYS) for d in dates):break
            else:errors.append('GitHub page cap reached; older rows may be missing')
        except Exception as e:
            errors.append(str(e)[:200])
            if not methods and s['kind']=='github_releases' and not s.get('_reuse_atom'):
                # Public release feed only. Never send the API token here.
                try:
                    home='https://github.com/'+s['repository']
                    rows=parse_rss(request_data(home+'/releases.atom'),dict(s,kind='rss'),retrieved_at)
                    rows=[x for x in rows if x['url'].startswith(home+'/releases/tag/')]
                    if rows:
                        add(rows,'release_atom')
                        fallback_atom=True
                except Exception as err:
                    errors.append('release feed: '+str(err)[:100])
    else:
        extra,fast,issues=routes.collect(s,retrieved_at,fetch)
        items.extend(extra)
        methods.extend(fast)
        errors.extend(issues)
        if s['kind']=='rss':
            try:
                payload=request_data(url);validate_feed(payload);add(parse_rss(payload,s,retrieved_at),'rss')
            except Exception as e:errors.append('RSS: '+str(e)[:150])
        elif s.get('direct_discovery') and not fast:
            try:
                raw,endpoint=discover_feed(s)
                add(parse_rss(raw,dict(s,kind='rss'),retrieved_at),'rss_discovered')
            except Exception as e:errors.append('direct RSS: '+str(e)[:140])
        if s.get('listing_urls') and not (s['id']==routes.TRIM and fast):
            try:
                listed,listing_errors=direct_listing(s,retrieved_at);add(listed,'listing');errors.extend('listing: '+e for e in listing_errors)
            except Exception as e:errors.append('listing: '+str(e)[:140])
        if not items and s.get('alternate_index') and s['alternate_index'] not in s.get('listing_urls',[]):
            try:
                listed,issues=direct_listing(dict(s,listing_urls=[s['alternate_index']]),retrieved_at)
                add(listed,'alternate_index')
                errors.extend(issues)
            except Exception as e:
                errors.append('alternate index: '+str(e)[:130])
        # Search is a fallback, or an explicitly requested supplement for product sources.
        needs_search='alternate_index' in methods or not methods or (not items and not any(m in ('rss','rss_discovered') for m in methods)) or s.get('search_supplement')
        if s['id'] in (routes.SONY,routes.STEAM,routes.TRIM):
            needs_search=True
        if needs_search and not defer_search:
            try:
                fallback=dict(s,kind='news'); add(parse_rss(request_data(source_endpoint(fallback)),fallback,retrieved_at),'news')
            except Exception as e:errors.append('search: '+str(e)[:160])
    if s['id'] in routes.BACKUPS and not methods:
        base['alternate_id']=routes.BACKUPS[s['id']][0]
        alternate_start=time.perf_counter()
        try:
            alt=routes.feed(s,retrieved_at,fetch,backup=True)
            items.extend(alt)
            base['alternate_source']=routes.BACKUPS[s['id']][0]

        except Exception as exc:
            base['alternate_error']=type(exc).__name__
        base['alternate_ms']=round((time.perf_counter()-alternate_start)*1000,2)
    cutoff=datetime.fromisoformat(retrieved_at)-timedelta(days=MAX_AGE_DAYS)
    items=[x for x in items if not x['published_utc'] or datetime.fromisoformat(x['published_utc'])>=cutoff]
    # Preserve richer direct observations over duplicate URLs.
    dedup={}
    for x in items:
        key=(x['url'],x.get('listing_endpoint',''))
        if key not in dedup or dedup[key]['link_role']=='discovery_link':dedup[key]=x
    items=list(dedup.values())
    if 'alternate_source' in base:
        base['alternate_items']=sum(x['source_id']==base['alternate_source'] for x in items)
    status=('failed' if not methods else ('partial' if errors else ('ok' if items else 'empty')))
    return items,dict(base,status=status,items=len(items),fallback_atom=fallback_atom,method='+'.join(dict.fromkeys(methods)) or s['kind'],errors=errors,error='; '.join(errors)[:500],hit_cap=len(items)>=MAX_PER_SOURCE,search_needed=bool(not s['kind'].startswith('github_') and needs_search),direct_methods=methods)


def enrich_item(x):
    """Resolve only normal public redirects; Google interstitials remain discovery-only."""
    x=dict(x)
    if x['timestamp_basis'].startswith('github_') or x['timestamp_basis']=='page_change_observed':return x
    old=x['url']
    host=urlparse(old).hostname
    with ENRICH_HOST_LOCK:
        if host in ENRICH_BLOCKED_HOSTS:
            x['enrichment']='deferred_host';x['enrichment_error']='previous 403 for this host in this run';return x
    try:
        raw,final=fetch(old,accept='text/html,application/xhtml+xml')
        if urlparse(final).hostname in ('news.google.com','consent.google.com','accounts.google.com'):
            x['enrichment']='unresolved_discovery';return x
        m=page_metadata(raw,final)
        # Only same-domain canonical, and never replace an article by a homepage.
        can=canonical_url(m['canonical']);f=canonical_url(final)
        if not can or urlparse(can).hostname!=urlparse(f).hostname or urlparse(can).path=='/':can=f
        if not can or urlparse(can).path=='/':x['enrichment']='not_article';return x
        x['discovery_url']=old if x['link_role']=='discovery_link' and old!=can else x.get('discovery_url')
        x['url']=can;x['id']=stable_id(can,x['group']);x['link_role']='source_article'
        x['article_published_raw']=m.get('datePublished');x['article_modified_raw']=m.get('dateModified')
        if m.get('description'):x['description']=m['description']
        if m.get('headline'):x['title']=m['headline'][:250]
        published=iso_utc(m.get('datePublished'))
        if published:
            x['published_utc']=published;x['date_jst']=local_day(published);x['timestamp_basis']='article_published'
        # A resolved Google URL with no article time keeps discovery date only.
        x['enrichment']='article_metadata' if published else 'url_only'
    except Exception as e:
        x['enrichment']='failed';x['enrichment_error']=str(e)[:160]
        if '403' in str(e):
            with ENRICH_HOST_LOCK:ENRICH_BLOCKED_HOSTS.add(host)
    return x


def connect_db(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(path)
    con.execute('PRAGMA journal_mode=DELETE')
    con.execute('''CREATE TABLE IF NOT EXISTS articles(
        id TEXT PRIMARY KEY, group_name TEXT, topic TEXT, source_id TEXT,
        source TEXT, source_role TEXT, title TEXT, url TEXT, publisher TEXT,
        description TEXT, published_utc TEXT, date_jst TEXT, timestamp_basis TEXT,
        link_role TEXT, first_seen_utc TEXT, last_seen_utc TEXT, metadata TEXT)''')
    con.execute('CREATE INDEX IF NOT EXISTS articles_day_role ON articles(date_jst,link_role)')
    con.execute('CREATE INDEX IF NOT EXISTS articles_day_url ON articles(date_jst,url)')
    con.execute('CREATE INDEX IF NOT EXISTS articles_group_date ON articles(group_name,date_jst)')
    con.execute('''CREATE TABLE IF NOT EXISTS runs(run_time_utc TEXT PRIMARY KEY, scope TEXT,
        successes INTEGER, empties INTEGER, failures INTEGER, skipped INTEGER, new_items INTEGER, status_json TEXT)''')
    con.execute('CREATE TABLE IF NOT EXISTS listing_seen(source_id TEXT,url TEXT,first_seen_utc TEXT,PRIMARY KEY(source_id,url))')
    con.execute('CREATE TABLE IF NOT EXISTS listing_baselines(source_id TEXT PRIMARY KEY,observed_utc TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS discovery_aliases(discovery_url TEXT PRIMARY KEY,article_url TEXT,matched_utc TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS search_state(source_id TEXT PRIMARY KEY,last_attempt REAL,last_success REAL,pending INTEGER)')
    con.execute('CREATE TABLE IF NOT EXISTS collector_state(key TEXT PRIMARY KEY,value TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS page_snapshots(url TEXT PRIMARY KEY, digest TEXT, observed_utc TEXT)')
    con.commit()
    return con


def insert_items(con,items,retrieved_at):
    added=0
    for i in items:
        meta={k:v for k,v in i.items() if k not in {'id','group','topic','source_id','source','source_role','title','url','publisher','description','published_utc','date_jst','timestamp_basis','link_role','first_seen_utc'}}
        row=(i['id'],i['group'],i['topic'],i['source_id'],i['source'],i['source_role'],i['title'],i['url'],i['publisher'],i['description'],i['published_utc'],i['date_jst'],i['timestamp_basis'],i['link_role'],retrieved_at,retrieved_at,json.dumps(meta,ensure_ascii=False))
        before=con.total_changes
        con.execute('''INSERT OR IGNORE INTO articles(id,group_name,topic,source_id,source,source_role,title,url,publisher,description,published_utc,date_jst,timestamp_basis,link_role,first_seen_utc,last_seen_utc,metadata)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',row)
        if con.total_changes>before:added+=1
        else:
            old,oldmeta=con.execute('SELECT timestamp_basis,metadata FROM articles WHERE id=?',(i['id'],)).fetchone()
            try:oldmeta=json.loads(oldmeta or '{}')
            except ValueError:oldmeta={}
            if 'enrichment' not in meta and oldmeta.get('enrichment'):meta={**oldmeta,**meta}
            if oldmeta.get('discovery_url') and not meta.get('discovery_url'):meta['discovery_url']=oldmeta['discovery_url']
            rank={'article_published':4,'github_release_published':4,'github_pr_merged':4,'source_feed_published':3,'source_feed_updated':2,'google_news_index':1,'listing_seen':0}
            if rank.get(i['timestamp_basis'],0)>=rank.get(old,0):
                con.execute('UPDATE articles SET title=?,description=?,published_utc=?,date_jst=?,timestamp_basis=?,link_role=?,metadata=?,last_seen_utc=? WHERE id=?',(i['title'],i['description'],i['published_utc'],i['date_jst'],i['timestamp_basis'],i['link_role'],json.dumps(meta,ensure_ascii=False),retrieved_at,i['id']))
            else:con.execute('UPDATE articles SET last_seen_utc=? WHERE id=?',(retrieved_at,i['id']))
    con.commit()
    return added


def query_group(con,group,target_date):
    con.row_factory=sqlite3.Row
    a=con.execute('''SELECT * FROM articles WHERE group_name=? AND (date_jst=? OR (date_jst IS NULL AND substr(first_seen_utc,1,10) >= ?)) ORDER BY CASE WHEN date_jst=? THEN 0 ELSE 1 END,published_utc DESC,first_seen_utc DESC''',(group,target_date,(datetime.fromisoformat(target_date)-timedelta(days=2)).date().isoformat(),target_date)).fetchall()
    result=[]
    for x in a:
        d=dict(x)
        d['date_quality']='github_event' if d['timestamp_basis'].startswith('github_') else ('feed_published' if d['timestamp_basis']=='source_feed_published' else ('discovery_index' if d['timestamp_basis']=='google_news_index' else 'unknown'))
        result.append(d)
    return result


def markdown_escape(s):
    return (s or '').replace('\\','\\\\').replace('[','\\[').replace(']','\\]').replace('\n',' ')


def row_dict(x):
    d=dict(x)
    if d.get('metadata'):
        try:d.update(json.loads(d['metadata']))
        except ValueError:pass
    d.pop('metadata',None);d['group']=d.get('group',d.get('group_name'))
    basis=d.get('timestamp_basis','')
    d['date_quality']={'article_published':'article_metadata','source_feed_published':'feed_published','source_feed_updated':'updated_only','google_news_index':'discovery_index','listing_seen':'unknown','page_change_observed':'observed_change'}.get(basis,'github_event' if basis.startswith('github_') else 'unknown')
    return d


def write_report(group,date,rows,health,out_dir):
    out_dir.mkdir(parents=True,exist_ok=True)
    rows=[row_dict(x) for x in rows];active=[x for x in rows if x.get('triage')!='exclude']
    date_rows=[x for x in active if x.get('date_jst')==date]
    unknown=[x for x in active if not x.get('date_jst')]
    def short(x):
        keys=('id','topic','title','url','source','publisher','description','published_utc','date_jst','timestamp_basis','link_role','date_quality','triage','triage_reason','possible_event_id','sources','discovery_url','article_published_raw','article_modified_raw','enrichment','enrichment_error','prerelease')
        return {k:x[k] for k in keys if k in x}
    payload={'schema_version':2,'date_jst':date,'group':group,'title':GROUP_TITLES[group],'status':'candidate_collection_only','items':[short(x) for x in date_rows],'date_unknown':[short(x) for x in unknown],'health':health}
    (out_dir/f'{group}.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    # All candidates available. Compact per-topic shards avoid context truncation; no silent cap.
    grouped=defaultdict(list)
    for x in date_rows+unknown:grouped[x['topic']].append(x)
    lines=[f'# {GROUP_TITLES[group]}｜{date} JST 候補（v0.3）','候補のみ。記事の日時・出来事・重要度は要検証。検索索引時刻・更新時刻・観測時刻は正式発表時刻ではない。',f'日付付き候補 {len(date_rows)}件／日時不明 {len(unknown)}件。全文はJSON・下記の分割ファイル。','']
    for topic,rs in sorted(grouped.items()):
        safe=re.sub(r'[^A-Za-z0-9_-]','_',topic)
        rs.sort(key=lambda x:(x.get('triage')!='priority',x.get('date_jst')!=date,x.get('link_role')=='discovery_link',x.get('title','')))
        for ix in range(0,len(rs),50):
            shard=f'{group}_{safe}_{ix//50+1}.md'
            text=[f'# {topic} / {date} / 候補 {ix+1}–{min(ix+50,len(rs))}','']
            for x in rs[ix:ix+50]:
                q=x.get('date_quality','unknown'); label='優先' if x.get('triage')=='priority' else '要確認'
                text.append(f'- [{markdown_escape(x["title"])}]({x["url"]}) — {x.get("source","")}｜{label}｜{x.get("published_utc") or "日時不明"} UTC｜{q}'+(f'｜同一話題候補 {x["possible_event_id"]}' if x.get('possible_event_id') else ''))
            (out_dir/shard).write_text('\n'.join(text)+'\n',encoding='utf-8')
            lines.append(f'- [{topic} {ix+1}–{min(ix+50,len(rs))}件]({shard})')
    (out_dir/f'{group}.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return len(date_rows)


def process_listings(db, results, health, retrieved_at):
    by_source=defaultdict(list); out=[]
    for x in results:
        if x['timestamp_basis']=='listing_seen':by_source[(x['source_id'],x.get('listing_endpoint',''))].append(x)
        else:out.append(x)
    for (sid,endpoint),rs in by_source.items():
        key=sid+'|'+endpoint if endpoint else sid
        baseline=db.execute('SELECT 1 FROM listing_baselines WHERE source_id=?',(key,)).fetchone()
        for x in rs:
            exists=db.execute('SELECT 1 FROM listing_seen WHERE source_id=? AND url=?',(key,x['url'])).fetchone()
            db.execute('INSERT OR IGNORE INTO listing_seen VALUES(?,?,?)',(key,x['url'],retrieved_at))
            if baseline and not exists:
                x['description']='公式・販売店の一覧で新たに観測したリンク。発表・発売日は未確定。'
                out.append(x)
        db.execute('INSERT OR IGNORE INTO listing_baselines VALUES(?,?)',(key,retrieved_at))
        for h in health:
            if h['source_id']==sid:h['listing_baseline_created']=not bool(baseline)
    db.commit();return out


# Ignore standalone relative-age labels only, never dates, prices or limit text.
HELP_AGE=re.compile(
    r'^(?:(?:last )?updated:?\s+(?:today|yesterday|just now|(?:about |over |less than )?'
    r'(?:an?|\d+) (?:minute|hour|day|week|month|year)s? ago)|'
    r'(?:最終更新[:：]?\s*)?\d+\s*(?:分|時間|日|週間|か月)前に更新)$',re.I)


def page_fingerprint(node,raw_text,source,previous):
    """Migrate old plain hashes in place, storing no page bodies or excerpts."""
    raw=hashlib.sha256(raw_text.encode()).hexdigest()
    if source.get('topic')!='ai':
        return raw,previous!=raw
    parts=[part for part in node.stripped_strings if not HELP_AGE.fullmatch(part)]
    body=re.sub(r'\s+',' ',' '.join(parts)).strip()
    if len(body)<100:
        body=raw_text
    content='body1:'+hashlib.sha256(body.encode()).hexdigest()
    return content,previous not in (raw,content)


def snapshot_pages(db, selected, retrieved_at):
    out=[]; health=[]
    for source in selected:
        for m in source.get('monitor_pages',[]):
            started=time.perf_counter()
            status={'source_id':source['id'],'url':m['url']}
            try:
                raw,final=fetch(m['url'],accept='text/html');soup=BeautifulSoup(raw,'html.parser');node=None
                for selector in m['selector'].split(','):
                    candidate=soup.select_one(selector.strip())
                    if candidate and len(candidate.get_text(' ',strip=True))>=100 and (not m.get('required_terms') or all(term.casefold() in candidate.get_text(' ',strip=True).casefold() for term in m['required_terms'])):
                        node=candidate;break
                if not node:raise ValueError('monitor selector not found')
                for n in node.select('script,style,nav,footer,header,button'):n.decompose()
                text=re.sub(r'\s+',' ',node.get_text(' ',strip=True)).strip()
                if len(text)<100:raise ValueError('monitor text too short')
                prev=db.execute('SELECT digest,observed_utc FROM page_snapshots WHERE url=?',(m['url'],)).fetchone()
                digest,changed=page_fingerprint(node,text,source,prev[0] if prev else None)
                if prev and changed:
                    # Change observed between scans; not a confirmed feature change or publication date.
                    link=canonical_url(m['url']);out.append(dict(id=hashlib.sha256((link+digest).encode()).hexdigest()[:24],group=source['group'],topic=source['topic'],source_id=source['id'],source=source['label'],source_role=source['role'],title=m['label']+'：ページ変更を観測（要差分確認）',url=link,publisher=source['label'],description='前回観測 '+prev[1]+' → 今回観測 '+retrieved_at+'。変更内容・発生日は未確定。',published_utc=None,date_jst=None,timestamp_basis='page_change_observed',link_role='monitor_page',first_seen_utc=retrieved_at))
                db.execute('INSERT OR REPLACE INTO page_snapshots VALUES(?,?,?)',(m['url'],digest,retrieved_at));status['status']='baseline' if not prev else 'changed' if changed else 'unchanged'
            except Exception as e:status.update(status='failed',error=str(e)[:160])
            status['ms']=round((time.perf_counter()-started)*1000,2)
            health.append(status)
    db.commit();return out,health


def fair_order(sources, search_states=None, rotation=0):
    states=search_states or {}; queues=defaultdict(list)
    for s in sources:queues[s['group']].append(s)
    for q in queues.values():
        q.sort(key=lambda s:(not states.get(s['id'],(0,0,1))[2],states.get(s['id'],(0,0,1))[0],s.get('tier')!='core',s['id']))
    order=GROUP_ORDER[rotation%4:]+GROUP_ORDER[:rotation%4];out=[]
    while any(queues.values()):
        for g in order:
            if queues[g]:out.append(queues[g].pop(0))
    return out


def search_order(sources,states,rotation,health,metrics):
    buckets=defaultdict(list)
    for src in sources:
        sid=src['id']
        tier=obs.rank(src,health.get(sid,{}),states.get(sid,(0,0,1)),metrics.get(sid,{}))
        buckets[tier].append(src)
    return [src for tier in sorted(buckets) for src in fair_order(buckets[tier],states,rotation)]


def search_pass(db,selected,health,results,retrieved_at,budget,rotation,*,ordered=False):
    global NEWS_BLOCKED, NEWS_RETRY_EPOCH
    states={r[0]:r[1:] for r in db.execute('SELECT source_id,last_attempt,last_success,pending FROM search_state')}
    hm={h['source_id']:h for h in health};pending=[s for s in selected if hm[s['id']].get('search_needed')]
    for s in selected:
        if not hm[s['id']].get('search_needed'):
            db.execute('UPDATE search_state SET pending=0 WHERE source_id=?',(s['id'],))
    attempted=0
    if not ordered:
        day=obs.local_day(retrieved_at)
        metrics=obs.aggregate(obs.history(db,day,7),day,7)
        pending=search_order(pending,states,rotation,hm,metrics)
    for s in pending:
        sid=s['id'];h=hm[sid];last,success,_=states.get(sid,(0,0,1));t=time.time()
        if NEWS_BLOCKED or attempted>=budget:
            h['search_status']='deferred_rate_limit' if NEWS_BLOCKED else 'deferred_budget'
            h['status']='partial' if h['direct_methods'] else 'deferred'
            db.execute('INSERT OR REPLACE INTO search_state VALUES (?,?,?,?)',(sid,last,success,1));continue
        attempted+=1;last=t
        started=time.perf_counter()
        try:
            fallback=dict(s,kind='news');payload=request_data(source_endpoint(fallback));validate_feed(payload);xs=parse_rss(payload,fallback,retrieved_at)
            raw_search_count=len(xs)
            cutoff=datetime.fromisoformat(retrieved_at)-timedelta(days=MAX_AGE_DAYS)
            xs=[x for x in xs if not x['published_utc'] or datetime.fromisoformat(x['published_utc'])>=cutoff]
            results.extend(xs);h['items']+=len(xs);h['hit_cap']=h['hit_cap'] or raw_search_count>=100;h['method']='+'.join(h['direct_methods']+['news']);h['search_status']='ok' if xs else 'empty';h['status']='partial' if h['errors'] else ('ok' if h['items'] else 'empty');success=t
            db.execute('INSERT OR REPLACE INTO search_state VALUES (?,?,?,0)',(sid,last,success))
        except Exception as e:
            h['search_status']='failed';h['errors'].append('search: '+str(e)[:160]);h['error']='; '.join(h['errors'])[:500];h['status']='partial' if h['direct_methods'] else 'failed'
            db.execute('INSERT OR REPLACE INTO search_state VALUES (?,?,?,1)',(sid,last,success))
        finally:
            h['search_ms']=round((time.perf_counter()-started)*1000,2)
    db.execute('INSERT OR REPLACE INTO collector_state VALUES (?,?)',('news_retry_epoch',str(NEWS_RETRY_EPOCH)))
    db.commit();return attempted


def build(scoped='all',target_date=None,root=PATH_ROOT,workers=7,enrich_limit=100,search_budget=48,*,refresh=None,gaps_only=False):
    global NEWS_BLOCKED, NEWS_RETRY_EPOCH, NEWS_LAST, NEWS_429_COUNT
    from work_prepare import noise_reason
    from focus import POLICY
    import acquisition as acq
    VERSION='0.7.1'
    import recovery_plan as rp
    clock=obs.Timing()
    ENRICH_BLOCKED_HOSTS.clear()
    HOST_WAIT.clear()
    HOST_FAILURES.clear()
    cfg=json.loads((root/'sources.json').read_text(encoding='utf-8'));all_sources=cfg['sources']
    if target_date is None:target_date=(datetime.now(JST).date()-timedelta(days=1)).isoformat()
    datetime.fromisoformat(target_date);retrieved_at=now_utc().isoformat(timespec='seconds');token=os.environ.get('GITHUB_TOKEN','')
    db=connect_db(root/'data'/'news.sqlite')
    previous_pack,previous_snap,wanted=refresh or ({},{},set())
    host_limits(db)
    cached={x[0] for x in db.execute('SELECT id FROM articles WHERE date_jst=? OR date_jst IS NULL',(target_date,))}
    saved=db.execute("SELECT value FROM collector_state WHERE key='news_retry_epoch'").fetchone()
    NEWS_RETRY_EPOCH=float(saved[0]) if saved else 0;NEWS_BLOCKED=time.time()<NEWS_RETRY_EPOCH;NEWS_LAST=0;NEWS_429_COUNT=0
    rotation=db.execute("""SELECT (count(*) + coalesce(
        (SELECT CAST(value AS INTEGER) FROM collector_state WHERE key='rotation_offset'),0))%4 FROM runs""").fetchone()[0]
    previous=db.execute('SELECT status_json FROM runs ORDER BY run_time_utc DESC LIMIT 1').fetchone()
    prior=json.loads(previous[0]) if previous else []
    retry_ids={x['source_id'] for x in prior if x['status'] in ('failed','partial','deferred') or x.get('previous_status') in ('failed','partial','deferred')}
    retry_ids.update(r[0] for r in db.execute('SELECT source_id FROM search_state WHERE pending=1'))
    selected=[s for s in all_sources if s['kind']!='manual' and (scoped=='all' or (scoped=='core' and s['tier']=='core') or s['id'] in retry_ids)]
    if refresh:
        selected=[s for s in selected if s['id'] in wanted]
        if not selected:
            raise ValueError('No eligible sources in requested subset')
        selected=rp.retry_routes(previous_pack,selected,datetime.fromisoformat(retrieved_at),gaps_only=gaps_only)
    # Bootstrap v0.2 failures as pending before the first new run.
    for sid in retry_ids:db.execute('INSERT OR IGNORE INTO search_state VALUES (?,?,?,?)',(sid,0,0,1))
    db.commit()
    results=[];health=[]
    held=acq.supplemental_sources(db,time.time())
    clock.mark('sqlite_prepare')
    with ThreadPoolExecutor(max_workers=max(1,min(workers,8))) as pool:
        fx_task=pool.submit(acq.exchange,requests.get,target_date) if os.getenv('GITHUB_ACTIONS')=='true' else None
        for f in as_completed([pool.submit(obs.timed_collect,collect_one,acq.routes(s,held),retrieved_at,token,True) for s in fair_order(selected,rotation=rotation)]):
            items,h=f.result();results.extend(items);health.append(h)
    clock.mark('direct_parallel')
    acq.supplemental_sources(db,time.time(),health)
    for s in all_sources:
        if s['id'] not in {x['id'] for x in selected}:health.append({'source_id':s['id'],'group':s['group'],'status':'manual' if s['kind']=='manual' else 'skipped','items':0})
    # Retry list is persisted by source; do not discard last known failure just because scope skipped it.
    prior_map={x['source_id']:x for x in prior}
    for h in health:
        if h['status']=='skipped' and h['source_id'] in prior_map:h['previous_status']=prior_map[h['source_id']].get('previous_status',prior_map[h['source_id']]['status'])
    early=reused=0
    if not refresh and scoped=='all' and search_budget==64:
        from prefetch import reuse
        early,reused=reuse(db,target_date,datetime.fromisoformat(retrieved_at),selected,health,results)
    # A reachable backup with no dated match does not cover the requested day.
    today_hits=Counter(x['source_id'] for x in results if x.get('date_jst')==target_date)
    for h in health:
        if 'alternate_source' in h:
            h['alternate_target_items']=today_hits[h['alternate_source']]
    search_sources=[s for s in selected if not s.get('_monitor_only')]
    clock.mark('prefetch_reuse')
    searched=search_pass(db,search_sources,health,results,retrieved_at,search_budget-early,rotation)
    clock.mark('google_news')
    results=process_listings(db,results,health,retrieved_at)
    clock.mark('listing_baselines')
    monitored,monitor_health=snapshot_pages(db,selected,retrieved_at)
    clock.mark('monitor_pages')
    fresh_monitors=monitor_health
    results.extend(monitored)
    observed={x['id'] for x in results}
    attempted=[x for x in health if x['status'] not in ('manual','skipped')]
    attempt_health=health
    if refresh:
        health=rp.merge_health(previous_pack['source_health'],health,'source_id')
        monitor_health=rp.merge_health(previous_pack.get('monitor_health',[]),monitor_health,'url')
    added=insert_items(db,results,retrieved_at)
    # Enrich target-day and unknown candidates with fair per-group round-robin. Persist raw observations first.
    db.row_factory=sqlite3.Row
    clock.mark('sqlite_insert')
    candidates=[row_dict(x) for x in db.execute('SELECT * FROM articles WHERE date_jst=? OR (date_jst IS NULL AND first_seen_utc>=?)',(target_date,(datetime.fromisoformat(target_date)-timedelta(days=2)).date().isoformat()))]
    # Match exact title to a direct observation on the configured publisher domain. Look
    # across adjacent days to correct index timestamps. Never fabricate an article URL.
    by_title=defaultdict(list);by_signature=defaultdict(list)
    for r in db.execute("SELECT * FROM articles WHERE date_jst BETWEEN ? AND ? AND link_role='source_article'",((datetime.fromisoformat(target_date)-timedelta(days=2)).date().isoformat(),(datetime.fromisoformat(target_date)+timedelta(days=2)).date().isoformat())):
        y=row_dict(r);by_title[title_key(y)].append(y);by_signature[acq.signature(y)].append(y)
    domains={s['id']:s.get('domain','').lower().removeprefix('www.') for s in all_sources}
    mapped=[];alias_urls=set()
    for x in candidates:
        if x['link_role']!='discovery_link':continue
        domain=domains.get(x.get('source_id'),'');key=title_key(x)
        def matches_site(y):
            host=(urlparse(y['url']).hostname or '').lower().removeprefix('www.')
            return bool(domain and (host==domain or host.endswith('.'+domain))) or bool(x.get('publisher') and y.get('publisher','').casefold()==x['publisher'].casefold())
        matches=[y for y in by_title.get(key,[]) if len(key)>=20 and matches_site(y) and acq.signature(x)==acq.signature(y)]
        if not matches:
            ref=acq.match(x,by_signature.get(acq.signature(x),()),domain)
            if ref: matches=[ref]
        if len({y['url'] for y in matches})==1:
            y=max(matches,key=lambda z:(z['timestamp_basis']=='article_published',len(z.get('description',''))))
            db.execute('INSERT OR REPLACE INTO discovery_aliases VALUES (?,?,?)',(x['url'],y['url'],retrieved_at));alias_urls.add(x['url'])
            z=dict(y,discovery_url=x['url'],enrichment='feed_title_match');mapped.append(z)
    db.commit()
    clock.mark('identity_match')
    # Preserve original discovery URLs; exact matches are suppressed only in curated view.
    enriched=[];queues=defaultdict(list);already=alias_urls
    detail_sources={s['id'] for s in selected if not s.get('_monitor_only') and not s.get('_search_only')}
    for x in candidates:
        if refresh and x.get('source_id') not in detail_sources:continue
        t=triage(x)
        if t['triage']=='exclude' or noise_reason(x) or (x['timestamp_basis'].startswith('github_') or x['timestamp_basis']=='page_change_observed') or x['url'] in already or x.get('enrichment') in ('article_metadata','url_only','feed_title_match','unresolved_discovery'):continue
        if x['link_role']=='discovery_link':continue  # do not spend discovery quota trying opaque Google links
        queues[t['group']].append((t['triage']!='priority',x))
    for q in queues.values():q.sort(key=lambda z:(z[1].get('enrichment_attempted_at',''),z[0],z[1].get('url','')))
    cooling=acq.cooldowns(db,time.time())
    chosen=[];host_counts=Counter();deferred=Counter()
    while len(chosen)<enrich_limit and any(queues.values()):
        for g in GROUP_ORDER[rotation:]+GROUP_ORDER[:rotation]:
            if queues[g] and len(chosen)<enrich_limit:
                x=queues[g].pop(0)[1];host=urlparse(x['url']).hostname
                if host in cooling:
                    deferred[host]+=1;continue
                if host_counts[host]<6:chosen.append(x);host_counts[host]+=1
    # A serial batch per hostname stops repeated 403 requests while other hosts run concurrently.
    per_host=defaultdict(list)
    for x in chosen:per_host[urlparse(x['url']).hostname].append(x)
    clock.mark('enrichment_selection')
    with ThreadPoolExecutor(max_workers=4) as pool:
        for batch in pool.map(lambda xs:[enrich_item(x) for x in xs],per_host.values()):enriched.extend(batch)
    clock.mark('metadata_enrichment')
    host_limits(db,save=True)
    acq.cooldowns(db,time.time(),ENRICH_BLOCKED_HOSTS)
    for x in enriched:x['enrichment_attempted_at']=retrieved_at
    insert_items(db,enriched,retrieved_at)
    # The combined export stays 'all', but prefetch must only learn from a full pass.
    run_scope='incremental' if refresh else scoped
    db.execute('INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?)',(retrieved_at,run_scope,sum(h['status']=='ok' for h in attempt_health),sum(h['status']=='empty' for h in attempt_health),sum(h['status'] in ('failed','partial') for h in attempt_health),sum(h['status'] in ('skipped','manual') for h in attempt_health),added,json.dumps(attempt_health,ensure_ascii=False)));db.commit()
    clock.mark('sqlite_update')
    rows=[row_dict(x) for x in db.execute('SELECT * FROM articles WHERE date_jst=? OR (date_jst IS NULL AND first_seen_utc>=?)',(target_date,(datetime.fromisoformat(target_date)-timedelta(days=2)).date().isoformat()))]
    # If verified metadata moved a candidate to another day, suppress its stale discovery copy too.
    resolved={row_dict(x).get('discovery_url') for x in db.execute("SELECT * FROM articles WHERE last_seen_utc>=?",((datetime.fromisoformat(target_date)-timedelta(days=5)).date().isoformat(),)) if row_dict(x).get('enrichment') in ('article_metadata','url_only','feed_title_match')}
    resolved.update(r[0] for r in db.execute('SELECT discovery_url FROM discovery_aliases'))
    active,raw=organize([x for x in rows if x['url'] not in resolved])
    clock.mark('dedup_classify')
    report=root/'data'/'latest';report.mkdir(parents=True,exist_ok=True)
    for stale in report.glob('*.md'):
        if any(stale.name.startswith(g+'_') for g in GROUP_ORDER):stale.unlink()
    counts={};audit={}
    (report/'triage_audit.json').write_text(json.dumps([{'id':x['id'],'group':x['group'],'topic':x['topic'],'title':x['title'],'url':x['url'],'triage':x['triage'],'reason':x['triage_reason']} for x in active if x['triage']=='exclude'],ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    for group in GROUP_ORDER:
        hs=[x for x in health if x['group']==group];stat=dict(Counter(x['status'] for x in hs))
        gr=[x for x in active if x['group']==group]
        counts[group]=write_report(group,target_date,gr,stat,report)
        audit[group]=dict(Counter(x['triage'] for x in gr))
    # Keep raw candidate database, publish short audit instead of full page content.
    state={'schema_version':2,'collector_version':VERSION,'search_attempted':searched,'early_attempted':early,'early_reused':reused,'total_search_attempted':early+searched,'search_budget':search_budget,'search_deferred':sum(h.get('search_status','').startswith('deferred') for h in health),'pending_search_total':db.execute('SELECT count(*) FROM search_state WHERE pending=1').fetchone()[0],'google_retry_after_utc':datetime.fromtimestamp(NEWS_RETRY_EPOCH,UTC).isoformat() if NEWS_BLOCKED else None,'enrichment_errors':[{'url':x['url'],'error':x.get('enrichment_error','')} for x in enriched if x.get('enrichment')=='failed'],'generated_at_utc':retrieved_at,'target_date_jst':target_date,'scope':scoped,'catalog_sources':len(all_sources),'attempted_sources':len(selected),'status_counts':dict(Counter(x['status'] for x in health)),'new_unique_articles':added,'candidates_per_group':counts,'triage_counts':audit,'raw_target_rows':len(rows),'curated_rows':len(active),'enrichment_attempted':len(chosen),'enrichment_counts':dict(Counter(x.get('enrichment','unknown') for x in enriched+mapped)),'overall_status':'partial' if any(x['status'] in ('failed','partial','skipped','deferred') for x in health) or any(x['status']=='failed' for x in monitor_health) else 'sources_fetched_not_fact_checked','monitor_health':monitor_health,'source_health':sorted(health,key=lambda x:x['source_id'])}
    state.update(selection_policy=POLICY,detail_deferred=dict(deferred))
    now=datetime.fromisoformat(retrieved_at)
    state['pass_kind']=run_scope
    state['refresh_ids']=sorted(wanted)
    state['final_scan']=bool(previous_pack.get('final_scan') or (refresh and not gaps_only and now.astimezone(JST).hour>=15))
    last=previous_pack.get('last_incremental_utc') or previous_pack.get('generated_at_utc')
    state['last_incremental_utc']=retrieved_at if not last or (not gaps_only and now-rp.utc(last)>=timedelta(hours=3)) else last
    state['github_failures']=rp.github_failures(health)
    urgent,gaps=rp.outstanding(state,all_sources)
    state['recheck']={'urgent':len(urgent),'pending':len(gaps)}
    if previous_pack.get('fx'): state['fx']=previous_pack['fx']
    if fx_task and (fx := fx_task.result()):
        state['fx']=fx
    cov=coverage(db,attempt_health,retrieved_at)
    dump(report/'coverage.json',cov)
    state['successful_route_24h']=cov['successful_route_24h']
    clock.mark('reports')
    state['recovery_counts']=publish(db,root/'data',target_date,retrieved_at,resolved,row_dict,organize,write_report,health)
    clock.mark('recovery')
    # v0.4 optional Work candidate pack; existing collection remains usable on failure.
    try:
        from work_v04 import publish_pack
        state['work_preflight']=publish_pack(report,state)
    except Exception as exc:
        state['work_preflight']={'status':'failed','error':type(exc).__name__}
        # Never leave an old success marker looking like the new pack.
        try:
            (report/'work_v04').mkdir(exist_ok=True)
            dump(report/'work_v04'/'index.json',{'status':'failed','date_jst':target_date,'generated_at_utc':retrieved_at})
        except OSError:
            pass
        print('Work preflight failed:', type(exc).__name__, file=sys.stderr)
    clock.mark('legacy_pack')
    # The new Work consumer has its own dated snapshot and manifest entry.
    try:
        from work_four_domains import archive_path, publish_pack as publish_four_domains
        state['work_four_domains'] = publish_four_domains(report, state, all_sources, root / archive_path(target_date))
    except Exception as exc:
        state['work_four_domains'] = {'status': 'failed', 'date_jst': target_date,
                                      'generated_at_utc': retrieved_at, 'error': type(exc).__name__}
        print('Work four-domain pack failed:', type(exc).__name__, str(exc), file=sys.stderr)
    clock.mark('four_domain_pack')
    if state['work_four_domains']['status']=='candidate_routing_only':
        folder=root/archive_path(target_date)
        index=json.loads((folder/'index.json').read_text())
        current={k:json.loads((folder/(k+'_audit.json')).read_text())['candidates'] for k in rp.DOMAINS}
        state['measurements']=rp.measure(current,previous_snap.get('current',{}),index,cached,observed)
        try:
            perf=obs.record(db,retrieved_at,attempted,results,current,index,cached,fresh_monitors)
        except (sqlite3.Error,ValueError,KeyError,TypeError) as error:
            # Quality telemetry must not invalidate an otherwise usable package.
            state['metrics_error']=type(error).__name__
            print('::warning::Source metrics unavailable',type(error).__name__)
            perf={'7d':{},'30d':{}}
        state['repeated_failures']={k:v['consecutive_errors'] for k,v in perf['30d'].items()
                                    if v['consecutive_errors']>=3}
        state['route_change']=dict(before=obs.coverage(previous_pack.get('source_health',[])),
                                   after=obs.coverage(health))
        clock.mark('quality')
        state['timing']=clock.report(attempted)
        if os.getenv('GITHUB_ACTIONS')=='true' and root==PATH_ROOT:
            (root/'source-performance.json').write_text(json.dumps(dict(asof=retrieved_at,windows=perf,error=state.get('metrics_error'))))
            stats={k:state[k] for k in ('target_date_jst','generated_at_utc','pass_kind','measurements','recheck','github_failures','attempted_sources','search_attempted','status_counts')}
            stats.update(timing=state['timing'],route_change=state['route_change'],
                         repeated_failures=state['repeated_failures'])
            stats['triage_counts']=audit
            stats['attempt_github_failures']=rp.github_failures(attempted)
            stats['attempt_status']={h['source_id']:h['status'] for h in attempted}
            stats['error_counts']=dict(Counter('non-public address' if 'non-public address' in h.get('error','') else h.get('search_status') or 'other' for h in attempted if h.get('errors') or h['status']=='deferred'))
            (root/'collection-quality.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2))
    (report/'manifest.json').write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (report/'README.md').write_text('# 前日ニュース候補 '+target_date+' JST｜v'+VERSION+'\n\n'+'\n'.join(f'- [{GROUP_TITLES[g]}]({g}.md)：{c}件' for g,c in counts.items())+'\n\n候補であり確認済みニュースではありません。manifest.jsonで収集状態を確認。\n',encoding='utf-8')
    db.close();print(json.dumps({k:v for k,v in state.items() if k!='source_health'},ensure_ascii=False,indent=2));return state


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--scope',choices=['core','all','retry','supplement'],default='all')
    p.add_argument('--date',help='Target JST day YYYY-MM-DD (default: yesterday JST)')
    p.add_argument('--workers',type=int,default=7)
    p.add_argument('--enrich-limit',type=int,default=80,help='Max candidate article fetches per run')
    p.add_argument('--search-budget',type=int,default=48,help='Max Google News requests per run; deferred sources retained')
    args=p.parse_args()
    import recovery_plan as rp
    refresh=None
    gaps_only=False
    scheduled=os.environ.get('GITHUB_EVENT_NAME')=='schedule' and os.environ.get('SCHEDULE')
    if (scheduled or args.scope=='supplement') and args.date:
        from morning_schedule import choose, discovery_slot
        now = now_utc()
        if scheduled == '11 15 * * *':
            mode = discovery_slot(now)
            if mode == 'prefetch':
                from prefetch import run
                obs.decision('prefetch')
                print(run(args.date))
                return
            if mode == 'skip':
                obs.decision('late_discovery')
                print('Discovery slot missed the morning window')
                return
        expected=now.astimezone(JST).date()-timedelta(days=1)
        if rp.utc_clock(expected,5,35)<=now<rp.utc_clock(expected,6,0):
            obs.decision('closed')
            print('Morning collection closed')
            return
        base=rp.baseline(PATH_ROOT,expected,now)
        if args.scope=='supplement':
            from external_start import inside_window
            if not base or not inside_window(expected,now) or args.date!=str(expected):
                obs.decision('ineligible')
                print('Supplement no longer eligible')
                return
        if base and args.date==str(expected):
            gaps_only=rp.late_morning_slot(scheduled,expected,now)
            if gaps_only:
                print('Delayed morning slot: only unresolved routes are eligible')
            wanted=rp.plan(base[0],json.loads((PATH_ROOT/'sources.json').read_text())['sources'],
                           now,gaps_only=gaps_only)
            if not wanted:
                obs.decision('late_no_gaps_or_cooldown' if gaps_only else 'no_work_or_cooldown')
                print('No outstanding work, cooldown or duplicate slot')
                return
            refresh=(*base,wanted)
            # The export covers all routes from the verified base plus this pass.
            args.scope='all'
            args.search_budget=min(32,len(wanted))
            args.enrich_limit=40
            print('Incremental sources:',len(wanted))
        elif base or (args.date!=str(expected) and now>=rp.utc_clock(expected,5,35)):
            obs.decision('obsolete')
            print('Obsolete date, keeping the current published snapshot')
            return
        else:
            plan = choose(PATH_ROOT,now,args.date,args.scope,args.search_budget,args.enrich_limit)
            if plan is None:
                obs.decision('redundant')
                print('Skipped obsolete or redundant slot after successful morning collection')
                return
            args.date,args.scope,args.search_budget,args.enrich_limit = plan
    elif args.scope=='supplement':
        p.error('supplement requires a target date')
    obs.decision('incremental' if refresh else args.scope)
    start=time.perf_counter()
    state=build(args.scope,args.date,PATH_ROOT,args.workers,args.enrich_limit,max(0,min(80,args.search_budget)),refresh=refresh,gaps_only=gaps_only)
    built=time.perf_counter()
    if refresh:
        # A corrupt rebuild must never become the next baseline.
        if not rp.baseline(PATH_ROOT,datetime.fromisoformat(args.date).date(),now_utc()):
            raise ValueError('Incomplete incremental package')
    if os.environ.get('GITHUB_ACTIONS') == 'true':
        from state_maintenance import maintain
        validated=time.perf_counter()
        maintain(PATH_ROOT/'data',state['target_date_jst'])
        end=time.perf_counter()
        obs.update_file(wall_ms=round((end-start)*1000,2),build_ms=round((built-start)*1000,2),
                        validation_ms=round((validated-built)*1000,2) if refresh else None,
                        maintenance_ms=round((end-validated)*1000,2))

if __name__=='__main__':main()
