"""Publish a Work-only snapshot from the same inputs as the legacy digests."""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from work_domains import AI, DOMAINS, GAMES, PC, classify, investigation_lane
from focus import POLICY, SUPPORTED, split
from work_prepare import VERSION as PREP_VERSION, prepare, coverage_notes
from work_v04 import (
    GROUP_TOPICS, canonical, clean, digest, direct, research_hint, stamp, title, write_parts,
)

FORMAT = 'work_four_domains'
READY = 'candidate_routing_only'
LANES = ('priority', 'direct', 'discovery', 'audit')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def json_text(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n'


def file_info(path, text):
    return {
        'path': path, 'chars': len(text), 'bytes': len(text.encode('utf-8')),
        'sha256': digest(text),
    }


def write_atomic(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(content.encode('utf-8'))
            tmp.close()
            temporary.replace(path)
        finally:
            tmp.close()
            temporary.unlink(missing_ok=True)


def write_file(out, path, content):
    write_atomic(out / path, content)
    return file_info(path, content)


def archive_path(day):
    return f'data/archive/{date.fromisoformat(day).isoformat()}/{FORMAT}'


def partition(report, day):
    current, recovery = defaultdict(list), defaultdict(list)
    for legacy_group in GROUP_TOPICS:
        candidates = read_json(report / f'{legacy_group}.json')
        recovered = read_json(report / f'{legacy_group}_recovery.json')
        if (candidates['group'], candidates['date_jst'],
                recovered['group'], recovered['target_date_jst']) != (legacy_group, day, legacy_group, day):
            raise ValueError(f'Candidate or recovery snapshot mismatch: {legacy_group}')
        for destination, lists in (
            (current, (('dated', candidates['items']), ('date_unknown', candidates['date_unknown']))),
            (recovery, (('recovery', recovered['items']),)),
        ):
            for kind, rows in lists:
                for row in rows:
                    owner, topic, reason = classify(row, legacy_group)
                    lane, audit_reason = investigation_lane(row, legacy_group, owner, topic)
                    destination[owner].append({
                        'legacy_group': legacy_group, 'kind': kind, 'topic': topic,
                        'lane': lane, 'ownership_reason': reason, 'audit_reason': audit_reason,
                        'candidate': row,
                    })
    return current, recovery


def source_context(report, state, sources):
    coverage = read_json(report / 'coverage.json')
    if coverage['generated_at_utc'] != state['generated_at_utc']:
        raise ValueError('Coverage snapshot mismatch')
    catalog = {
        source['id']: {k: source[k] for k in ('id', 'label', 'group', 'topic', 'kind', 'homepage', 'domain') if k in source}
        for source in sources
    }
    # Most PC/AI feeds can contain mobile, AI hardware or AI software news.
    # Show their acquisition gaps in all three potentially affected digests.
    ids_by_domain = {group: [] for group in DOMAINS}
    for source in catalog.values():
        owners = {
            'motorsport': ('motorsport',),
            'pc_ai': (PC, AI, GAMES),
            'games_handhelds': (GAMES,),
            'audio': (GAMES,),
        }[source['group']]
        for owner in owners:
            ids_by_domain[owner].append(source['id'])
    return {
        'format': FORMAT, 'schema_version': 1,
        'date_jst': state['target_date_jst'], 'generated_at_utc': state['generated_at_utc'],
        'catalog': catalog, 'source_ids_by_group': ids_by_domain,
        **{key: state[key] for key in (
            'scope', 'overall_status', 'status_counts', 'search_deferred', 'pending_search_total',
            'google_retry_after_utc', 'source_health', 'monitor_health', 'enrichment_errors', 'selection_policy', 'fx',
        ) if key in state},
        'coverage': coverage,
    }


def candidate_line(cid, entry):
    row = entry['candidate']
    headline = title(row)
    publisher = clean(row.get('publisher') or row.get('source'))
    url = clean(row.get('url'))
    link = url if len(url) <= 1500 and direct(row) else '見出し検索・詳細JSON参照'
    hint = research_hint(row, entry['legacy_group'])
    # Bound display strings so an unusually long feed field cannot defeat splitting.
    fields = [f'{cid} {headline[:450]}', publisher[:150], stamp(row), link]
    if entry['kind'] == 'recovery':
        fields.append('元の日付 ' + str(row.get('date_jst') or '不明'))
    if entry['audit_reason']:
        fields.append(entry['audit_reason'])
    if hint:
        fields.append('調査束 ' + hint[:150])
    return ' | '.join(fields)


def build_section(out, group, entries, state, context, recovery=False):
    day = state['target_date_jst']
    generated = state['generated_at_utc']
    stem = f'{group}_recovery' if recovery else group
    label = '見逃し回収' if recovery else '対象日と日時不明'
    topics = GROUP_TOPICS['motorsport'] if group == 'motorsport' else DOMAINS[group]
    groups = defaultdict(list)
    for number, entry in enumerate(entries, start=1):
        cid = ('R' if recovery else 'C') + str(number).zfill(4)
        entry['candidate_id'] = cid
        groups[entry['lane'], entry['topic']].append((entry, candidate_line(cid, entry)))

    lane_counts = Counter(entry['lane'] for entry in entries)
    topic_counts = Counter(entry['topic'] for entry in entries)
    markdown_name = stem + '.md'
    details_name = stem + '_audit.json'
    lines = [
        f'# {group} | {day} JST | {label}',
        f'生成 {generated} / 候補 {len(entries)}件',
        'priority / direct / discovery は調査順。auditは理由付きの再確認枠。最終の重要度と採否はWorkで判断。',
        '検索索引時刻・ページ変更観測時刻は発表日時ではない。リンクがない行は見出しと媒体で原典を検索。',
        f'原候補・出典・監査理由は {details_name}。取得状況と検索補完は coverage.json を確認。',
    ]
    if recovery:
        lines.append('元のJST日付を保持。過去の配信と照合し、対象日の件数とは別に扱う。')
    else:
        allowed = set(context['source_ids_by_group'][group])
        gaps = [
            h['source_id'] + ':' + h['status'] + (' cap' if h.get('hit_cap') else '')
            for h in context.get('source_health', [])
            if h['source_id'] in allowed and (h['status'] != 'ok' or h.get('hit_cap'))
        ]
        lines.append('収集補完対象（最新回） ' + (', '.join(gaps) or '記録なし。公式検索も継続。'))
        if group == AI:
            lines.extend(
                'ページ監視の補完候補 ' + m['status'] + ' ' + clean(m.get('url'))
                for m in context.get('monitor_health', [])
                if m['status'] in ('changed', 'failed')
                and context['catalog'].get(m['source_id'], {}).get('topic') == 'ai'
            )
    for lane in LANES:
        lines.extend(('', f'## {lane} ({lane_counts[lane]})'))
        for tp in dict.fromkeys(topics + tuple(sorted(topic_counts))):
            bucket = groups[lane, tp]
            if bucket:
                lines.append(f'### {tp}')
                lines.extend(line for _, line in sorted(
                    bucket, key=lambda pair: (
                        (pair[0]['candidate'].get('date_jst') or '') if recovery else '',
                        title(pair[0]['candidate']).casefold(),
                    ),
                ))

    markdown = '\n'.join(lines) + '\n'
    markdown_info = write_file(out, markdown_name, markdown)
    parts = write_parts(out, {
        'group': stem, 'date_jst': day, 'generated_at_utc': generated, 'markdown': markdown_name,
    }, markdown, write=write_atomic)
    for part in parts:
        part['bytes'] = (out / part['path']).stat().st_size
    details = write_file(out, details_name, json_text({
        'format': FORMAT, 'schema_version': 1, 'group': group, 'date_jst': day,
        'generated_at_utc': generated, 'kind': 'recovery' if recovery else 'current',
        'candidates': entries,
    }))
    return {
        'candidate_count': len(entries),
        'kind_counts': dict(Counter(entry['kind'] for entry in entries)),
        'topic_counts': {tp: topic_counts[tp] for tp in dict.fromkeys(topics + tuple(sorted(topic_counts)))},
        'lane_counts': {lane: lane_counts[lane] for lane in LANES},
        'legacy_group_counts': dict(Counter(entry['legacy_group'] for entry in entries)),
        'audit_reasons': dict(Counter(entry['audit_reason'] for entry in entries if entry['audit_reason'])),
        'markdown': markdown_info, 'parts': parts, 'audit': details,
    }


def daily_rows(group, entries, generated, day, context):
    """Lightweight current-day work list, with a lossless mapping to current.audit.

    Only exact article copies are grouped. Generic search headlines and observed
    page changes remain independent, and differing timestamps, content, or topics
    never disappear. Audit-lane rows are still visible for review.
    """
    clusters = {}
    for entry in entries:
        row = entry['candidate']
        key = ('candidate', entry['candidate_id'])
        if direct(row) and row.get('timestamp_basis') != 'page_change_observed':
            key = (
                'article', entry['topic'], entry['lane'], title(row),
                canonical(row['url']), row.get('date_jst'), row.get('published_utc'),
                row.get('date_quality'), row.get('timestamp_basis'),
                clean(row.get('description')), row.get('link_role'),
            )
        clusters.setdefault(key, []).append(entry)

    topics = GROUP_TOPICS['motorsport'] if group == 'motorsport' else DOMAINS[group]
    buckets = defaultdict(list)
    aliases = {}
    for cluster in clusters.values():
        first = cluster[0]
        cid = first['candidate_id']
        line = candidate_line(cid, first)
        if len(cluster) > 1:
            alias_ids = [x['candidate_id'] for x in cluster[1:]]
            aliases[cid] = alias_ids
            line += ' | 同一原典候補 ' + ','.join(alias_ids)
        buckets[first['lane'], first['topic']].append((title(first['candidate']).casefold(), line))

    lines = [
        f'# {group} | {day} JST | 日次軽量候補',
        f'生成 {generated} / 当日・日時不明 {len(entries)}件 / 確認単位 {len(clusters)}件',
        '当日と日時不明のみ。過去回収・追加回収は通常配信では参照しない。',
        'priority / direct / discovery / audit は調査順。候補の採否・確度・JST日付は原典で判断。',
        '同一原典候補は確認を共有するための束。異なる製品・日時・新事実は統合しない。',
        f'元行と追加根拠は {group}_audit.json、全候補は {group}.md。必要な箇所のみ参照。',
    ]
    allowed = set(context['source_ids_by_group'][group])
    gaps = [
        h['source_id'] + ':' + h['status'] + (' cap' if h.get('hit_cap') else '')
        for h in context.get('source_health', [])
        if h['source_id'] in allowed and (h['status'] != 'ok' or h.get('hit_cap'))
    ]
    lines.append('収集補完対象（担当に関係する未確認範囲のみ） ' + (', '.join(gaps) or '記録なし'))
    if group == AI:
        lines.extend(
            'ページ監視の補完候補 ' + m['status'] + ' ' + clean(m.get('url'))
            for m in context.get('monitor_health', [])
            if m['status'] in ('changed', 'failed')
            and context['catalog'].get(m['source_id'], {}).get('topic') == 'ai'
        )
    all_topics = tuple(dict.fromkeys(topics + tuple(sorted({e['topic'] for e in entries}))))
    for lane in LANES:
        count = sum(len(buckets[lane, tp]) for tp in all_topics)
        lines.extend(('', f'## {lane} ({count})'))
        for tp in all_topics:
            bucket = buckets[lane, tp]
            if bucket:
                lines.append(f'### {tp}')
                lines.extend(line for _, line in sorted(bucket))
    return '\n'.join(lines) + '\n', aliases


COMPACT = '0.7.1'


def short_line(cid, entry, target):
    """Keep identifiers, titles, sources, date evidence and direct URLs intact."""
    row = entry['candidate']
    label = title(row)[:450]
    if entry.get('change'):
        label = label.replace('【同記事の差分・追加事実は原典で確認】', '【差分】', 1).replace('【新規候補・既報照合】', '【照合】', 1)
    publisher = clean(row.get('publisher') or row.get('source'))[:150]
    moment = stamp(row)
    prefix = target.strftime('%m/%d ')
    if row.get('date_jst') == target.isoformat() and moment.startswith(prefix):
        moment = moment[len(prefix):]
    time, _, quality = moment.rpartition(' ')
    mark = {'discovery_index':'索', 'article_metadata':'記事', 'feed_published':'RSS',
            'updated_only':'更新', 'observed_change':'観測', 'unknown':'不明',
            'github_event':'GH'}.get(quality, quality)
    fields = [f'{cid} {label}', publisher, mark + time]
    url = clean(row.get('url'))
    if direct(row) and len(url) <= 1500:
        fields.append(url)
    if entry.get('audit_reason'):
        fields.append(entry['audit_reason'])
    hint = research_hint(row, entry['legacy_group'])
    if hint:
        fields.append('束 ' + hint[:150])
    return ' | '.join(fields)


def prepared_rows(group, entries, generated, day, context, *, recovery=False, compact=False, sidecar=None):
    """Render preselected candidates while keeping the complete raw audit."""
    selected, stats = prepare(entries)
    buckets = defaultdict(list)
    if compact:
        target = date.fromisoformat(day) - timedelta(days=int(recovery))
    policy = context.get('selection_policy')
    focused = compact and policy in SUPPORTED
    if focused:
        selected, extra = split(group, selected, stats, recovery, policy=policy)
        extra_name = group + ('_recovery' if recovery else '') + '_extra.md'
        appendix = [f'# {group} | {target} JST | 補完候補。該当項目に限り確認。']
        for member, reason in extra:
            line = short_line(member['candidate_id'],member,target)
            appendix.append(f'{line} | {reason}')
        extra_text = '\n'.join(appendix)+'\n'
        if extra:
            stats['supplement'] = file_info(extra_name,extra_text)
            if sidecar is not None:
                sidecar[extra_name] = extra_text
    for member in selected:
        cid = member['candidate_id']
        line = short_line(cid, member, target) if compact else candidate_line(cid, member)
        if focused and cid in stats['related']:
            line += ' | 同報候補（独自情報は別扱い） ' + ','.join(stats['related'][cid])
        alias_ids = stats['aliases'].get(cid, [])
        if alias_ids:
            label = '同見出し検索束（別事実は監査確認）' if stats['alias_types'][cid] == 'same_headline_search' else '同一原典候補'
            if stats['alias_types'][cid] == 'monitor_observations':
                label = f'同一ページの観測計{1+len(alias_ids)}件。原典確認は共有し、別の変更は区別'
            line += ' | ' + label + ' ' + ','.join(alias_ids)
        buckets[member['lane'], member['topic']].append((title(member['candidate']).casefold(), line))
    stem = group + ('_recovery' if recovery else '')
    lines = [
        f'# {group} | {day} JST | v{PREP_VERSION} 事前整理済み候補',
        f'生成 {generated} / 元候補 {len(entries)}件 / 確認単位 {len(selected)}件 / 監査退避 {len(stats["parked"])}件',
        '候補の採否・確度・公開日は原典で判断。索引時刻は発表日時ではない。',
        '同一見出しの検索は共有可能だが、別事実・市場・地域・日時の根拠は保持。',
        f'全元候補と退避行は {stem}_audit.json。必要な箇所のみ参照。明らかな一覧・FAQ等を通常確認から退避。',
    ]
    if compact:
        lines.insert(1, f'対象 {target} JST。索=検索索引、記事=記事メタデータ、RSS=フィード公開、GH=GitHubイベント、更新・観測・不明は公開根拠外。URLなしは見出し＋媒体で原典確認。')
        if recovery:
            lines.insert(2, '【差分】同記事の追加事実を確認。【照合】新規候補を既報照合。')
    if focused:
        lines.append('重要・通常候補を優先。該当なしでも可。既に確認済みの0件を再検索しない。')
        if extra:
            lines.append(f'補完 {len(extra)}件（重要な欠落の確認時のみ） {extra_name} SHA-256 {stats["supplement"]["sha256"]}')
        if recovery:
            lines.append('前々日はS・Aのみ。B以下や明確な追加事実のない既報は省略。')
        if group == PC:
            lines.append('Windowsは重大事項だけ1～3文。レビュー・比較実測はノートを含むCPU/GPUだけ。')
        if group == GAMES:
            lines.append('スマホ・携帯機はハード限定。Linux機の新機種・価格は対象。エミュは新規公開・大型更新のみ。アズールレーンはメンテ日時、新規・復刻・コラボの発表と開催時期のみ。')
        if group != 'motorsport' and context.get('fx'):
            fx = context['fx']
            lines.append('円換算目安（1通貨あたり、送料・関税別） '+fx['day']+' ECB '+fx['source']+' '+ ' '.join(k+'='+v for k,v in sorted(fx['jpy'].items())))
    if focused and group == AI:
        lines.append('画像・動画・音楽生成、単体音声合成は対象外。重大な利用制限や新サービスの情報は区別する。')
    if stats['parked_reasons'].get('steam_title_only_needs_news_hub'):
        lines.append('Steam: 見出しだけのストア検索候補は監査退避。公式ニュース・パッチノートで新事実を確認（旧作の終了や新作発売も対象）。')
    if recovery:
        lines.extend(['元の日付を保持。前々日の1日分のみ、簡易確認を行う。',
                      '通常ニュース優先。高優先候補と重点の有用な情報から確認。広範囲の過去検索は不要。'])
    else:
        gaps, empty = coverage_notes(group, context)
        lines.append('収集補完対象（関連経路のみ） ' + (', '.join(gaps) or '記録なし'))
        if empty:
            lines.append('GitHub取得成功・対象期間の取得イベントなし（当該エンドポイントのみ）：' + ', '.join(empty))
        if group == AI:
            represented = {m['candidate'].get('url') for m in selected
                           if focused and policy in ("focus2", POLICY) and m['candidate'].get('timestamp_basis') == 'page_change_observed'
                           and direct(m['candidate'])}
            lines.extend('ページ監視の補完候補 ' + m['status'] + ' ' + clean(m.get('url'))
                         for m in context.get('monitor_health', [])
                         if m['status'] in ('changed','failed')
                         and (m['status'] != 'changed' or m.get('url') not in represented)
                         and context['catalog'].get(m['source_id'], {}).get('topic') == 'ai')
    topics = GROUP_TOPICS['motorsport'] if group == 'motorsport' else DOMAINS[group]
    all_topics = tuple(dict.fromkeys(topics + tuple(sorted({m['topic'] for m in selected}))))
    for lane in LANES:
        lines.extend(('', f'## {lane} ({sum(len(buckets[lane,tp]) for tp in all_topics)})'))
        for tp in all_topics:
            if buckets[lane,tp]:
                lines.append(f'### {tp}')
                lines.extend(line for _,line in sorted(buckets[lane,tp]))
    return '\n'.join(lines) + '\n', stats


def build_prepared(out, group, entries, state, context, *, recovery=False):
    day, generated = state['target_date_jst'], state['generated_at_utc']
    sidecar = {}
    if recovery and state.get('selection_policy') in SUPPORTED:
        context = dict(context,selection_policy=state['selection_policy'])
    markdown, stats = prepared_rows(group, entries, generated, day, context, recovery=recovery,sidecar=sidecar,
                                    compact=state.get("collector_version") == COMPACT)
    for name,text in sidecar.items():
        write_file(out,name,text)
    stem = group + ('_recovery_prepared' if recovery else '_daily')
    info = write_file(out, stem + '.md', markdown)
    parts = write_parts(out, {'group':stem, 'date_jst':day, 'generated_at_utc':generated,
                              'markdown':info['path']}, markdown, write=write_atomic)
    for part in parts:
        part['bytes'] = (out / part['path']).stat().st_size
    return {'policy':'previous_day_only' if recovery else 'current_only',
            **stats, 'markdown':info, 'parts':parts}


def build_daily(out, group, entries, state, context):
    if state.get('collector_version') in (PREP_VERSION, '0.7.0', COMPACT):
        return build_prepared(out, group, entries, state, context)
    day, generated = state['target_date_jst'], state['generated_at_utc']
    markdown, aliases = daily_rows(group, entries, generated, day, context)
    stem = group + '_daily'
    info = write_file(out, stem + '.md', markdown)
    parts = write_parts(out, {
        'group': stem, 'date_jst': day, 'generated_at_utc': generated, 'markdown': info['path'],
    }, markdown, write=write_atomic)
    for part in parts:
        part['bytes'] = (out / part['path']).stat().st_size
    return {
        'policy': 'current_only', 'candidate_count': len(entries),
        'confirmation_units': len(entries) - sum(map(len, aliases.values())),
        'aliases': aliases, 'markdown': info, 'parts': parts,
    }


def publish_pack(report, state, sources, out):
    """Commit a dated Work snapshot with its index as the completion marker."""
    day = state['target_date_jst']
    generated = state['generated_at_utc']
    identity = {'format': FORMAT, 'schema_version': 1, 'date_jst': day, 'generated_at_utc': generated}
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as staging:
        folder = Path(staging)
        current, recovery = partition(report, day)
        context = source_context(report, state, sources)
        groups = {
            group: {
                'current': build_section(folder, group, current[group], state, context),
                'recovery': build_section(folder, group, recovery[group], state, context, recovery=True),
                'daily': build_daily(folder, group, current[group], state, context),
            } for group in DOMAINS
        }
        coverage = write_file(folder, 'coverage.json', json_text(context))
        index = json_text(dict(identity, status=READY, groups=groups, coverage=coverage))
        write_atomic(out / 'index.json', json_text(dict(identity, status='building')))
        for path in folder.iterdir():
            path.replace(out / path.name)
        write_atomic(out / 'index.json', index)
    return dict(identity, status=READY, index=file_info(archive_path(day) + '/index.json', index))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=Path('data/latest'))
    parser.add_argument('--sources', type=Path, default=Path('sources.json'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    state = read_json(args.report / 'manifest.json')
    result = publish_pack(args.report, state, read_json(args.sources)['sources'], args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
