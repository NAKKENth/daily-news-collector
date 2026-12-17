"""Primary ownership for the four Work digests, applied after legacy triage."""
import re
from urllib.parse import urlsplit

from quality import HAND, PHONE, RACING
from work_v04 import clean, direct, route, title, topic

DOMAINS = {
    'motorsport': (),
    'pc_hardware': (
        'processors', 'memory_storage', 'semiconductors', 'ai_hardware',
        'windows', 'displays', 'pc_peripherals', 'pc_technology',
    ),
    'ai': (
        'services', 'models', 'local_ai', 'agents', 'image_video', 'plans_limits',
    ),
    'games_mobile_audio': (
        'racing_games', 'emulators', 'handhelds', 'smartphones', 'azur_lane',
        'game_peripherals', 'wired', 'portable_dac', 'bluetooth_dac', 'tws',
    ),
}

LEGACY_DOMAINS = {
    ('pc_ai', 'pc'): ('pc_hardware', 'pc_technology'),
    ('pc_ai', 'ai'): ('ai', 'services'),
    ('pc_ai', 'smartphones'): ('games_mobile_audio', 'smartphones'),
}
PC = 'pc_hardware'
AI = 'ai'
GAMES = 'games_mobile_audio'

# Subject cues in the headline have precedence over mentions in a summary or feed name.
MOBILE_DEVICE = PHONE + (
    r'|\b(?:iPhone|iPad(?:OS)?|iOS|One UI|ColorOS|Galaxy (?:Tab|[SZ]\d)|'
    r'Android (?:Drop|\d+)|foldables?|mobile phones?|(?:Redmi|Honor|vivo|Oppo|iQOO|OnePlus) '
    r'(?:[\w-]+ ){0,2}\d[\w-]*|Motorola (?:Edge|Signature|Razr|Moto G)\b)\b|タブレット|iPhone|スマホ'
)
MOBILE_CHIP = r'\b(?:Snapdragon|Dimensity|Exynos|Tensor G\d+|Apple A\d+)\b'
AUDIO_CODEC = r'\b(?:LE Audio|USB Audio|UAC[12]|Auracast|aptX(?: Lossless)?|LDAC|LC3|LHDC|Bluetooth Codec)\b'
SPEAKER_MONITOR = r'\b(?:studio monitors?|iLoud (?:Micro Monitor|MTM))\b|スタジオモニター'
BT_DAC = r'\b(?:Bluetooth (?:(?:USB|portable) )?(?:DAC|(?:audio )?receiver)|BTR\s?\d+)\b|Bluetooth.*レシーバー'
PORTABLE_DAC = r'\b(?:(?:USB|portable|dongle) (?:audio )?DAC|DAC dongle)\b|ポータブルDAC'
WIRED = r'\b(?:wired (?:headphones?|earphones?|earbuds?)|IEMs?|in-ear monitors?|headphones?|earphones?)\b|有線イヤホン|有線ヘッドホン'
TWS = r'\b(?:true wireless|TWS|AirPods|wireless (?:buds|earbuds)|earbuds)\b|完全ワイヤレス'
EMU = r'\b(?:emulators?|RPCS3|PCSX2|Xenia|Azahar|Cemu|xemu|xbased|TeknoParrot|Dolphin Emulator)\b|エミュレータ'
GAME_ACCESSORY = (
    r'\b(?:gamepads?|(?:game|gaming|Xbox|Switch|PS[45]|wireless) controllers?|'
    r'DualSense|Wolverine V\d+|8BitDo|game controllers?|racing wheels?|wheelbase|'
    r'sim racing pedals|force feedback|Fanatec|Thrustmaster|Simagic|Simucube|'
    r'gaming (?:keyboards?|mice|mouse|headsets?))\b'
    r'|ハンコン|ゲーム(?:用)?(?:コントローラー|パッド)|ゲーミング(?:マウス|キーボード|ヘッドセット)'
)
PC_ACCESSORY = r'\b(?:keyboards?|mice|mouse|webcams?|trackballs?|USB hubs?|docks?|KVM switches?|capture cards?|stream deck)\b|キーボード|マウス|ドッキングステーション'
MEMORY = r'\b(?:DRAM|DDR[456]|LPDDR\d?X?|NAND|SSDs?|HBM\d?E?|GDDR\d?|CUDIMMs?|CSODIMMs?|NVMe)\b|メモリ価格|フラッシュメモリ'
CHIPS = (
    r'\b(?:semiconductors?|foundr(?:y|ies)|wafers?|lithography|chipmaking|'
    r'(?:chip|silicon) (?:exports?|supply|shortage|manufacturing|production)|'
    r'TSMC|ASML|CoWoS|[123457]\s?nm(?:-class)?)\b|半導体|先端パッケージ'
)
CHIP_FACT = (
    r'\b(?:manufactur\w*|wafer\w*|foundr\w*|fabricat\w*|supply|shipments?|'
    r'production|shortage|export\w*|capacity|contracts?|order\w*|'
    r'(?:chip|memory|DRAM|LPDDR\d?X?|NAND|HBM|wafer) (?:prices?|pricing))\b|'
    r'生産|製造|供給|出荷|量産|ウェハ|輸出|価格動向'
)
AI_DEVICE = (
    r'\b(?:AI (?:chips?|accelerators?|silicon|servers?|GPUs?)|'
    r'inference accelerators?|Trainium\s?\d*|Inferentia\s?\d*|'
    r'TPUs?\s?v?\d*|(?:Vera )?Rubin|Vera RTX PRO|Blackwell|Jalapeno|Cerebras|'
    r'Instinct MI\d+\w*|NVIDIA (?:H|B|GB)\d{2,3}\w*)\b|AI半導体|AIアクセラレータ'
)
PROCESSOR = r'\b(?:CPUs?|GPUs?|NPUs?|Ryzen|GeForce|Radeon|Core Ultra|Xeon|EPYC|Arc (?:A|B)\d+|processors?)\b|プロセッサ|グラフィックスカード'
HARDWARE_ACTION = (
    r'\b(?:announc\w*|unveil\w*|ship\w*|releas\w*|launch\w*|'
    r'benchmark\w*|performance|faster|selling|buys?|suppl\w*|'
    r'availability|available|deploy\w*|TOPS|FLOPS|VRAM|silicon|specs?)\b|'
    r'発表|発売|性能|供給|出荷|量産|仕様'
)
SOFTWARE = (
    r'\b(?:ChatGPT|Codex|Claude(?: Code)?|Gemini|Grok|Copilot|NotebookLM|'
    r'OpenCode|Ollama|llama\.cpp|LM Studio|vLLM|LLMs?|VLMs?|diffusion models?|'
    r'open[- ]weights?|(?:AI|language|vision|reasoning) models?|generative AI|AI agents?|'
    r'Nano Banana|Midjourney|Nemotron|Amazon Ergo)\b'
    r'|生成AI|ローカルAI|AIエージェント|画像生成|動画生成|オープンウェイト'
)
SOFTWARE_FACT = (
    r'\b(?:(?:new|open[- ]weight|generative|reasoning|language|vision|coding) (?:AI )?models?|'
    r'open[- ]weights?(?: models?)?|model weights|inference engine|'
    r'OpenCode Mobile|Nemotron|Unlimited-SVG|'
    r'AI agents? (?:can|gets?|gain\w*|support\w*)|'
    r'(?:ChatGPT|Claude|Gemini|Grok|Copilot|Codex|OpenCode|Ollama|vLLM) '
    r'(?:can|now|gets?|gain\w*|adds?|rolling|rolls?|launch\w*|releas\w*|plans?|usage|'
    r'pricing|quotas?|agents?|plugins?|app|for |on |service|outage|features?|runs?|supports?))\b'
    r'|利用制限|画像生成|動画生成|オープンウェイト|ローカルAI'
)
AI_TOPICS = {
    'plans_limits': r'\b(?:pricing|rate cards?|token-based pricing|quotas?|usage limits?|rate limits?|subscriptions?|billing|API credits|plan comparison|(?:Gemini|Claude|ChatGPT) .{0,25}(?:limits|plan|referral))\b|料金|利用(?:上限|制限|枠)|価格改定',
    'image_video': r'\b(?:Nano Banana|Sora|Veo|Midjourney|Unlimited-SVG|diffusion|(?:image|video) generat\w*|text.to.(?:image|video))\b|画像生成|動画生成',
    'local_ai': r'\b(?:local (?:AI|LLMs?|inference|models?)|runs? locally|on-device (?:AI|inference|LLM)|Ollama|llama\.cpp|LM Studio|quantiz\w*)\b|ローカルAI',
    'agents': r'\b(?:AI agents?|agentic|coding agents?|Codex|Claude Code|OpenCode|Antigravity)\b|AIエージェント',
    'models': r'\b(?:models?|LLMs?|VLMs?|open[- ]weights?|benchmarks?|Nemotron|Amazon Ergo|GPT-\d)\b|モデル|オープンウェイト',
}
DISPLAY = r'\b(?:monitors?|OLED|Mini[- ]?LED|QD-OLED|LCD panels?|display panels?)\b|モニター|パネル技術'

# Whole subjects or explicit index shapes. A word such as TV, price, or gaming is
# insufficient on its own. Related products or independent facts keep the row visible.
INDEX_TITLE = (
    r'^(?:news|latest articles|home|about us|member login|all accessories|'
    r'Outlook - Microsoft|LOGIN to .+ - My Apps - Microsoft|TSMC Online|My Intel Dashboard)$'
    r'|\bnews and reviews, page \d+ of \d+\b'
)
ENTERTAINMENT = (
    r'\b(?:Disney\+ (?:and Hulu|streaming|premium add-ons)|'
    r'Hulu \+ Live TV|Apple TV (?:just added|adds?)|'
    r'(?:Blu-ray|physical movies|classic movies) (?:discs are returning|in (?:its|their) stores|on Apple TV)|'
    r'Best Buy (?:confirms Blu-ray|is selling physical movies)|'
    r'trailer for (?:Amazon MGM|Disney|Warner Bros))\b'
)
UNRELATED = (
    r'\b(?:MLB.{0,40}lockout|salary cap ads|'
    r'(?:UN chief|UN Secretary.General).{0,60}climate change|'
    r'(?:Prada|Versace|Gucci).{0,50}(?:refashions itself|fashion group)|'
    r'(?:Tesla|Ford|Toyota).{0,35}(?:registrations|EV sales).{0,30}(?:rise|fall|drop)|'
    r'(?:FDA|CDC) as acting commissioner|rocket after historic launch|'
    r'central banks.{0,50}global payments systems attacks|US manufacturing PMI|'
    r'advances? to .{0,30}World Cup)\b'
)
PROMOTION = (
    r'^(?:Gift .+ for less than half price|(?:\S+ )?save \$[\d,.]+ on .+|'
    r'\S+ .{0,65}\d+% off (?:at|on) .+)|\b(?:are running .buy two get one free.|'
    r'\d+(?:\.\d+)?-inch .{0,65}monitor drops? to a record low)\b|^【本日みつけたお買い得品】'
)
NEWS_FACT = (
    r'\b(?:new model|new product|security advisory|recall|CVE-\d|'
    r'firmware|launch date|release notes|patch notes|first (?:benchmark|review)|'
    r'pricing change|price increase|subscription change|usage (?:limits?|credits)|'
    r'rate[- ]limit resets?|pre[- ]?orders?)\b'
    r'|発売日|価格改定|供給|予約開始|脆弱性|リコール|新機能'
)
SUPPORT_TITLE = (
    r'\b(?:I (?:forgot|cannot access|am stuck|need my MFA reset)|'
    r'(?:lost|forgot) (?:my |the )?(?:login|password|licen[cs]e key)|'
    r'Outlook (?:error|login problem)|not receiving emails|reset my password|'
    r'cannot log in to my|can.t login to my|unable to start power point)\b'
)
AI_PRODUCT = (
    r'\b(?:dedicated (?:AI|ChatGPT|Claude) (?:handheld|device)|'
    r'AI-powered compute module|Muse Charm|AI supercomputer)\b'
    r'|AI.{0,28}(?:専用|搭載).{0,12}デバイス'
)
WINDOWS_FACT = (
    r'\bWindows (?:Insider|Server|Update|\d+|driver|security|kernel)\b|'
    r'\b(?:releases?|updates?|fix(?:es)?|patch(?:es)?)\b.{0,24}\bWindows\b'
)
STEAM_PRODUCT_TITLE = r'\b(?:build your own (?:CPU|GPU)|\d+ years of a legend)\b'


def matches(pattern, text):
    return bool(re.search(pattern, text, re.I))


def ai_topic(text):
    return next((key for key, pattern in AI_TOPICS.items() if matches(pattern, text)), 'services')


def steam_product(row, headline):
    if clean(row.get('publisher')).casefold() != 'steam':
        return False
    url = urlsplit(row.get('url') or '')
    return (
        url.hostname == 'store.steampowered.com' and bool(re.match(r'/app/\d+(?:/|$)', url.path))
        or matches(STEAM_PRODUCT_TITLE, headline)
    )


def classify(row, old_group):
    """Return (owner, topic, reason). Each article has one primary owner."""
    old_topic = row.get('topic')
    fallback = LEGACY_DOMAINS.get((old_group, old_topic))
    if old_group == 'motorsport':
        return old_group, topic(row, old_group), 'legacy_motorsport'
    headline = title(row)
    if row.get('timestamp_basis') == 'page_change_observed':
        if old_group == 'pc_ai' and old_topic == 'ai':
            return AI, ai_topic(headline), 'ai_page_monitor'
        return (*(fallback or (GAMES, old_topic or 'other')), 'legacy_page_monitor')
    if old_group == 'games_handhelds' and row.get('timestamp_basis', '').startswith('github_'):
        return GAMES, old_topic or 'other', 'game_project_release'
    if old_group == 'games_handhelds' and steam_product(row, headline):
        return GAMES, old_topic or 'other', 'steam_product_subject'
    if old_group == 'audio' and matches(SPEAKER_MONITOR, headline):
        return GAMES, old_topic or 'other', 'audio_speaker_subject'
    if matches(r'\bazur lane\b|アズールレーン', headline):
        return GAMES, 'azur_lane', 'game_title'
    if matches(EMU, headline) and (old_topic == 'emulators' or not matches(SOFTWARE_FACT, headline)):
        return GAMES, 'emulators', 'emulator_subject'

    software = matches(SOFTWARE_FACT, headline)
    if matches(AI_PRODUCT, headline) and not software:
        return PC, 'ai_hardware', 'ai_hardware_subject'
    # A device launch that lists its chip, AI features or a gaming monitor's
    # display specs keeps the actual product in its primary digest.
    if matches(HAND, headline) and (old_topic == 'handhelds' or not software):
        return GAMES, 'handhelds', 'handheld_subject'
    if matches(GAME_ACCESSORY, headline):
        return GAMES, 'game_peripherals', 'game_accessory_subject'
    if matches(RACING, headline) and (old_topic == 'racing_games' or not software):
        return GAMES, 'racing_games', 'racing_game_subject'

    mobile = matches(MOBILE_DEVICE, headline)
    chip = matches(CHIPS, headline)
    memory = matches(MEMORY, headline)
    component_fact = (chip or memory or matches(MOBILE_CHIP, headline)) and matches(CHIP_FACT, headline)
    panel_fact = matches(
        r'\b(?:making|manufacturing|producing|mass.producing|supplying|shipping)\b.{0,55}'
        r'\b(?:OLED|LCD|MicroLED|display panels?)\b|'
        r'\b(?:OLED|LCD|MicroLED|display panels?)\b.{0,30}\b(?:supply|production|shipments?)\b|'
        r'パネル.{0,16}(?:量産|供給|製造)',
        headline,
    )
    mobile_release = mobile and matches(
        r'\b(?:goes official|revealed|debut\w*|launch\w*|leak\w*|review|specs?|'
        r'beta|update|announc\w*|roll\w*|battery|camera|screen|stuck on)\b|発表|発売|更新',
        headline,
    )
    if component_fact and not mobile_release:
        return PC, 'memory_storage' if memory else 'semiconductors', 'component_supply_or_manufacturing'
    if panel_fact and not software:
        return PC, 'displays', 'display_production_subject'
    if matches(AI_DEVICE, headline) and (
        matches(HARDWARE_ACTION, headline) and not software
        or not (software or mobile) and not matches(SOFTWARE, headline)
    ):
        return PC, 'ai_hardware', 'ai_hardware_subject'
    # Hardware that runs software is distinct from software that runs on
    # hardware. Keep explicitly co-announced models under the first headline fact.
    if software and (matches(SOFTWARE, headline) or not mobile):
        if matches(AI_DEVICE, headline) and matches(r'\b(?:chip|accelerator|GPU)\b.*\b(?:and|alongside)\b.*\bmodel\b', headline):
            return PC, 'ai_hardware', 'hardware_first_in_joint_announcement'
        return AI, ai_topic(headline), 'ai_software_subject'
    if matches(BT_DAC, headline):
        return GAMES, 'bluetooth_dac', 'audio_subject'
    if matches(PORTABLE_DAC, headline):
        return GAMES, 'portable_dac', 'audio_subject'
    if matches(TWS, headline) or (matches(AUDIO_CODEC, headline) and not mobile and old_group != 'audio'):
        return GAMES, 'tws', 'audio_subject'
    if matches(WIRED, headline) and (old_group != 'audio' or old_topic == 'wired'):
        return GAMES, 'wired', 'audio_subject'
    if mobile or (old_group == 'pc_ai' and old_topic == 'smartphones'):
        return GAMES, 'smartphones', 'mobile_subject' if mobile else 'legacy_topic'
    if matches(WINDOWS_FACT, headline) and not matches(SOFTWARE, headline):
        return PC, 'windows', 'windows_subject'
    if memory and not matches(SOFTWARE, headline):
        return PC, 'memory_storage', 'memory_storage_subject'
    if chip and not matches(SOFTWARE, headline):
        return PC, 'semiconductors', 'semiconductor_subject'
    if matches(DISPLAY, headline) and not matches(SOFTWARE, headline):
        return PC, 'displays', 'display_subject'
    if (
        matches(PC_ACCESSORY, headline) and not matches(SOFTWARE, headline)
        and (old_group == 'pc_ai' or matches(r'\bPC\b|productivity|office|デスクトップ', headline))
    ):
        return PC, 'pc_peripherals', 'pc_accessory_subject'
    if matches(PROCESSOR, headline) and (
        not matches(SOFTWARE, headline)
        or matches(r'\b(?:CPU|GPU|NPU)\b.{0,15}(?:が再び主役|takes center stage)', headline)
    ):
        return PC, 'processors', 'processor_subject'
    if old_group == 'audio':
        return GAMES, old_topic or 'other', 'legacy_topic'
    if old_group == 'games_handhelds':
        return GAMES, 'game_peripherals' if old_topic == 'peripherals' else old_topic or 'other', 'legacy_topic'
    if fallback and fallback[0] == AI:
        return AI, ai_topic(headline), 'legacy_topic'
    return (*(fallback or (PC, old_topic or 'other')), 'legacy_topic')


def investigation_lane(row, old_group, owner, assigned_topic):
    if old_group == 'motorsport':
        lane = route(row, old_group)
        return lane, 'legacy_motorsport_index' if lane == 'audit' else None

    headline = title(row)
    evidence = headline + ' ' + clean(row.get('description'))
    if not matches(NEWS_FACT, evidence):
        if matches(INDEX_TITLE, headline) and row.get('timestamp_basis') != 'page_change_observed':
            return 'audit', 'index_or_navigation'
        if matches(PROMOTION, headline):
            return 'audit', 'retail_or_referral_promotion'
    if old_group == 'audio' and matches(SPEAKER_MONITOR, headline) and not matches(
        '|'.join((AUDIO_CODEC, BT_DAC, PORTABLE_DAC, WIRED, TWS)), evidence,
    ):
        return 'audit', 'out_of_scope_studio_speaker'
    has_topic = matches(
        '|'.join((SOFTWARE, AI_DEVICE, CHIPS, MEMORY, PROCESSOR, MOBILE_DEVICE, AUDIO_CODEC,
                  BT_DAC, PORTABLE_DAC, WIRED, TWS, EMU, RACING, HAND, GAME_ACCESSORY, PC_ACCESSORY,
                  DISPLAY, WINDOWS_FACT, AI_PRODUCT)),
        headline,
    )
    if not (has_topic or matches(NEWS_FACT, evidence) or matches(SOFTWARE + '|' + SOFTWARE_FACT, evidence)):
        if matches(ENTERTAINMENT, headline):
            return 'audit', 'unrelated_entertainment'
        if matches(UNRELATED, headline):
            return 'audit', 'unrelated_general_news'
        if clean(row.get('publisher')).casefold() == 'microsoft learn' and matches(SUPPORT_TITLE, headline):
            return 'audit', 'individual_account_or_support_request'

    # Keep the original priority hint even when ownership changes. Add the
    # destination's existing priority vocabulary where the old path lacked it.
    priority_group = 'pc_ai'
    if owner == GAMES and assigned_topic != 'smartphones':
        priority_group = 'audio' if assigned_topic in ('wired', 'portable_dac', 'bluetooth_dac', 'tws') else 'games_handhelds'
    if any(route(row, group) == 'priority' for group in {old_group, priority_group}):
        return 'priority', None
    return ('direct' if direct(row) else 'discovery'), None
