"""Deterministic, reversible Work preselection. No model or network requests.

Strongly identified navigation/support/out-of-scope rows and title-only
Steam discovery hits without factual clues are parked. An unresolved headline
is never proof of an old or irrelevant event. Raw candidates
remain available in the original audit. Discovery aliases share a search, not
an assertion that different publications are the same fact.
"""
from collections import Counter
import re
from urllib.parse import urlsplit

from work_v04 import canonical, clean, direct, title

VERSION = '0.6.0'
LABEL = re.compile(r'^【(?:新規候補・既報照合|同記事の差分・追加事実は原典で確認)】\s*')
NEWS = re.compile(
    r'\b(?:announc\w*|unveil\w*|recall\w*|security|CVE-\d|firmware|release notes|'
    r'patch notes|launch\w*|pre[- ]?orders?|shipments?|new (?:model|product|feature|version)|'
    r'discontinu\w*|delist\w*|price (?:increase|change)|compatibility update|benchmark|'
    r'first review|(?:new|major|critical) update)\b|発表|発売|予約|出荷|新機能|修正|脆弱性|リコール|販売終了|先行|新製品|價格|发布|预售|开售', re.I)
GENERIC = re.compile(r'^(?:Product Registration|Register (?:your|a) product|Product Detail|'
                     r'Be the first to review|Shop now|Read more|Learn more|All products|'
                     r'All accessories|Account|Register|Choose Your Handheld Console|Yostar OFFICIAL SHOP|Working Group events calendar(?: - Bluetooth)?|'
                     r'What are refurbished products\??)$', re.I)
JBL_FAQ = re.compile(r'^(?:Can I change my Bluetooth name for my LINK .+|Can the size be adjusted on OR\d+\??|'
                      r'What happens if Harman has to change my order\??|'
                      r'How many Chromecast built-in devices, can I connect through the multi-room mode\??|'
                      r'Should I use the analog AUX connection or Optical to connect to SB \d+\??|'
                      r'PartyBox pole compatibility|UA React Headphones: Waterproof Information)$', re.I)
BT_NAV = re.compile(r'^(?:(?:Automotive|Healthcare & wellness|Supply chain & logistics) blueprint - Bluetooth|'
                    r'(?:Member Summit \+ )?UPF Testing: .+ - Bluetooth)$', re.I)
FORUM_REQUEST = re.compile(r'^(?:reco[mn]+[e]?n?dation(?:s)? (?:amp|DAC|headphones?|IEMs?)\b.*|'
                           r'Over Ear Headphone\. Great sub bass|Hello|"New" headphone user|What (?:headphones?|IEMs?|DAC) should I buy\??)$', re.I)
STEAM_EVENT = re.compile(r'\b(?:steam deck|steamos|steam news|steam client|proton|'
                         r'patch|update|DLC|expansion|delist\w*|discontinu\w*|release\w*|'
                         r'launch\w*|pre[- ]?order|compatib\w*|performance|benchmark|'
                         r'free[- ]?roam|demo\s+(?:launch|release)|server|offline|DRM|'
                         r'new game|early access|roadmap|hotfix|event|developer|'
                         r'adds?|fixes?|remov\w*|support\w*|available|coming|announcement)\b'
                         r'|配信|発売|終了|更新|対応|発表', re.I)
CLEAR_AUDIT = {'index_or_navigation', 'retail_or_referral_promotion', 'unrelated_entertainment',
               'unrelated_general_news', 'individual_account_or_support_request', 'out_of_scope_studio_speaker'}
DISCOVERY_BASES = {'google_news_index', 'discovery_index'}
VERIFIED_GITHUB = {'github_releases', 'github_merged_pr'}


def headline(row):
    return LABEL.sub('', title(row))


def noise_reason(row, entry=None):
    """A reason is a reversible *routing* decision, not deleting the candidate."""
    entry = entry or {}
    name = headline(row).strip()
    publisher = clean(row.get('publisher') or row.get('source')).casefold()
    source = str(row.get('source_id') or '').casefold()
    desc = clean(row.get('description'))
    basis = row.get('timestamp_basis') or ''
    # Official event and change observations are always candidates, even if the
    # title is short, reused, or sounds like a support page.
    if basis.startswith('github_') or row.get('date_quality') == 'github_event' or basis == 'page_change_observed':
        return None
    # Discovery descriptions often repeat the title verbatim; real new facts
    # in either field protect against hiding patches, recalls and new products.
    if NEWS.search(name + ' ' + desc):
        return None
    if entry.get('audit_reason') in CLEAR_AUDIT:
        return entry['audit_reason']
    discovered = not direct(row) or basis in DISCOVERY_BASES or row.get('link_role') == 'listing_candidate'
    # A narrow path-based boundary fix for the wrong ITmedia feed. Itmedia
    # Mobile used to fetch the company-wide RSS; don't drop general AI/PC
    # candidates merely because they're from another ITmedia section.
    url = urlsplit(row.get('url') or '')
    if (entry.get('topic') == 'smartphones' and url.hostname in ('monoist.itmedia.co.jp','built.itmedia.co.jp')
            and re.search(r'建設|施工|施設管理|鉄鋼材料|ステンレス鋼|鉄道設計|トンネル用治具',name)
            and not re.search(r'スマホ|スマートフォン|Android|iPhone|携帯電話|半導体|GPU|CPU|SoC|メモリ',name,re.I)):
        return 'off_topic_industry_article'
    # All title-only Steam search hits from these broad store queries are
    # unverified catalog-like records, not evidence of daily news. Park them
    # visibly and use a targeted news hub check instead. Titles containing
    # actual update/release/compatibility clues remain candidates.
    desc_key = clean(desc).casefold()
    name_key = name.casefold()
    if (publisher == 'steam' and discovered
            and clean(row.get('source')).casefold() in ('valve steam deck','steam racing updates')
            and not STEAM_EVENT.search(name)
            and desc_key in ('',name_key,name_key+' steam',name_key+' - steam')):
        return 'steam_title_only_needs_news_hub'
    if not discovered:
        return None
    if GENERIC.fullmatch(name):
        # A legitimate newly observed product URL may have a bad anchor
        # (e.g. "Be the first to review"). Retain it for metadata resolution.
        if row.get('link_role') == 'listing_candidate' and re.search(r'/products?/[^/]+',url.path,re.I):
            return None
        return 'navigation_or_product_registration'
    if ('jbl' in publisher or source == 'audio-jbl') and JBL_FAQ.fullmatch(name):
        return 'manufacturer_support_faq'
    if ('bluetooth' in publisher or source == 'audio-bluetooth-sig') and BT_NAV.fullmatch(name):
        return 'standard_body_navigation_or_event_calendar'
    if ('head-fi' in publisher or 'audio science review' in publisher or source in ('audio-head-fi','audio-audio-science-review')) and FORUM_REQUEST.fullmatch(name):
        return 'individual_purchase_advice'
    # A catalog URL is not evidence of the date of a launch. Do not assume
    # opaque Google links or game names refer to old products.
    url = urlsplit(row.get('url') or '')
    if (publisher == 'steam' and url.hostname == 'store.steampowered.com'
            and re.match(r'^/app/\d+(?:/|$)', url.path)
            and basis == 'listing_seen' and row.get('first_seen_utc') != row.get('last_seen_utc')
            and row.get('last_seen_utc')):
        return 'unchanged_steam_catalog_observation'
    return None


def prepare(entries):
    excluded, clusters = {}, {}
    for entry in entries:
        row, cid = entry['candidate'], entry['candidate_id']
        reason = noise_reason(row, entry)
        if reason:
            excluded[cid] = reason
            continue
        name = headline(row)
        key = ('id', cid)
        basis = row.get('timestamp_basis', '')
        # Carryover rows with known new facts must not collapse into old facts.
        # The title label and content are both part of the cluster identity.
        if direct(row) and basis != 'page_change_observed':
            key = ('article', entry['topic'], entry['lane'], title(row), canonical(row['url']),
                   row.get('date_jst'), row.get('published_utc'), row.get('date_quality'),
                   basis, clean(row.get('description')), row.get('link_role'))
        elif (row.get('link_role') == 'discovery_link'
              and (basis in DISCOVERY_BASES or row.get('date_quality') == 'discovery_index')
              and len(name) >= 24 and row.get('date_jst')
              and clean(row.get('publisher') or row.get('source'))):
            # Index times are not article times. Keep days, titles, publishers,
            # topics and content separate; avoid clustering generic headlines.
            key = ('discovery', entry['topic'], title(row),
                   clean(row.get('publisher') or row.get('source')).casefold(),
                   row['date_jst'], clean(row.get('description')))
        clusters.setdefault(key, []).append(entry)
    selected, aliases, alias_types = [], {}, {}
    for key, members in clusters.items():
        # Highest original investigation lane wins, not arbitrary first result.
        members.sort(key=lambda e: (('priority','direct','discovery','audit').index(e['lane']), e['candidate_id']))
        first = members[0]
        selected.append(first)
        if len(members) > 1:
            cid = first['candidate_id']
            aliases[cid] = [e['candidate_id'] for e in members[1:]]
            alias_types[cid] = 'same_headline_search' if key[0] == 'discovery' else 'same_article'
    return selected, {
        'preparation_version': VERSION,
        'candidate_count': len(entries),
        'confirmation_units': len(selected),
        'aliases': aliases,
        'alias_types': alias_types,
        'parked': excluded,
        'parked_reasons': dict(sorted(Counter(excluded.values()).items())),
    }


# A small explicit specialist map. Multi-subject feeds remain shared across
# domains; this changes only the gap hints, never candidate ownership or sources.
PC_ONLY = {'pc_ai-intel','pc_ai-samsung-semiconductor','pc_ai-micron','pc_ai-sk-hynix','pc_ai-tsmc',
           'pc_ai-jedec','pc_ai-trendforce','pc_ai-igor’slab','pc_ai-tftcentral','pc_ai-hardware-busters',
           'pc_ai-storagereview','pc_ai-rtings-monitor','pc_ai-gamers-nexus','pc_ai-board-channels'}
AI_ONLY = {'pc_ai-openai','pc_ai-openai-help','pc_ai-anthropic','pc_ai-claude-help','pc_ai-google-ai',
           'pc_ai-google-deepmind','pc_ai-artificial-analysis','pc_ai-reuters-ai','pc_ai-tibor-blaho'}


def coverage_notes(group, context):
    allowed = set(context.get('source_ids_by_group', {}).get(group, []))
    gaps, empty = [], []
    for h in sorted(context.get('source_health', []), key=lambda x:x['source_id']):
        sid = h['source_id']
        if sid not in allowed or (sid in PC_ONLY and group != 'pc_hardware') or (sid in AI_ONLY and group != 'ai'):
            continue
        # A completed bounded GitHub endpoint with no returned eligible events
        # is distinct from a broken or skipped route. This covers ONLY that
        # endpoint (releases != PRs/issues); never all project news.
        methods = set(h.get('direct_methods') or [])
        if (h['status'] == 'empty' and methods and methods <= VERIFIED_GITHUB
                and not h.get('errors') and not h.get('error') and not h.get('hit_cap') and not h.get('search_needed')):
            empty.append(sid)
        elif h['status'] != 'ok' or h.get('hit_cap'):
            suffix = ':cap' if h.get('hit_cap') else ''
            fallback = h.get('search_status')
            if fallback:
                suffix += '/search=' + str(fallback)
            gaps.append(sid + ':' + h['status'] + suffix)
    return gaps, empty
