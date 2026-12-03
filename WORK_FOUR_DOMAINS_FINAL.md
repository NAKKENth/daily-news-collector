# Work 4分野の追加検証

## 結果とマージ可否

分類修正後も、固定コミット `ccd8c190f09a406c58d9bc2f09c0542a2f63c338` の対象日・日時不明候補893件と回収1,091件は、旧形式と1行ずつ全フィールドが一致した。欠落・追加重複・対象日枠と回収枠のID重複は各0件。元の回収日付も保持した。旧Work出力14ファイルの再生成はバイト一致。テストは63件成功した。

追加修正を含むドラフトPR #2は、**新旧並行生成のコードとして承認後にマージ可能**。06:00からの4分野運用の正式移行は、朝の実行時刻とWork内での手動取得を確認してから判断する。Actions、稼働データ、定期ニュースタスクの更新は今回のPRに含まれない。 [ドラフトPR #2](https://github.com/NAKKENth/daily-news-collector/pull/2)

| 分野 | 固定データの候補 | 固定データの回収 | 実収集の候補 | 実収集の回収 |
|---|---:|---:|---:|---:|
| `motorsport` | 227 | 251 | 347 | 290 |
| `pc_hardware` | 199 | 240 | 351 | 293 |
| `ai` | 261 | 135 | 300 | 164 |
| `games_mobile_audio` | 206 | 465 | 430 | 525 |
| **合計** | **893** | **1,091** | **1,428** | **1,272** |

## 分類の再確認

暫定版の担当変更18件と、新規audit 35件の全見出しを、取得元と取得済み要旨を含めて確認した。見出しだけでは利用条件や製品種別が判別できない場合は公開原典を確認した。18件の主担当は妥当だった。iOS 27.3の見出しはOSベータが主題で、Siri固有の新事実はWorkが原典を照合して判断する。Microsoft LearnのPowerPoint候補はiPad上の操作に関する見出しまで確認できたため、モバイルの通常レーンに残した。

新規audit 35件のうち、**ChatGPTの紹介施策2件を `ai/plans_limits` の通常レーンに戻した**。Desktop紹介の原典はクレジット、上限リセット、一時的な追加利用を含む。Free紹介の原典は一時的な利用上限の引き上げを含む。残る33件に対象分野の独立した新事実は確認できなかった。固定候補の最終auditはモータースポーツの従来19件を含めて52件。関連性が曖昧な場合は通常レーンに残す方針を維持し、紹介施策や、見出しで判別できないAI機能が要旨に含まれるケースを回帰テストに加えた。 [Desktop紹介条件](https://help.openai.com/en/articles/20001271-chatgpt-desktop-referral-promotions) · [Free紹介条件](https://help.openai.com/en/articles/20001479-chatgpt-free-referral-campaign)

回収1,091件も同じ手順で照合した。暫定の主担当変更10件のうち7件を維持した。SteamのGeForce記念デモとGPU組み立てゲームは、販売ページをゲーム側の通常レーンに戻した。記念デモの描画技術を取り上げる独立した記事はPC側でも調査できる。iLoudは画面ではなくスタジオスピーカーなのでゲーム・モバイル・オーディオ側のaudit、Samsungの単品モニター値引きはPC側のauditとした。モータースポーツの従来規則による回収auditは70件。最終回収auditは計72件。 [Steamの記念デモ](https://store.steampowered.com/app/4910040/) · [NVIDIAの描画技術解説](https://www.nvidia.com/en-gb/geforce/news/8800-gtx-gpu-20-year-celebration-dlss-4-5-path-tracing-steam-demo/) · [GPU組み立てゲーム](https://store.steampowered.com/app/5196330/) · [iLoudのメーカー発表](https://ikmultimedia.com/blogs/news/announcing-iloud-micro-monitor-2)

### 担当変更18件の確認票

「旧相当」は暫定参考値の4分野に換算した担当。「最終担当」は新形式の主担当。

| 候補ID先頭8桁・見出し | 旧相当 → 最終担当 | 判断根拠 |
|---|---|---|
| `253a093c` Amazon、1.1TのDeepSWE全米最強オープンウェイト「Ergo」無償公開 | `pc_hardware` → `ai` | Ergoのモデル重み公開とサービス提供。 |
| `c6ee789a` PCで動くAIにスマホから話しかけて指示、「OpenCode Mobile」登場 | `games_mobile_audio` → `ai` | 端末は操作手段。独立した新事実はコーディングエージェントの遠隔操作。 |
| `62dff982` 画像を編集可能なSVGへ変換。Baidu、AI「Unlimited-SVG」公開 | `pc_hardware` → `ai` | 編集可能なSVGを生成するモデル公開。 |
| `89dbde4a` コンテキストが伸びても速いまま、NVIDIAの「Nemotron 4 Super」 | `pc_hardware` → `ai` | 新モデルの推論性能・コンテキスト特性。 |
| `8bbf524a` iPadOS 27.3, watchOS 27.3, and more available in public beta 3 | `ai` → `games_mobile_audio` | iPadOSなどモバイル機器向けOSベータの配信。 |
| `f3e90ddb` Apple releases iOS 27.3 public beta 3, here’s what’s new | `ai` → `games_mobile_audio` | iPhone向けOS更新。Siri変更は原典で別事実として確認できる。 |
| `efd26d47` iOS 27.3: Three new changes just arrived in beta 3 | `ai` → `games_mobile_audio` | iOSベータに含まれる端末側の変更。 |
| `1cb4ec30` CORSAIRの軽量ゲーミングマウス「SABRE v2 PRO ULTRALIGHT」に新色、ピンクとライラックの2カラー | `pc_hardware` → `games_mobile_audio` | ゲーム用マウス。既存品の追加カラーで、採否はWorkが判断。 |
| `67142ab6` New Android drop makes it easier to multitask, share photos, and keep up with email | `ai` → `games_mobile_audio` | Androidのマルチタスク、写真共有などのOS更新。 |
| `cb5dbfa3` Presenter Mode on PP for iPad - Microsoft Learn | `pc_hardware` → `games_mobile_audio` | iPadでのPowerPoint操作。独立した更新の有無は未確認のため通常レーン。 |
| `4e88dc85` 【本日みつけたお買い得品】12GBメモリ/スナドラ搭載の高性能Androidタブレットが約2万9千円引き | `pc_hardware` → `games_mobile_audio` | Androidタブレット本体記事。記載されたメモリとSoCは仕様。値引き記事なのでaudit。 |
| `18961b47` Gift Razer's Wolverine V3 Pro wireless controller for less than half price | `pc_hardware` → `games_mobile_audio` | ゲーム専用コントローラー。記事の主題は既存品の値引きなのでaudit。 |
| `6af195fe` (PR) Hator Launches the Phoenix 3 Wireless and Hypergang 3 EVO Wireless Gaming Headsets | `pc_hardware` → `games_mobile_audio` | ゲーム用ヘッドセットの出荷と製品機能。 |
| `41b60265` Meta’s Muse Charm is officially on sale | `ai` → `pc_hardware` | 専用AI端末Muse Charm本体の販売開始。 |
| `30b87e07` Muse Charm launches this week, and it’s going on sale today | `ai` → `pc_hardware` | 専用AI端末Muse Charmの発売と本体価格。 |
| `37158624` OpenAI eyes SB Energy data center for 'Jalapeno' AI chips, The Information reports - Reuters | `ai` → `pc_hardware` | AIチップJalapenoの導入・供給先の報道。 |
| `d4c3dc14` Selling AI chips did not constrain Google in AI race, infrastructure chief says - Reuters | `ai` → `pc_hardware` | GoogleのAIチップ販売と供給上の影響。 |
| `7e3fe544` Kamrui H2 Review: Shiny CPU Power | `games_mobile_audio` → `pc_hardware` | ハンドヘルド向け記事ではなくミニPCのCPU性能レビュー。 |

### 初回の新規audit 35件の確認票

| 候補ID先頭8桁・見出し | 最終判断 | 根拠 |
|---|---|---|
| `e9510e13` ChatGPT Desktop Referral Promotions - OpenAI Help Center | `priority` | クレジット・上限リセット・追加利用条件を公式が説明。通常レーンに復帰。 |
| `0c6f871d` Prada and Versace owner refashions itself as 1913 Group - Reuters | `audit` | ファッション持株会社の再編。 |
| `3c1a6144` Strong demand keeps US manufacturing PMI near four-year high in November - Reuters | `audit` | 国全体の製造業PMI。半導体固有の供給・価格が主題ではない。 |
| `465ebcc8` Apple TV just added lots of free classic movies, here’s everything new | `audit` | Apple TVの配信映画追加。 |
| `0d3e3795` German company sets its sights on super heavy rocket after historic launch | `audit` | 大型ロケットの開発計画。対象競技やPC・AIの新事実なし。 |
| `1742f0a5` Best Buy confirms Blu-ray discs are returning to most of its stores | `audit` | 映画ディスクの店頭販売再開。 |
| `c7a7dcde` Behold, the trailer for Amazon MGM's live-action Voltron | `audit` | 映画の予告編公開。 |
| `016ee00f` RFK Jr. announces MAHA mom will take over at FDA as acting commissioner | `audit` | 米FDAの人事。 |
| `779f9952` Disney+ and Hulu officially merge into one streaming app | `audit` | Disney+とHuluの映像アプリ統合。 |
| `76d92b38` Best Buy is selling physical movies in stores again | `audit` | 映画ディスクの店頭販売再開。 |
| `c073c1c5` On the eve of a lockout, MLB is running influencer-driven pro-salary cap ads | `audit` | 野球の労使交渉と広告。 |
| `1f592a6b` ChatGPT Free referral campaign - OpenAI Help Center | `priority` | 条件を満たした無料利用者への一時的な利用枠拡大。通常レーンに復帰。 |
| `39dc4b7d` Central banks concerned about global payments systems attacks, study shows - Reuters | `audit` | 中央銀行の決済障害リスク調査。AIは背景の引用。 |
| `01e2bdf1` UN chief calls for drastic change of course on climate change - Reuters | `audit` | 国連事務総長の気候政策発言。 |
| `5d2a07f5` Tesla registrations rise across Europe in November, Norway bucks trend - Reuters | `audit` | Teslaの欧州車両登録数。 |
| `e0e1a023` Tesla's November China-made EV sales fall 1.1% year on year - Reuters | `audit` | Teslaの中国製EV販売台数。 |
| `f70e972e` Hulu + Live TV and premium add-ons are coming to Disney+ | `audit` | 映像配信サービスのチャンネル・契約統合。 |
| `4e88dc85` 【本日みつけたお買い得品】12GBメモリ/スナドラ搭載の高性能Androidタブレットが約2万9千円引き | `audit` | 既存タブレットの小売値引き。搭載部品は既存仕様。 |
| `18961b47` Gift Razer's Wolverine V3 Pro wireless controller for less than half price | `audit` | 既存コントローラーの小売値引き。 |
| `2cbe5c3a` Google Pixel 11 news and reviews, page 2 of 12 - Android Authority | `audit` | Pixel 11の記事一覧2ページ目。 |
| `04ae7c41` Samsung Galaxy Z Flip 7 news and reviews, page 2 of 15 - Android Authority | `audit` | Galaxy Z Flip 7の記事一覧2ページ目。 |
| `390fb27a` Outlook - Microsoft - Microsoft | `audit` | Outlookのナビゲーション。 |
| `63edffaa` LOGIN to Viking Portal - My Apps - Microsoft - Microsoft | `audit` | My Appsのログイン案内。 |
| `c6964aa4` TSMC Online - TSMC | `audit` | TSMCの顧客向けポータル。 |
| `9be8cd9f` My Intel Dashboard - Intel | `audit` | Intelのダッシュボード入口。 |
| `81a2c2d9` Outlook Error - Microsoft Learn | `audit` | Microsoft LearnのOutlookエラー相談。 |
| `d91f12f2` Outlook login problem - Microsoft Learn | `audit` | Microsoft LearnのOutlookログイン相談。 |
| `46a1f19a` Lost licence key - Microsoft Learn | `audit` | 紛失したライセンスキーの個別相談。 |
| `a6cefe06` unable to start power point presentation - Microsoft Learn | `audit` | PowerPoint起動の個別相談。 |
| `c9a47b61` Not receiving emails at my Hotmail address - Microsoft Learn | `audit` | Hotmail受信の個別相談。 |
| `75beb02c` I cannot access my email. - Microsoft Learn | `audit` | メールにアクセスできない個別相談。 |
| `de916d34` Can't login to my device - Microsoft Learn | `audit` | 端末にログインできない個別相談。 |
| `0548e780` I need my MFA reset. - Microsoft Learn | `audit` | MFAリセットの個別依頼。 |
| `6206f9e4` 【本日みつけたお買い得品】約6万8千円オフ！32GBメモリ/1TB SSDのCore Ultraノートがお買い得 | `audit` | 既存ノートPCの小売値引き。 |
| `380f5abf` 【本日みつけたお買い得品】32GBメモリのRyzen搭載ミニPCが約4万7千円オフで8万6,449円に！ | `audit` | 既存ミニPCの小売値引き。 |

一般ニュースの境界事例は、見出しの単語だけでなく記事の主題を確認した。米製造業PMIは全産業の景況、決済システム調査は金融安定性が新事実。 [製造業PMI](https://www.reuters.com/business/strong-demand-keeps-us-manufacturing-pmi-near-four-year-high-november-2026-12-01/) · [決済システム調査](https://www.reuters.com/business/central-banks-concerned-about-global-payments-systems-attacks-study-shows-2026-12-01/)

## 実収集とWork手動検証

PR初版のコードと当時の本番SQLiteの**コピー**を隔離し、`python collector.py --scope all --search-budget 48` を実行した。外部取得を含む実行は3分42秒で正常終了。168情報源のうち全159自動情報源を対象とし、新規の保存候補は対象期間全体で544件。検索は48件、予算による延期23件、Google Newsの待機指定なし。83成功、21空、38部分取得、17延期、9手動。監視8件中1件は失敗。収集状態は `partial` で、取得できなかった情報は検索で補完する。既に取得・保存した同じデータから分類修正後の新形式を再生成した。

実収集の新旧1,428候補・回収1,272件を全フィールド照合し、欠落・重複追加0件。旧Work 14ファイルは再生成とバイト一致。公開raw URLから新形式の32ファイル、5,064,150バイトを取得し、分割行・文字数・容量・SHA-256と収集世代を照合した。検証用ブランチへ公開したのは生成した配信用ファイルで、隔離環境で更新したSQLiteはローカルで保管した。

- 共通コミットは `2fb26a7cdc2b849ace08edf4732e92d58747fc3a`。対象日は **2026-12-02 JST**。収集世代は **2026-12-03 19:46:27 JST**（`2026-12-03T10:46:27+00:00`）。 [検証用固定コミット](https://github.com/NAKKENth/daily-news-collector/commit/2fb26a7cdc2b849ace08edf4732e92d58747fc3a)
- 4担当とも、このSHAのmanifestを取得し、`work_four_domains.index.path` から同じSHAのindexを読む。新形式は `candidate_routing_only`。indexのSHA-256は `e40890f605cb6e4c40ab216eb71fe0cbb02fbd1ca3c80ad3f1d207006aa94c8f`。 [manifest](https://raw.githubusercontent.com/NAKKENth/daily-news-collector/2fb26a7cdc2b849ace08edf4732e92d58747fc3a/data/latest/manifest.json) · [index](https://raw.githubusercontent.com/NAKKENth/daily-news-collector/2fb26a7cdc2b849ace08edf4732e92d58747fc3a/data/archive/2026-12-02/work_four_domains/index.json)
- 下表の `groups.<担当>` 配下で、`current.parts`、`recovery.parts` の `path` を掲載順に開き、各SHA-256を照合。indexと同じディレクトリを基準にする。表示行のIDから `current.audit` や `recovery.audit` の元記事・分類理由へ移動できる。 `coverage.source_ids_by_group` で担当の取得状態、上限到達、監視、検索繰越を調べる。raw URLで取得できない場合はGitHubコネクタで同じSHA・パスのファイルを取得する。 [coverage](https://raw.githubusercontent.com/NAKKENth/daily-news-collector/2fb26a7cdc2b849ace08edf4732e92d58747fc3a/data/archive/2026-12-02/work_four_domains/coverage.json)

| Work開始 JST | index上の担当 | 対象日ファイル | 回収ファイル |
|---|---|---|---|
| 06:00 | `groups.motorsport` | `motorsport_part1.md`、`motorsport_part2.md` | `motorsport_recovery_part1.md`、`motorsport_recovery_part2.md` |
| 06:30 | `groups.pc_hardware` | `pc_hardware_part1.md`、`pc_hardware_part2.md` | `pc_hardware_recovery_part1.md`、`pc_hardware_recovery_part2.md` |
| 07:00 | `groups.ai` | `ai_part1.md`、`ai_part2.md` | `ai_recovery.md` |
| 07:30 | `groups.games_mobile_audio` | `games_mobile_audio_part1.md`、`games_mobile_audio_part2.md` | `games_mobile_audio_recovery_part1.md`、`games_mobile_audio_recovery_part2.md` |

補完の起点は、モータースポーツでは各シリーズ公式・不足した地域媒体、PCではベンダー発表・製造供給統計・OSのリリースノート、AIではモデル公開元・公式ヘルプの機能／料金／上限、ゲーム・モバイル・オーディオでは更新履歴・端末メーカー・製品原典。回収記事の元日付と過去の配信を照合し、S/A/Bと採否はWork側で判断する。

## 推奨スケジュールと05:45の見込み

2026-11-26〜12-03 JSTの朝 `all` 8回について、収集コミットの親SHAとActions履歴を照合した。

| JST実行日 | 05:27枠の開始 | 収集コミット時刻 | 開始からコミット |
|---|---:|---:|---:|
| 11/26 | 06:21:03 | 06:23:49 | 2分46秒 |
| 11/27 | 06:16:54 | 06:21:44 | 4分50秒 |
| 11/28 | 06:19:11 | 06:22:17 | 3分06秒 |
| 11/29 | 06:10:03 | 06:13:30 | 3分27秒 |
| 11/30 | 06:12:25 | 06:15:33 | 3分08秒 |
| 12/01 | 06:12:20 | 06:15:53 | 3分33秒 |
| 12/02 | 07:10:55 | 07:14:28 | 3分33秒 |
| 12/03 | 07:15:34 | 07:19:10 | 3分36秒 |

開始の遅れは43分03秒〜1時間48分34秒。03:45へ移し、観測した開始遅延と実行時間がそのまま再現すると、最も遅いコミットは05:37:10、締切まで約8分。ただし03:17のcoreと28分しか離れず、ジョブ上限35分を下回る。両枠は `news-collector-main` で同時実行を抑制している。実行中のジョブ中断を無効にしていても、既定では新しい待機ジョブが既存の待機ジョブを置き換え得る。GitHub側の開始遅延・混雑時の省略もある。03:45案の試算には、coreとの追加の待ち時間や新形式の本番書き込み時間を含めていない。 [Actions履歴](https://github.com/NAKKENth/daily-news-collector/actions/workflows/collect.yml) · [scheduleの仕様](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) · [concurrencyの仕様](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)

**承認後の推奨は03:17 JSTを `all`、05:27 JSTを `core` に入れ替える案。** 06:18のcore＋再取得、09:17・15:17・21:17のcoreは既存どおり。UTCでは `17 18 * * *` を `all`、`27 20 * * *` を従来の早朝coreと同じ `--enrich-limit 40` の経路にする。03:17枠の実績8回の開始は04:11:47〜05:21:36。観測上最も遅い開始に、朝allの最長実績4分50秒を足した参考値は05:26:26で、05:45まで約19分の余裕。35分上限まで走った場合や待機の長期化では間に合わないため、公開時刻と取得状態の実測が必要。

| 確認点 | 評価と扱い |
|---|---|
| 対象日 | 03:17、03:45、05:27のいずれも、同じJST日中に開始すれば現行の `JSTの前日`。実開始が日付をまたぐ異常遅延や手動再試行は、必要に応じ `--date YYYY-MM-DD` で対象日を固定し、Work側でmanifestの対象日を必ず照合する。 |
| Google News | 既存の48件／回、2秒以上の要求間隔、429時の `Retry-After`（最低30分）、保留のDB保存を維持する。03:45だと直前coreの429待機を引き継ぎやすい。12月3日の先行coreは検索6件で待機となり、05:46:34 JSTまで。仮にその直後にallが開始していれば待機中の検索は延期された。03:17をallにすれば直前の定期coreは前夜21:17で、通常の間隔は6時間。長い `Retry-After` は後続coreも尊重する。 |
| 回収 | 日付アーカイブの対象日＋5日前、回収台帳の過去7日、元の日付と検出日を維持する。早い固定世代の後に同じ対象日へ追加される候補には別の差分確認が必要。同日中にアーカイブに記録されると、翌日の回収台帳で新規扱いにならない場合がある。12月1日分では翌朝05:25のcoreより07:14のallに増えた386 URLのうち、12月3日05:16の回収枠に入ったものは0件だった。 [早朝core](https://github.com/NAKKENth/daily-news-collector/commit/55faa5ad) · [後続all](https://github.com/NAKKENth/daily-news-collector/commit/84f07e37) · [翌日の回収](https://github.com/NAKKENth/daily-news-collector/commit/ccd8c190) |
| 実行競合 | 同じ収集DBへ書く定期・手動実行は直列で扱う。03:17と05:27の間隔は130分。待機が重なる場合は実行を並列化せず、承認後に待機順・置換を確認し、必要ならGitHub Actionsの `queue: max` を別途試験する。 |

### 同一世代の確定と遅延時の手順

1. **05:45 JSTに一度だけ確定**する。前日分の対象日、公開済みコミットSHA、生成UTC、収集scope、Work indexのSHA-256を一つの共有レコードに保存し、4担当が共通で読む。承認後の運用では日付付き参照を一度だけ作る方式が使える。たとえばGitの `work-pickup/YYYY-MM-DD` を選定SHAで作成し、上書きしない。手動検証では上記の固定SHAが共有レコードに相当する。
2. 4担当のindexと必要なファイルが揃った同日 `all` を優先する。間に合わなければ同日の最新の検証済み `core` を4担当で共有し、収集不足を通常検索で補う。どちらも利用できない場合は共有レコードに「通常検索」と記録し、全担当が前日の対象範囲を原典検索する。収集できないことをニュース0件と解釈しない。
3. 06:00、06:30、07:00、07:30の各担当は個別に `main` の最新版を選ばず、共有SHAを使用する。後続実行の成功で基準を差し替えると、担当によって候補や監視結果が変わる。補完検索で見つけた記事は共通SHAの候補と照合して重複を避ける。
4. 固定後に同日世代が公開された場合は、固定SHAと後続SHAの同対象日候補をID・原典URLで比較し、新規分と日時訂正・URL統合を見分ける。朝配信に間に合わなかった重要な新事実を次回の補足へ引き渡す。この差分は既存の見逃し回収と併用する。共有レコードの定時作成と、この差分引き継ぎの担当・方法は本番切替時に決める。07:30開始から08:00までのWorkの調査・配信所要時間も、手動試験で計測する。

## 切り戻し

Workの参照先を現行の `work_preflight` と `data/latest/work_v04/` に戻し、見逃し回収は `data/latest/<旧担当>_recovery.json`、取得状況は `data/latest/coverage.json` を使う。スケジュールを別途変更した場合は承認済みの変更コミットだけを戻す。コード自体の切り戻しは新形式の改修コミットをrevertし、次の正常収集でmanifestを更新する。保存済みアーカイブと回収台帳を保持する。 [旧タスクの参照先](AUTOMATION_LINKS.md)
