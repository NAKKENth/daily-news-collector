"""Narrow known noisy discovery routes and correct verified official endpoints."""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

QUERIES = {
    'games_handhelds-valve-steam-deck': 'site:store.steampowered.com/news ("Steam Deck" OR SteamOS OR Proton OR "Steam Client") when:4d',
    'games_handhelds-steam-racing-updates': 'site:store.steampowered.com/news (racing OR "Assetto Corsa" OR Forza OR iRacing OR "Gran Turismo" OR WRC OR "Le Mans Ultimate" OR Automobilista OR "Need for Speed") when:4d',
    'pc_ai-itmedia-mobile': 'site:itmedia.co.jp/mobile/ when:4d',
    'audio-jbl': '(site:news.jbl.com OR site:jbl.com) (earbuds OR headphones OR headset OR TWS OR firmware OR Auracast OR "LE Audio") (announcement OR announces OR launch OR release OR update OR new OR preorder OR availability) when:4d',
    'audio-bluetooth-sig': 'site:bluetooth.com ("LE Audio" OR Auracast OR codec OR "High Data Throughput" OR audio) (specification OR release OR update OR announces OR adoption OR interoperability) when:4d',
    'audio-android-authority-tws': 'site:androidauthority.com (earbuds OR headphones OR AirPods OR TWS OR "Bluetooth audio" OR Auracast) when:4d',
    'games_handhelds-ayn': '(site:ayntec.com OR site:ayn.hk) (Odin OR Thor OR Loki OR handheld OR firmware OR preorder) when:4d',
}


def upgrade(cfg):
    for source in cfg['sources']:
        key = source['id']
        if key in QUERIES:
            source['query'] = QUERIES[key]
        if key == 'pc_ai-itmedia-mobile':
            source.update(kind='rss', feed_url='https://rss.itmedia.co.jp/rss/2.0/mobile.xml',
                          homepage='https://www.itmedia.co.jp/mobile/', direct_discovery=False)
        if key == 'games_handhelds-ayn':
            # ayn.hk's own Store link points here; the former /collections/all
            # on ayn.hk 404'd. Leave official company site as homepage.
            source['listing_urls'] = ['https://www.ayntec.com/']
            source['domain'] = 'ayntec.com'
        if key in ('games_handhelds-steam-racing-updates','games_handhelds-valve-steam-deck'):
            # Generic storefront RSS discovery is not a news-hub route.
            source['direct_discovery'] = False
    return cfg


if __name__ == '__main__':
    src = ROOT/'sources.json'
    cfg = upgrade(json.loads(src.read_text(encoding='utf-8')))
    src.write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with (ROOT/'sources_catalog.csv').open('w',encoding='utf-8-sig',newline='') as f:
        keys = list(dict.fromkeys(k for s in cfg['sources'] for k in s))
        w = csv.DictWriter(f,fieldnames=keys)
        w.writeheader()
        for s in cfg['sources']:
            w.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in s.items()})
