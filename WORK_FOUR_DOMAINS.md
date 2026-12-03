# Work向け4分野 v0.4 改修・検証

この資料は初回の検証を記録しています。再判定した分類と最新の取得手順・運用案は [追加検証](WORK_FOUR_DOMAINS_FINAL.md) を参照。

## 引き継ぎと実装

- 改修起点は GitHub の既定ブランチ `main` の `1e7fdb88711aaf27658d87df227454bf2534fc83`（2026-12-03 17:58:39 JST）。チェックアウト直後の作業ツリーはクリーン。もう一つのリモートブランチは `v0.4-motorsport-preflight`（`cfc5fd6`）。作業は `codex/work-four-domains`。
- 回帰基準は `ccd8c190f09a406c58d9bc2f09c0542a2f63c338`。2026-12-02 JSTを対象とした、翌朝05:16 JST公開の `core` 出力を使用。固定コミットから改修起点までの実装・設定差分はゼロ。 [改修起点](https://github.com/NAKKENth/daily-news-collector/commit/1e7fdb88711aaf27658d87df227454bf2534fc83) · [固定コミット](https://github.com/NAKKENth/daily-news-collector/commit/ccd8c190f09a406c58d9bc2f09c0542a2f63c338)
- README、運用接続資料、更新資料、検証記録、v0.4の導入履歴、収集・分類・アーカイブの実装、設定、Actions、テスト、最新と固定時点の出力を確認。リポジトリ上に `AGENTS.md` や旧Codex専用の引き継ぎ資料は見つからなかった。最新のSQLiteを読み取り専用で確認し、候補16,217行、実行52回、日付別基準14日、回収台帳3,333行を確認。
- 既存の収集1回で生成したJSON・回収・取得実績を再利用する。従来の `work_preflight` と公開パスに加え、ルートmanifestの `work_four_domains` が新形式を指す。新形式は `data/archive/YYYY-MM-DD/work_four_domains/` に保存し、同じ対象日の次の成功で更新する。過去日の見逃しは `recovery` に元の日付付きで出す。過去日の旧アーカイブは従来どおり直近6日を更新する。新形式の過去日のスナップショットはその日を対象にした最後の成功時点のもの。
- 主担当は対象製品・変更内容の見出し上の根拠を優先する。AIチップの供給、CPU/NPU、独立したパネル製造は `pc_hardware`、モデルやエージェントの新機能は `ai`、端末やゲーム専用周辺機器は `games_mobile_audio`。複数の明確な発表を含む見出しは主題順で主担当を一つ選ぶ。曖昧な候補は通常レーンに残し、元データと分類理由を詳細JSONに保存する。モータースポーツは従来の小カテゴリー補正・レーン規則を再利用する。
- 新形式のMarkdownは候補行を各1回表示する。同じ見出しでも独立した原典、製品の差、発表・予約・販売段階を確認できる。調査束は参考情報。S/A/Bと採否はWorkで判断する。

## 候補数と回帰結果

候補数は対象日分と日時不明分を含む。見逃し回収は別集計。固定データの日時不明は47件（旧 `pc_ai` 38・`audio` 9、新 `ai` 38・`games_mobile_audio` 9）。

| 形式・担当 | 固定候補 | 固定回収 | 最新候補 | 最新回収 |
|---|---:|---:|---:|---:|
| 旧 motorsport | 227 | 251 | 342 | 288 |
| 旧 pc_ai | 502 | 382 | 683 | 433 |
| 旧 games_handhelds | 67 | 274 | 190 | 308 |
| 旧 audio | 97 | 184 | 143 | 203 |
| 新 motorsport | 227 | 251 | 342 | 288 |
| 新 pc_hardware | 199 | 243 | 333 | 275 |
| 新 ai | 261 | 135 | 292 | 154 |
| 新 games_mobile_audio | 206 | 462 | 391 | 515 |
| **各形式の合計** | **893** | **1,091** | **1,358** | **1,232** |

暫定参考値からの担当変更は固定18件、最新25件。固定18件の内訳は `ai → pc_hardware` 4、`games_mobile_audio → pc_hardware` 1、`pc_hardware → ai` 3、`games_mobile_audio → ai` 1、`ai → games_mobile_audio` 4、`pc_hardware → games_mobile_audio` 5。回収は別に固定10件、最新11件の担当を再判定した。参考値との差は固定で `0 / −3 / −4 / +7`。たとえばJalapeno向けチップ供給はハードウェア、Nemotronのモデル性能とOpenCode Mobileのエージェント機能はAI、iOSベータとゲーム用マウスはモバイル／ゲーム側が受け持つ。旧担当キーから新担当キーに変わった数は固定666件、最新1,017件で、分野名の再編も含む。

| 固定・形式 | priority | direct | discovery | audit |
|---|---:|---:|---:|---:|
| 旧 motorsport | 25 | 53 | 130 | 19 |
| 旧 pc_ai | 218 | 126 | 158 | 0 |
| 旧 games_handhelds | 9 | 16 | 42 | 0 |
| 旧 audio | 15 | 25 | 57 | 0 |
| 新 motorsport | 25 | 53 | 130 | 19 |
| 新 pc_hardware | 31 | 56 | 98 | 14 |
| 新 ai | 175 | 37 | 33 | 16 |
| 新 games_mobile_audio | 35 | 62 | 104 | 5 |
| 新 motorsport 回収 | 20 | 1 | 160 | 70 |
| 新 pc_hardware 回収 | 17 | 3 | 223 | 0 |
| 新 ai 回収 | 25 | 0 | 110 | 0 |
| 新 games_mobile_audio 回収 | 78 | 2 | 382 | 0 |

旧レーンも元候補行数で集計した。旧indexの `lane_counts` は同一見出し束換算のため、旧4分野の見出し束数は順に225、502、63、94。

- 固定候補のauditは54件。従来のモータースポーツ索引19件に加え、新規振り分けは35件。内訳は索引・ナビゲーション6、個別アカウント・サポート相談8、通常販促6、配信サービス・映像作品6、無関係な一般ニュース9。回収のaudit 70件はモータースポーツに従来規則を適用したもの。最新候補ではauditは54件（うち新規33件）。
- 固定・最新とも欠落0、同一候補IDとURLの重複追加0、対象日枠と回収枠の候補ID重複0。固定32件分、最新47件分のURL再出現は、同じ監視ページの異なる変更観測。元の観測時点とIDを保持した。同じ話題の別記事・転載はWorkで照合する。
- 旧・新で候補本体の全フィールドを照合し、日付付き／不明／回収の区分を含めて一致。旧4分野のWork出力を両コミットからオフライン再生成し、各14ファイルがバイト単位で一致。新形式の全参照で、SHA-256、UTF-8バイト数、文字数が一致。全候補をMarkdownの分割列からも照合した。
- 情報源168件（自動159・手動9）。旧区分の登録数は `motorsport` 33、`pc_ai` 46、`games_handhelds` 45、`audio` 44。設定・カタログの差分はゼロ。新形式の `coverage.json` は同じ168件と従来の取得記録を保持し、PC・AI・モバイルの境界をまたぐ補完用に関連情報源を共用する。

### 小カテゴリー別（固定データ）

旧形式の対象日・日時不明枠は以下のとおり。モータースポーツは新形式の表と同じ。

| 旧担当 | 小カテゴリーと件数 |
|---|---|
| pc_ai | pc 202、ai 265、smartphones 35 |
| games_handhelds | racing_games 51、emulators 1、handhelds 15、azur_lane 0、peripherals 0 |
| audio | wired 45、portable_dac 10、bluetooth_dac 0、tws 42 |

| 新担当 | 小カテゴリー | 候補 | 回収 |
|---|---|---:|---:|
| motorsport | F1 | 145 | 97 |
|  | WRC | 28 | 69 |
|  | WEC | 9 | 0 |
|  | Super GT | 0 | 3 |
|  | Super Formula | 1 | 1 |
|  | IndyCar | 17 | 11 |
|  | NASCAR | 15 | 17 |
|  | Dakar | 1 | 1 |
|  | other_motorsport | 11 | 52 |
| pc_hardware | processors | 20 | 19 |
|  | memory_storage | 8 | 3 |
|  | semiconductors | 2 | 1 |
|  | ai_hardware | 15 | 1 |
|  | windows | 2 | 6 |
|  | displays | 3 | 3 |
|  | pc_peripherals | 1 | 0 |
|  | pc_technology | 148 | 210 |
| ai | services | 193 | 126 |
|  | models | 22 | 9 |
|  | local_ai | 0 | 0 |
|  | agents | 20 | 0 |
|  | image_video | 2 | 0 |
|  | plans_limits | 24 | 0 |
| games_mobile_audio | racing_games | 51 | 202 |
|  | emulators | 2 | 0 |
|  | handhelds | 13 | 66 |
|  | smartphones | 45 | 11 |
|  | azur_lane | 0 | 2 |
|  | game_peripherals | 3 | 6 |
|  | wired | 45 | 75 |
|  | portable_dac | 10 | 20 |
|  | bluetooth_dac | 0 | 1 |
|  | tws | 37 | 79 |

### 出力サイズとテスト

全ファイルの文字数はUTF-8デコード後、容量はバイト単位。Markdownの完全版と分割版が併存する場合は両方を集計した。

| 内容 | 固定ファイル | 固定文字数 | 固定バイト | 最新ファイル | 最新文字数 | 最新バイト |
|---|---:|---:|---:|---:|---:|---:|
| 旧 Work v0.4一式 | 14 | 916,475 | 954,111 | 14 | 1,318,850 | 1,377,814 |
| 旧 `data/latest` 全体（旧Work・回収・coverage等を含む） | 59 | 4,453,622 | 4,585,848 | 67 | 5,898,813 | 6,105,367 |
| 新 Work一式（回収・coverage・元候補の詳細JSONを含む） | 22 | 3,444,830 | 3,590,377 | 30 | 4,574,035 | 4,814,784 |
| 新Workの通常取得 `current.parts` | 5 | 150,257 | 168,455 | 8 | 216,922 | 246,919 |
| 新Workの回収取得 `recovery.parts` | 5 | 150,586 | 186,672 | 6 | 169,436 | 211,114 |

新Workの日次容量には元候補の詳細JSONと回収枠が含まれる。Workは担当の分割Markdownから読み始め、詳細JSONは原典・調査束・auditの確認時に読む。分割ファイルは両データとも最大40,000文字以内。

Python 3.12.14と `requirements.txt` の依存関係で、改修前は57件、改修後は63件成功。改修後は分類境界、曖昧な候補の保持、回収日付、分割、ハッシュ、再実行、対象データの不一致、生成エラー時にも旧形式を公開する経路を確認。

オフラインで固定コミットの成果物を再生成する手順。カタログが固定コミットと同一であることは照合済み。元の出力を安全に確認できるよう、一時ディレクトリに展開する。

```bash
tmp=$(mktemp -d)
git archive ccd8c190f09a406c58d9bc2f09c0542a2f63c338 data/latest | tar -x -C "$tmp"
python work_four_domains.py \
  --report "$tmp/data/latest" --sources sources.json \
  --output "$tmp/data/archive/2026-12-02/work_four_domains" > "$tmp/entry.json"
```

固定出力のindex SHA-256は `9d546ae303e765bc35288ed93a7e6100059229a70f3b6251862dd4416b8b37c7`。

## Workでの取得手順（承認後）

以下はWorkの各担当が単独で使える手順。コードの本番反映後、最初の正常生成で新しいmanifest項目が現れる。

1. GitHubの `main` の最新コミットSHAを取得し、そのSHAに固定する。たとえば `gh api repos/NAKKENth/daily-news-collector/commits/main --jq .sha`。読み取りの起点は [公開manifest](https://raw.githubusercontent.com/NAKKENth/daily-news-collector/main/data/latest/manifest.json)。
2. 同じSHAで `https://raw.githubusercontent.com/NAKKENth/daily-news-collector/<SHA>/data/latest/manifest.json` を読み、`target_date_jst` が目的の日付（06:00 JSTの前日）、`work_four_domains.status` が `candidate_routing_only` であることを確認する。`work_four_domains.index.path` をリポジトリルートから同じSHAのURLに付けて取得し、`index.sha256` と照合する。indexの `format` が `work_four_domains`、`schema_version` が1、対象日と生成UTCがルートmanifestと一致していることを確認する。
3. indexと同じディレクトリを基準に、`groups.<担当>.current.parts[].path` を記載順に開く。担当名は `motorsport`、`pc_hardware`、`ai`、`games_mobile_audio` のいずれか。ファイルの `sha256` を同じ記載項目と照合する。`current.audit.path` の `candidate_id` で元候補・別出典・分類理由を確認できる。`priority`、`direct`、`discovery` を調査し、`audit` は明確な関連事実が疑われる候補の再確認に使う。
4. 同じ担当の `recovery.parts` と必要な `recovery.audit` で見逃しを確認する。元のJST日付と過去の配信を照合し、対象日の集計と混ぜない。過去の日付のスナップショットは指定SHAの `data/archive/YYYY-MM-DD/work_four_domains/index.json` から同様に読む。
5. indexの `coverage.path` を取得し、`source_ids_by_group.<担当>` を起点に、`source_health`、`coverage.sources`、`monitor_health` を照合する。未取得・部分取得・上限到達・手動・監視失敗の情報源と、手薄な小カテゴリーを通常検索で補う。manifest欠落・日付違い・生成失敗・ハッシュ不一致の場合も通常検索へ切り替え、欠落をニュース0件と扱わない。原典の発表日・独立した新事実を確認し、S/A/Bと採否を決める。

## 06:00 JSTと切り戻し

- 現行設定は `03:17 / 09:17 / 15:17 / 21:17` のcore、`05:27` のall、`06:18` のcore＋再取得（JST）。11月26日〜12月3日の全8回の朝all出力は06:00より後に公開された（06:13〜07:19 JST）。12月3日は05:16のcore分が06:00時点で利用可能、allは07:19、後続coreは08:02。最新の実行成功と取得の完全性は別で、最新manifestは `partial` 41、`deferred` 8、`skipped` 44、`manual` 9、`ok` 55、`empty` 11。料金ページのセレクタ失敗も記録され、公式ヘルプの代替監視は継続していた。 [Actions設定](https://github.com/NAKKENth/daily-news-collector/blob/1e7fdb88711aaf27658d87df227454bf2534fc83/.github/workflows/collect.yml) · [12月3日のcore](https://github.com/NAKKENth/daily-news-collector/actions/runs/46961296174) · [12月3日のall](https://github.com/NAKKENth/daily-news-collector/actions/runs/46983098833)
- 06:00までにallが必要な場合の変更案は、05:27のallを03:45 JST（UTC `45 18 * * *`）へ移し、スケジュールの分岐も同時に更新すること。直前03:17のcoreとの待ち時間を含め、承認後に実行・公開時刻を測る。GitHub Actionsの遅延に備え、06:00時点では前日分の最新成功スナップショットと不足ソースの通常検索を併用する。
- 正式移行後の切り戻しはWorkの参照先を旧 `work_preflight.groups` と `data/latest/work_v04/` に戻す。回収は `data/latest/{motorsport,pc_ai,games_handhelds,audio}_recovery.json`、取得状況は旧 `data/latest/coverage.json`。旧担当への戻し方は既存の [AUTOMATION_LINKS.md](AUTOMATION_LINKS.md) を参照。コードも戻す必要がある場合は別途承認を得て改修コミットをrevertし、通常の収集でmanifestを更新する。アーカイブを残す。
- 残存課題は、分類が取得済みの見出し・要旨に基づく暫定判断であること、旧段階で既に隔離されていた固定104件は従来の `triage_audit.json` とDBに保存され今回の893件比較には含まれないこと、監視の同じURLに対する差分の意味や原典の独立性は編集時に判断が必要なこと。実運用の新形式ActionsとWorkタスクからの取得・時刻は承認後の確認対象。既存の定期ニュースタスク、Secrets、スケジュール、本番ブランチへの変更は未適用。
