"""Lossless candidate routing for all four daily digests; no network or AI calls."""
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
GROUP_TOPICS = {
    'motorsport': TOPICS,
    'pc_ai': ('pc','ai','smartphones'),
    'games_handhelds': ('racing_games','emulators','handhelds','azur_lane','peripherals'),
    'audio': ('wired','portable_dac','tws'),
}
GROUP_IMPORTANT = {
    'motorsport': IMPORTANT,
    'pc_ai': re.compile(r'CVE-|脆弱性|リコール|security advisory|12V-2x6|melting|溶損|TrendForce|NAND|DRAM|HBM|OLED|Mini.?LED|Ryzen|GeForce|Radeon|ChatGPT|Codex|Claude|Gemini|OpenAI|Anthropic|usage limits?|rate limits?|利用制限|release notes|料金|価格改定|利用枠|ローカルAI|Snapdragon|Dimensity|Android [0-9]+',re.I),
    'games_handhelds': re.compile(r'RPCS3|Xenia|Azahar|Dolphin|xemu|xbased|PCSX2|Cemu|ROCKNIX|TeknoParrot|Gran Turismo|Forza|iRacing|Assetto Corsa|WRC|リッジレーサー|Ridge Racer|アズールレーン|Azur Lane|ANBERNIC|AYANEO|Retroid|ハンドヘルド|firmware|互換性|compatibility|移植|delist|shutdown|オフライン|サービス終了|release candidate',re.I),
    'audio': re.compile(r'IEM|イヤホン|ヘッドホン|earbuds?|headphones?|portable DAC|USB DAC|Bluetooth DAC|ポータブルDAC|TWS|LE Audio|Auracast|aptX|MEMS|発売|予約|出荷|launch|pre.?order|shipping|ANC|聴感|測定',re.I),
}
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


def rank(x, group='motorsport'):
    return (direct(x), x.get('date_quality') in ('article_metadata','github_event','feed_published'),
            x.get('triage') == 'priority', bool(GROUP_IMPORTANT[group].search(title(x))), len(clean(x.get('description'))))


def route(x, group='motorsport'):
    # Only explicit database/index noise goes to the last lane. Never drop rows.
    u = urlsplit(x.get('url') or '')
    t = title(x)
    src = clean(x.get('source'))+' '+clean(x.get('publisher'))
    if group == 'motorsport' and ('ewrc' in src.casefold() or 'ewrc-results' in (u.hostname or '')) and not IMPORTANT.search(t) and not re.search(r'\bWRC\b|Rally1|Rally2|Monte Carlo|世界ラリー',t,re.I):
        return 'audit'
    if x.get('triage') == 'priority' or GROUP_IMPORTANT[group].search(t):
        return 'priority'
    return 'direct' if direct(x) else 'discovery'


def topic(x, group='motorsport'):
    if group != 'motorsport':
        return clean(x.get('topic')) or 'other'
    # Correct clear URL paths; mixed/unclassified rows remain visible.
    u = urlsplit(x.get('url') or '')
    if '/f1/' in u.path or '/formula-1/' in u.path:
        return 'F1'
    if '/super-formula/' in u.path:
        return 'Super Formula'
    if '/super-gt/' in u.path:
        return 'Super GT'
    return x.get('topic') if x.get('topic') in TOPICS else 'other_motorsport'


def research_hint(x, group='motorsport'):
    # Deliberately narrow, research-bundle hints only. Never suppress a distinct headline.
    t = title(x)
    race = re.search(r'\b([A-Za-z][A-Za-z -]{1,26}?)\s+(?:Grand Prix|GP)\b', t, re.I)
    if group == 'motorsport' and topic(x) == 'F1' and race:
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
    group = payload.get('group')
    if payload.get('date_jst') != day or group not in GROUP_TOPICS:
        raise ValueError('candidate date/group mismatch')
    rows = payload.get('items', [])+payload.get('date_unknown', [])
    # A same-title cluster is only a research hint, not proof of same event.
    clusters = defaultdict(list)
    for i,x in enumerate(rows):
        # Preserve meaningful punctuation (e.g. Plus/+, model revisions and versions).
        k = unicodedata.normalize('NFKC', title(x)).casefold()
        # Do not combine short generic titles, or observed page changes.
        unique = not k or len(k)<24 or x.get('timestamp_basis')=='page_change_observed'
        key = (topic(x, group), k, bool(x.get('published_utc')), i if unique else None)
        clusters[key].append((i,x))
    lanes = ('priority','direct','discovery','audit')
    buckets = defaultdict(list)
    detail = {}
    for members in clusters.values():
        members.sort(key=lambda p: rank(p[1], group), reverse=True)
        i, best = members[0]
        lane = min((route(x, group) for _,x in members), key=lanes.index)
        cid = 'C'+str(i+1).zfill(4)
        links = {}
        for _, x in members:
            if direct(x):
                links.setdefault(canonical(x['url']), x['url'])
        # Preserve every original row and variant URL in a separate audit mapping.
        detail[cid] = {'lane':lane,'topic':topic(best, group),'rows':[
            {'row':j,'id':x.get('id'),'title':title(x),'original_title':x.get('title'),'url':x.get('url'),
             'source':x.get('source'),'publisher':x.get('publisher'),'published_utc':x.get('published_utc'),
             'date_quality':x.get('date_quality'),'date_jst':x.get('date_jst'),'timestamp_basis':x.get('timestamp_basis'),
             'link_role':x.get('link_role'),'triage':x.get('triage'),'possible_event_id':x.get('possible_event_id')}
            for j,x in members]}
        sources = ', '.join(dict.fromkeys(clean(x.get('publisher') or x.get('source')) for _,x in members))
        suffix = f' | {len(members)}候補・直接URL {len(links)}本' if len(members)>1 else ''
        # Avoid opaque Google News redirect strings in the Work input. Search title/source instead.
        link = ' | '+next(iter(links.values())) if links else ' | 見出し検索'
        line = f'{cid} {title(best)} | {sources} | {stamp(best)}{suffix}{link}'
        if len(members)>1:
            line += ' | 別候補はaudit参照'
            if len({(x.get('published_utc'),x.get('date_quality')) for _,x in members})>1:
                line += ' | 日時根拠差あり'
        hint = research_hint(best, group)
        if hint:
            line += ' | 調査束 '+hint
        buckets[(lane,topic(best, group))].append(line)
    assert sum(len(v['rows']) for v in detail.values())==len(rows)
    counts = Counter(v['lane'] for v in detail.values())
    headers = [f'# {group} preflight v0.4 | {day} JST',
               '生成: '+state['generated_at_utc'],
               f'候補 {len(rows)}行 / 見出しグループ {len(detail)} / 同一見出し整理 {len(rows)-len(detail)}行。候補のみ。',
               'priority/direct/discovery は調査順のヒント。S/A/Bではない。全レーンを走査し、auditは索引・競技違い等の再確認用。',
               '同一見出し・調査束でも別事実の可能性あり。日時は根拠ラベル付きの候補、検索索引は公開日時ではない。',
               f'直接URLのない行は見出しと媒体名で検索。別原典・全候補のURLは{group}_audit.jsonに保存。']
    gaps=[]
    for h in state.get('source_health',[]):
        if h.get('group')==group and (h.get('status') not in ('ok','empty') or h.get('hit_cap') or h.get('status')=='empty'):
            gaps.append(str(h.get('source_id'))+':'+str(h.get('status'))+(' cap' if h.get('hit_cap') else ''))
    headers+=['収集補完対象（最新回）: '+(', '.join(gaps) or '記録なし。公式検索は省略しない。')]
    if group == 'pc_ai':
        for m in state.get('monitor_health',[]):
            if str(m.get('source_id','')).startswith('pc_ai-') and m.get('status') in ('changed','failed'):
                headers += ['ページ監視の補完候補: '+clean(m.get('status'))+' '+clean(m.get('url'))+'（観測は発表日時の証明ではない）']
    for lane in lanes:
        headers += ['',f'## {lane} ({counts[lane]})']
        for tp in dict.fromkeys(GROUP_TOPICS[group]+tuple(sorted({t for _,t in buckets}))):
            lines=buckets.get((lane,tp),[])
            if lines:
                headers += ['### '+tp]+sorted(lines, key=lambda s:(s.split(' | 調査束 ')[-1] if ' | 調査束 ' in s else '~',s.split(' ',1)[1].casefold()))
    md='\n'.join(headers)+'\n'
    audit={'schema_version':1,'date_jst':day,'generated_at_utc':state['generated_at_utc'],'group':group,'source':f'../{group}.json','clusters':detail}
    info={'schema_version':1,'preflight_version':'0.4','date_jst':day,'generated_at_utc':state['generated_at_utc'],
          'status':'candidate_routing_only','group':group,'candidate_count':len(rows),'dated_count':len(payload.get('items',[])),
          'group_count':len(detail),'lane_counts':dict(counts),'direct_candidates':sum(direct(x) for x in rows),
          'markdown':f'{group}.md','audit':f'{group}_audit.json','markdown_sha256':digest(md),'markdown_chars':len(md)}
    return info,md,audit


def write_parts(out, info, md, limit=40000, *, write=atomic):
    # The full compact file stays available; listed chunks are the preferred input.
    if len(md) <= limit:
        return [{'path':info['markdown'],'chars':len(md),'sha256':digest(md)}]
    parts=[]
    prefix=f"# {info['group']} | {info['date_jst']} JST | {info['generated_at_utc']} | 候補のみ\n"
    block=''
    lane=topic_header=''
    for line in md.splitlines(keepends=True):
        if block and len(block)+len(line)>limit:
            parts.append(block)
            block=prefix+lane+topic_header
        block+=line
        if line.startswith('## '):
            lane=line
            topic_header=''
        elif line.startswith('### '):
            topic_header=line
    if block:
        parts.append(block)
    entries=[]
    for n,part in enumerate(parts,1):
        name=f"{info['group']}_part{n}.md"
        write(out/name,part)
        entries.append({'path':name,'chars':len(part),'sha256':digest(part)})
    return entries


def publish_pack(report, state):
    report=Path(report)
    out=report/'work_v04'
    out.mkdir(parents=True, exist_ok=True)
    result={'schema_version':2,'preflight_version':'0.4',
            'date_jst':state['target_date_jst'],'generated_at_utc':state['generated_at_utc'],
            'status':'building','groups':{}}
    index=out/'index.json'
    atomic(index,json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    for group in GROUP_TOPICS:
        try:
            payload=json.loads((report/f'{group}.json').read_text(encoding='utf-8'))
            if payload.get('group') != group:
                raise ValueError('group mismatch')
            info,md,audit=build_pack(payload,state)
            atomic(out/info['markdown'],md)
            info['parts']=write_parts(out,info,md)
            atomic(out/info['audit'],json.dumps(audit,ensure_ascii=False,separators=(',',':'))+'\n')
            result['groups'][group]=info
        except Exception as exc:
            # One failed group cannot invalidate the remaining groups.
            result['groups'][group]={'group':group,'status':'failed','error':type(exc).__name__}
    result['status']='candidate_routing_only' if all(
        v['status']=='candidate_routing_only' for v in result['groups'].values()) else 'partial'
    atomic(index,json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    return result


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('--report',default='data/latest')
    args=p.parse_args()
    report=Path(args.report)
    print(json.dumps(publish_pack(report,json.loads((report/'manifest.json').read_text(encoding='utf-8'))),ensure_ascii=False,indent=2))
