"""Lossless candidate routing for motorsport Work; no network or AI calls."""
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from zoneinfo import ZoneInfo
import hashlib
import html
import json
import re
import unicodedata

TOPICS = ('F1', 'WRC', 'WEC', 'Super GT', 'Super Formula', 'IndyCar', 'NASCAR', 'Dakar', 'other_motorsport')
IMPORTANT = re.compile(r'角田|岩佐|tsunoda|iwasa|WRC\s?27|Rally\s?One|レギュレーション|規則|裁定|契約|移籍|参戦|撤退|appeal|verdict|regulat|rulebook|champion|contract|signs|driver lineup|engine freeze|power unit|race result|次世代|新型|決勝|予選', re.I)
TRACKING = {'fbclid', 'gclid', 'mc_cid', 'mc_eid'}
JST = ZoneInfo('Asia/Tokyo')


def clean(s):
    return re.sub(r'\s+', ' ', html.unescape(str(s or ''))).strip()


def norm(s):
    return re.sub(r'[^\w]+', ' ', unicodedata.normalize('NFKC', clean(s)).casefold()).strip()


def title(x):
    t = clean(x.get('title'))
    if x.get('link_role') == 'discovery_link':
        for name in (x.get('publisher'), x.get('source')):
            suffix = ' - ' + clean(name)
            if name and t.casefold().endswith(suffix.casefold()):
                return t[:-len(suffix)].strip()
    return t


def canonical(url):
    u = urlsplit(url)
    query = [(k,v) for k,v in parse_qsl(u.query, keep_blank_values=True)
             if not k.lower().startswith('utm_') and k.lower() not in TRACKING]
    return urlunsplit((u.scheme.lower(), u.netloc.lower(), u.path, urlencode(query), ''))


def direct(x):
    u = urlsplit(x.get('url') or '')
    return x.get('link_role') != 'discovery_link' and u.scheme in ('http','https') and u.hostname not in ('news.google.com','google.com','www.google.com') and bool(u.hostname)


def rank(x):
    return (direct(x), x.get('date_quality') in ('article_metadata','github_event','feed_published'),
            x.get('triage') == 'priority', bool(IMPORTANT.search(title(x))), len(clean(x.get('description'))))


def route(x):
    # Only explicit database/index noise goes to the last lane. Never drop rows.
    u = urlsplit(x.get('url') or '')
    t = title(x)
    src = clean(x.get('source'))+' '+clean(x.get('publisher'))
    if ('ewrc' in src.casefold() or 'ewrc-results' in (u.hostname or '')) and not IMPORTANT.search(t) and not re.search(r'\bWRC\b|Rally1|Rally2|Monte Carlo|世界ラリー',t,re.I):
        return 'audit'
    if x.get('triage') == 'priority' or IMPORTANT.search(t):
        return 'priority'
    return 'direct' if direct(x) else 'discovery'


def topic(x):
    # Correct clear URL paths; mixed/unclassified rows remain visible.
    u = urlsplit(x.get('url') or '')
    if '/f1/' in u.path or '/formula-1/' in u.path:
        return 'F1'
    if '/super-formula/' in u.path:
        return 'Super Formula'
    if '/super-gt/' in u.path:
        return 'Super GT'
    return x.get('topic') if x.get('topic') in TOPICS else 'other_motorsport'


def research_hint(x):
    # Deliberately narrow, research-bundle hints only. Never suppress a distinct headline.
    t = title(x)
    race = re.search(r'\b([A-Za-z][A-Za-z -]{1,26}?)\s+(?:Grand Prix|GP)\b', t, re.I)
    if topic(x) == 'F1' and race:
        name = race.group(1).casefold().strip()
        # Match the known venue name, not surrounding prose.
        venue = next((v for v in ('qatar','abu dhabi','las vegas','brazil','sao paulo','mexico','united states','singapore','azerbaijan','italian','dutch','hungarian','belgian','british','austrian','canadian','monaco','spanish','miami','japanese','chinese','australian','bahrain','saudi arabian') if name.endswith(v)), None)
        if venue:
            facet = 'standings' if re.search(r'standings|championship points',t,re.I) else 'results' if re.search(r'\b(?:race results?|full results|race report)\b',t,re.I) else None
            if facet:
                return 'F1:'+venue+':'+facet
    return ('v03:'+x['possible_event_id']) if x.get('possible_event_id') else ''


def stamp(x):
    q = x.get('date_quality','unknown')
    try:
        dt = datetime.fromisoformat(x['published_utc'].replace('Z','+00:00'))
        if dt.tzinfo is None:
            raise ValueError('naive')
        return dt.astimezone(JST).strftime('%m/%d %H:%M')+' '+q
    except (ValueError, TypeError, KeyError, AttributeError):
        return '日時不明 '+q


def atomic(path, content):
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(content, encoding='utf-8')
    tmp.replace(path)


def digest(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def build_pack(payload, state):
    day = state['target_date_jst']
    if payload.get('date_jst') != day or payload.get('group') != 'motorsport':
        raise ValueError('candidate date/group mismatch')
    rows = payload.get('items', [])+payload.get('date_unknown', [])
    # A same-title cluster is only a research hint, not proof of same event.
    clusters = defaultdict(list)
    for i,x in enumerate(rows):
        k = norm(title(x))
        # Do not combine short generic titles, or observed page changes.
        unique = not k or len(k)<24 or x.get('timestamp_basis')=='page_change_observed'
        key = (topic(x), k, i if unique else None)
        clusters[key].append((i,x))
    lanes = ('priority','direct','discovery','audit')
    buckets = defaultdict(list)
    detail = {}
    for members in clusters.values():
        members.sort(key=lambda p: rank(p[1]), reverse=True)
        i, best = members[0]
        lane = min((route(x) for _,x in members), key=lanes.index)
        cid = 'C'+str(i+1).zfill(4)
        links = {}
        for _, x in members:
            if direct(x):
                links.setdefault(canonical(x['url']), x['url'])
        # Preserve every original row and variant URL in a separate audit mapping.
        detail[cid] = {'lane':lane,'topic':topic(best),'rows':[
            {'row':j,'id':x.get('id'),'title':title(x),'url':x.get('url'),
             'source':x.get('source'),'publisher':x.get('publisher'),'published_utc':x.get('published_utc'),
             'date_quality':x.get('date_quality'),'triage':x.get('triage'),'possible_event_id':x.get('possible_event_id')}
            for j,x in members]}
        sources = ', '.join(dict.fromkeys(clean(x.get('publisher') or x.get('source')) for _,x in members))
        suffix = f' | {len(members)}候補・直接URL {len(links)}本' if len(members)>1 else ''
        # Avoid opaque Google News redirect strings in the Work input. Search title/source instead.
        link = ' | '+next(iter(links.values())) if links else ' | 見出し検索'
        line = f'{cid} {title(best)} | {sources} | {stamp(best)}{suffix}{link}'
        if links and len(links)>1:
            line += ' | 別原典はaudit参照'
        hint = research_hint(best)
        if hint:
            line += ' | 調査束 '+hint
        buckets[(lane,topic(best))].append(line)
    assert sum(len(v['rows']) for v in detail.values())==len(rows)
    counts = Counter(v['lane'] for v in detail.values())
    headers = [f'# Motorsport Work preflight v0.4 | {day} JST',
               '生成: '+state['generated_at_utc'],
               f'候補 {len(rows)}行 / 見出しグループ {len(detail)} / 同一見出し整理 {len(rows)-len(detail)}行。候補のみ。',
               'priority/direct/discovery は調査順のヒント。S/A/Bではない。全レーンを走査し、auditは索引・競技違い等の再確認用。',
               '同一見出し・調査束でも別事実の可能性あり。日時は根拠ラベル付きの候補、検索索引は公開日時ではない。',
               '直接URLのない行は見出しと媒体名で検索。別原典・全候補のURLはmotorsport_audit.jsonに保存。']
    gaps=[]
    for h in state.get('source_health',[]):
        if h.get('group')=='motorsport' and (h.get('status') not in ('ok','empty') or h.get('hit_cap') or h.get('status')=='empty'):
            gaps.append(str(h.get('source_id'))+':'+str(h.get('status'))+(' cap' if h.get('hit_cap') else ''))
    headers+=['収集補完対象（最新回）: '+(', '.join(gaps) or '記録なし。公式検索は省略しない。')]
    for lane in lanes:
        headers += ['',f'## {lane} ({counts[lane]})']
        for tp in TOPICS:
            lines=buckets.get((lane,tp),[])
            if lines:
                headers += ['### '+tp]+sorted(lines, key=lambda s:(s.split(' | 調査束 ')[-1] if ' | 調査束 ' in s else '~',s.split(' ',1)[1].casefold()))
    md='\n'.join(headers)+'\n'
    audit={'schema_version':1,'date_jst':day,'generated_at_utc':state['generated_at_utc'],'source':'../motorsport.json','clusters':detail}
    info={'schema_version':1,'preflight_version':'0.4','date_jst':day,'generated_at_utc':state['generated_at_utc'],
          'status':'candidate_routing_only','candidate_count':len(rows),'dated_count':len(payload.get('items',[])),
          'group_count':len(detail),'lane_counts':dict(counts),'direct_candidates':sum(direct(x) for x in rows),
          'markdown':'motorsport.md','audit':'motorsport_audit.json','markdown_sha256':digest(md),'markdown_chars':len(md)}
    return info,md,audit


def publish_pack(report, state):
    report=Path(report)
    payload=json.loads((report/'motorsport.json').read_text(encoding='utf-8'))
    info,md,audit=build_pack(payload,state)
    out=report/'work_v04'
    out.mkdir(parents=True, exist_ok=True)
    atomic(out/'motorsport.md',md)
    atomic(out/'motorsport_audit.json',json.dumps(audit,ensure_ascii=False,separators=(',',':'))+'\n')
    atomic(out/'index.json',json.dumps(info,ensure_ascii=False,indent=2)+'\n')
    return info


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('--report',default='data/latest')
    args=p.parse_args()
    report=Path(args.report)
    print(json.dumps(publish_pack(report,json.loads((report/'manifest.json').read_text(encoding='utf-8'))),ensure_ascii=False,indent=2))
