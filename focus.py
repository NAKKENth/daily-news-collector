"""Reversible delivery policy. Never remove source rows or change evidence dates."""
from collections import Counter, defaultdict
import re
from unicodedata import normalize

from work_prepare import headline
from work_v04 import direct, clean

POLICY = "focus3"
SUPPORTED = ("focus1", "focus2", POLICY)
# Keep support sunset notices and material product changes above generic help pages.
SUNSET = (r'\bend(?:s|ing|ed)? (?:of )?(?:[\w.+-]+ ){0,6}support\b|'
          r'\bsupport (?:for .{1,80}? )?(?:will end|ends|ending|has ended|is ending)\b|'
          r'\b(?:no longer support(?:ed|s)?|drops? support|sunsets?|end of life)\b|'
          r'サポート.{0,20}終了|(?:提供|サービス|対応)終了')
AI_CHANGE = (r'\b(?:usage|rate|message|credit|token) limits?\b|'
             r'\b(?:changes? to|updates? to|updated|new|revised|increased?|reduced?) (?:[\w.+-]+ ){0,4}'
             r'(?:pricing|prices?|limits?|plans?|features?|requirements?|availability)\b|'
             r'\b(?:pricing|prices?|limits?|plans?|requirements?|availability) (?:changes?|updates?|increases?|decreases?|cuts?)\b|'
             r'\b(?:introduces?|adds?|removes?|retires?|discontinues?|rolls? out|now supports?|deprecat\w+)\b|'
             r'利用上限|利用制限|(?:料金|価格|プラン|動作環境|対応機種|対応OS|システム要件).{0,10}(?:改定|変更|追加|拡大|縮小)|'
             r'新機能|機能.{0,12}(?:追加|廃止|終了)|提供開始')
HARDWARE = r'価格|値下げ|発売|予約|新機種|新型|搭載|スペック|筐体|SoC|RAM|OLED|寸法|リコール|\b(?:prices?|pricing|costs?|pre.?orders?|hardware|specs|powered by|ships with|handheld PC|recall|chipset|snapdragon|prototype|teardown|battery capacity)\b|[$€£¥]\d'
IMPORTANT = r'脆弱性|緊急|重大|起動不能|障害|データ消失|サポート終了|不具合|修正|回収|リコール|CVE-\d|critical|emergency|outage|regression|data loss|won.t boot|end of support|zero.day|security|blue screen|BSOD|breaks|recall'
EVENT = r'発表|発売|公開|価格|新型|予約|撤退|参戦|移籍|契約|終了|新機能|大型|改定|提供開始|新規|復刻|コラボ|major|launch|unveil|introduc|release|announc|delist|discontinu|shutdown|new model|adds support|price|leak|rumou?r|contract|regulation|signs|result|line.up|penalty|Sakana AI'
HAND = r'携帯ゲーム機|ハンドヘルド|handheld|steam deck|legion go|rog ally|retroid|anbernic|ayaneo|gpd win|powkiddy|trimui'
MEDIA = r'画像生成|動画生成|音楽生成|生成(?:画像|動画|音楽)|音声合成|text.to.(?:video|image|music|speech)|(?:image|video|music|song|art) generat|generat\w* (?:images?|videos?|music)|voice synthesi|image.to.video'
CPU = r'CPU|GPU|プロセッサ|グラフィック(?:ス|カード|ボード)|processor|geforce|radeon|ryzen|core (?:ultra|i\d)|\bRTX\s*\d|arc [ab]\d'
OTHER = r'キーボード|マウス|電源|モニター|メモリ|マザーボード|コントローラー|イヤホン|ヘッドホン|\b(?:mouse|keyboard|monitor|display|power supply|PSU|motherboard|cooler|fan|chassis|case|SSD|HDD|DDR[45]|controller|headphones?|earbuds?|IEMs?|DAC)\b'
FORUM = r'head-fi|audio science review|developer forums|microsoft (?:q&a|learn)|community|support forum'

def classify(group, entry, recovery=False, *, policy=POLICY):
    r = entry['candidate']
    t = normalize('NFKC', headline(r)).casefold()
    desc = clean(r.get('description')).casefold()
    publisher = clean(r.get('publisher') or r.get('source')).casefold()
    topic = entry['topic']
    has = lambda pattern: bool(re.search(pattern, t, re.I))
    if group == 'motorsport':
        if (entry.get('audit_reason')=='legacy_motorsport_index' and 'ewrc-results' in publisher
                and not has(EVENT+'|WRC|Rally1|Rally2|勝田|Katsuta|standings|points')):
            return 'extra','results_index'
        if topic in ('F1','WRC') or entry['lane'] == 'priority' or has(EVENT):
            return 'main', ''
        if entry['lane']=='audit' or (recovery and not direct(r)):
            return 'extra','secondary_motorsport'
        return 'main',''
    if policy == POLICY and group=='games_mobile_audio' and not entry.get('change'):
        # Only demote weak search evidence. Product announcements and safety alerts win.
        if r.get('timestamp_basis')=='google_news_index' and not re.search(
                IMPORTANT+'|'+SUNSET+'|'+EVENT+r'|widespread|confirmed|official fix|adds? (?:new |support)|codec|LDAC|LE Audio',
                t+' '+desc,re.I):
            if re.fullmatch(r'(?:account|(?:wireless|in[- ]ear|wired|bluetooth) (?:headphones?|earphones?|earbuds?))'
                            r'(?: [-–|] (?:shenzhen audio|shenzhenaudio|linsoul|musicteck))?', t):
                return 'park','store_navigation'
            if has(r'not working (?:after|since)|stopped working after|動かない|使えなくなった'):
                return 'extra','individual_issue'
            if has(r'\b(?:gets?|receives?) (?:a )?(?:new )?(?:software|firmware) update\b'):
                return 'extra','check_device_update'
    handheld = topic == 'handhelds' or has(HAND)
    if has(r'linux kernel|linux driver|linux distro|GE-Proton|Proton Upscalers|SteamOS [\d.]+|Linux向け|Linuxカーネル') and not has(r'price|価格|新機種|新製品|hardware launch|搭載モデル'):
        return 'park','linux_software'
    if (handheld or topic=='smartphones') and not has(r'価格|予約|搭載モデル|新機種|pre.?order|new model|price|teardown|recall|[$€¥]\d'):
        if has(r'whatsapp|ayaspace|display settings|スタンバイモード設定|設定方法|Steam Deck black screen|firmware update|ios app|アプリ更新|アプリ配信'):
            return 'park','mobile_software'
    if handheld and (has(HARDWARE) or has(r'linux[- ](?:based |powered )?handheld|linux搭載')) and not has('firmware update|アップデート配信'):
        return 'main',''
    if has(r'^(?:\[?(?:FS|WTB|WTS|WTT)(?:[/ :\]]|$)|for sale\b|購入相談|おすすめ教えて)|lightly used.+for sale|looking for .*(?:iems?|dac|earphone|headphone)|what .+ should i buy'):
        return 'park','marketplace_or_request'
    if has(r'^(?:widget|writer|top free apps|技术支持主页|product registration|register - \S+)$'):
        return 'park','placeholder'
    if has(r'\b(?:linux|ubuntu|fedora|debian|arch linux|steamos|proton|bazzite)\b') and not handheld:
        if not has(r'windows|新製品|new (?:cpu|gpu)|hardware launch'):
            return 'park','linux_software'
    if (topic=='image_video' or has(MEDIA)) and not has(r'利用上限|料金プラン|usage limit|subscription plan|coding agent'):
        return 'park','generated_media'
    if has(r'レビュー|比較検証|実測|\breviews?\b|\bbenchmarks?\b|im test\b') and not has(r'year in review|in review:|review of the year'):
        if has(OTHER) and not has(r'GPU performance|CPU performance|CPU性能|GPU性能'):
            return 'park','non_processor_review'
        if topic in ('wired','portable_dac','bluetooth_dac','tws','game_peripherals','displays','pc_peripherals'):
            return 'park','accessory_review'
        if group=='pc_hardware' and not has(CPU):
            return 'extra','unclear_review'
    if topic=='emulators' or has(r'\bemulator\b|エミュレータ|(?:dolphin|xbased|rpcs3|pcsx2).*(?:graphics|update|release|emulation)'):
        if re.search(r'大型|初公開|新登場|new emulator|first (?:public )?release|major|overhaul|new backend|adds support for|rewrite|初対応|大幅',t+' '+desc,re.I):
            return 'main',''
        if has(r'丸め修正|軽微|typo|translation only|bump dependencies|minor (?:fix|update)|nightly build|hotfix only'):
            return 'park','maintenance'
        if r.get('timestamp_basis')=='github_release_published':
            return 'main',''
        return 'extra','check_release_scale'
    if topic in ('smartphones','handhelds') or handheld:
        if has(HARDWARE): return 'main',''
        if has(r'\bios\s*\d|ipados|android \d|one ui|firmware|app preview|os update|セキュリティパッチ|アップデート|新機能|ソフトウェア|ファームウェア|機能追加|steamos|linux kernel'):
            return 'park','mobile_software'
    if topic=='azur_lane' or has('アズールレーン|azur lane'):
        if re.search(r'メンテナンス|イベント|復刻|コラボ|maintenance|event|collab|rerun',t+' '+desc,re.I):
            return 'main',''
        return 'extra','check_game_schedule'
    if policy in ("focus2", POLICY) and group in ('ai','pc_hardware'):
        if has(SUNSET) or (group=='ai' and has(AI_CHANGE)):
            return 'main',''
    if has(IMPORTANT) or entry.get('change') or r.get('timestamp_basis')=='page_change_observed':
        return 'main',''
    if group=='pc_hardware' and (has(r'ノート|laptop|notebook') and has(r'review|レビュー') and not has(r'CPU性能|GPU性能|processor test|GPU review|CPU review|GPUレビュー|CPUレビュー|GPU test|VRAM|CPU test|performance|ベンチマーク')):
        return 'extra','check_processor_scope'
    if topic=='windows' or (group=='pc_hardware' and has(r'\bwindows\s*(?:10|11|12|update)')):
        return 'extra','check_windows_impact'
    if has(EVENT) or re.search(EVENT,desc,re.I) or (has(CPU) and has('review|benchmark|比較|実測|レビュー')):
        return 'main',''
    if not direct(r) and (re.search(FORUM,publisher) or 'microsoft store' in publisher or
                          'help center' in publisher or 'documentation' in publisher):
        return 'extra','support_or_catalog'
    if entry['lane']=='audit' or (recovery and entry['lane']=='discovery'):
        return 'extra','check_relevance'
    return 'main',''

def event_key(name):
    # Related-source hints only. Never merge price reports with reviews or launches.
    models=re.findall(r'\b(?:rtx|gtx|rx|ryzen|snapdragon|iphone|galaxy s|gpt|gemini|claude)[ -]?(?:[3579] )?\d+(?:\.\d+)?(?:\s?(?:ti|super|ultra|xtx|xt|pro|max|plus|x3d|hx))*\b',name)
    stages=[k for k,p in (
        ('price',r'price|価格|[$€¥]'),('review',r'review|benchmark|レビュー|実測'),
        ('order',r'pre.?order|予約'),('sale',r'available|発売開始'),
        ('reveal',r'unveil|announc|introduc|発表|披露')) if re.search(p,name)]
    if len(models)==1 and len(stages)==1 and not re.search(r'rumou?r|leak|リーク|噂',name):
        return ('model',re.sub(r'[- ]','',models[0]),stages[0],tuple(sorted(re.findall(r'\d+|米国|国内|海外|\b(?:us|jp|eu|japan|china)\b',name))))
    return ('headline',tuple(sorted(re.findall(r'[\w+%$¥€.-]+',name.replace('–',' ').replace('—',' ')))))

def split(group, rows, stats, recovery, *, policy=POLICY):
    monitors = {}
    main, extra, bundles = [], [], defaultdict(list)
    for e in rows:
        route, reason = classify(group,e,recovery,policy=policy)
        cid, r = e['candidate_id'],e['candidate']
        if route=='park':
            stats['parked'][cid]=reason
            continue
        if route=='extra':
            extra.append((e,reason))
            continue
        # Share the lookup, never conflate dated reports or confirmed changes.
        # Every original ID and observation stays available in the audit.
        if (policy in ("focus2", POLICY) and r.get('timestamp_basis') == 'page_change_observed'
                and direct(r) and not r.get('date_jst') and not r.get('published_utc')
                and not recovery and not e.get('change')):
            key = (e['topic'], r['url'])
            first = monitors.setdefault(key, cid)
            if first != cid:
                stats['aliases'].setdefault(first, []).append(cid)
                stats['alias_types'][first] = 'monitor_observations'
                continue
        main.append(e)
        # Share research for matching reports. Keep each source and fact addressable.
        name = normalize('NFKC',headline(r)).casefold()
        key = event_key(name)
        if (len(name)>=24 or key[0]=='model') and r.get('date_jst') and not e.get('change'):
            bundles[(e['topic'],r['date_jst'],key)].append(e)
    related = {}
    for batch in bundles.values():
        if len(batch)<2: continue
        batch.sort(key=lambda e:(not direct(e['candidate']),e['candidate'].get('source_role')!='official',e['candidate_id']))
        ids=[e['candidate_id'] for e in batch]
        related[ids[0]]=ids[1:]
    stats.update(parked_reasons=dict(Counter(stats['parked'].values())),
                 confirmation_units=len(main),supplement_count=len(extra),
                 supplement_ids={e['candidate_id']:reason for e,reason in extra},
                 related=related, direct_count=sum(direct(e['candidate']) for e in main))
    return main, extra
