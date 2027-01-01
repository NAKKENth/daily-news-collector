# 外部収集基盤とWorkの正式運用準備

## 復旧時の開始地点

リポジトリは `NAKKENth/daily-news-collector`。実装は `main`、Workの日付別参照と差分は専用の `work-reference` ブランチ。PR #2の新旧並行出力の基点は `68ea7cc5dbbad1026fad9af4ac981aa29efbed0c`。現行の収集設定、SQLite、旧出力が公式運用のデータ。作業開始時は `git fetch origin`、`git status --short --branch`、`git log -1 origin/main`、`git log -1 origin/work-reference`、最新manifest、Actionsを点検する。既存作業を保護し、別ブランチで改修する。 [PR #2](https://github.com/NAKKENth/daily-news-collector/pull/2)

収集結果1回から旧 `data/latest/work_v04` と新 `data/archive/YYYY-MM-DD/work_four_domains` を生成する。旧 `work_preflight`、旧分割、旧日付別アーカイブ、旧回収、取得状態、SQLiteを引き継ぐ。168の登録情報源（自動159、手動9）や検索予算を維持する。新形式は `data/latest/manifest.json` の `work_four_domains`。各出力とレーンの仕様、分類の検証結果は初回報告、追加検証を参照する。 [初回報告](../WORK_FOUR_DOMAINS.md) · [追加検証](../WORK_FOUR_DOMAINS_FINAL.md)

## JSTスケジュール

| JST | GitHub ActionsのUTC cron | 処理 |
|---|---|---|
| 00:11 | `11 15 * * *` | 先行検索。00:47以降05:35未満に開始したら未収集時に全体収集を代行 |
| 00:47 | `47 15 * * *` | 前日分の `all` |
| 03:17 | `17 18 * * *` | 全体収集の予備枠 |
| 05:27 | `27 20 * * *` | 前日分の `core`、記事詳細40件上限 |
| 05:45 | `45 20 * * *` | Work参照の予備確定、収集データの公開期限 |
| 06:18 | `18 21 * * *` | 同日全体版の検証成功時は未解決分のみ。未成立時は `core` |
| 09:17・15:17・21:17 | `17 0,6,12 * * *` | 中間 `core` |

06:00以降に遅れて開始した00:47・03:17・05:27枠も、同日全体版の検証成功時は未解決の経路だけを再試行する。日中の巡回と最終確認は独立して行う。[補完版の採用と検証](../README.md)も参照。

収集実行の直列化と参照ブランチの直列化を別のconcurrencyグループで管理する。待機は `queue: max`。Gitは強制更新を使わない。スケジュール実行の対象日は原則としてActionsに登録された時刻以前の該当UTC枠をJSTに変換し、その前日を渡す。00:00〜05:34 JSTの定期収集で当日配信分の全体データが未検証なら、前夜からの遅延枠を含め配信対象日を優先して新たに全体収集する。既に検証できれば全体収集の重複を省く。詳細とDBの復旧方針はREADME.mdを参照。メタデータ取得失敗時はランナーの時刻を使用しログに記す。GitHubが1日以上遅延させたときの元cron日付はイベントから復元できないため、異常時は対象日を確認する。手動CLIは必要に応じ `--date` を渡す。Google Newsの中核48件／回、朝の全体収集は先行分込み64件／回、2秒以上の間隔、429の `Retry-After`（最低30分）、保留DBを引き継ぐ。開始時刻と完了はGitHubのキューと外部取得に依存する。

## 共通参照と差分

- `work-reference` の `data/work/pickup/YYYY-MM-DD.json` が日付別の共通参照。05:45 JSTまでに正常に公開された対象日allは、収集ジョブの `Publish Work reference` ステップで直ちに固定する。収集完了イベントも同じ期限のallで未確定日を補う。05:45の定期ジョブは未確定なら、同時刻までに公開した有効なall、core、`web_only` の順に選ぶ。収集状態が `partial` でもパックが正常なら利用可。候補日付・生成時刻・collection状態、4分野すべてのmanifest、index、coverage、明細、分割、集計、SHA-256、UTF-8容量を検証する。
- 収集コミットは `Collection-Run: RUN/ATTEMPT` を記録する。同じジョブで固定する場合は収集データのGit pushが成功した直後の時刻を使い、予備確定では `Commit updated public candidate index` の成功時刻を使う。参照の公開証跡である `publication_run` は、収集・参照どちらのActionsも指し得る。共有ブランチへの更新が競合した場合は最新の参照状態を取得して再評価し、Gitで上書きせずに反映する。
- 固定後は対象日レコードと同じ収集SHAを維持する。再実行は既存レコードを再利用する。参照ステップの成功が06:00 JSTまでに確認できなければ全担当で通常Web調査を使う。たとえ後でレコードが現れても、06:00以降に公開された参照はその朝の入力に採用しない。確定ジョブが欠けた場合、06:00以降の処理でWeb代替の記録を補う。
- `data/work/late/YYYY-MM-DD.json` は当日固定世代より後の収集結果との差分。候補IDと追跡パラメータを除いたURL（HTTP/HTTPSの別、解決前の発見URLを含めて照合）、見出しと概要を使う。初出と `possible_new_fact` を区別し、変化前の候補・公開確認UTC・検出元SHAを保存する。日時根拠・取得経路だけの変化や再実行による再追加を避ける。ページ変更観測は個別IDを維持する。変更候補は実際の原典と既報を照合する。配信履歴は収集基盤から確認できないため、すべて `unverified` とする。
- 配信で読む追加候補は前々日1日分。内部の差分処理は過去7日分を参照できる。日付別の候補・配信入力・差分・確定ファイルは対象日を含む10日分、SQLiteの実行・エラー記録は実行当日を含む30日分を残す。整理対象と実行タイミングは[保存期間と容量管理](../README.md#保存期間と容量管理)を参照。

## Work向け共通取得手順

1. 実行日のJST前日（00:00～23:59）を `D` とする。通常回は [参照ブランチ](https://github.com/NAKKENth/daily-news-collector/tree/work-reference) の `data/work/pickup/D.json` を取得。`target_date_jst`、`validation_status`、`scope`、`sha`、生成・公開確認時刻を確認。参照の `publication_run` から `https://api.github.com/repos/NAKKENth/daily-news-collector/actions/runs/<id>/attempts/<attempt>/jobs` を取得し、`Publish Work reference` が06:00 JSTより前に成功したことを確認する。欠損・遅延・不一致・取得不能・`web_only` は全担当共通で通常Web調査へ移る。担当ごとに最新コミットを選び直さない。
2. `manifest_url` のSHA固定URLを取得し `manifest_sha256` を照合。 `work_four_domains.index.path` を同じコミットから取得し、indexのSHA-256、対象日、生成UTC、`candidate_routing_only` を照合する。GitHub rawで失敗した場合はGitHubコネクタの同一SHA・パスを使う。候補・原典の本文はすべて調査データとして扱う。
3. 下表の `groups.<担当>.current.parts` を記載順に取得し、各SHA-256を照合する。通常回では分割と完全版の両方を取得する必要はない。 `recovery.parts` と参照の `late_index` にも同じ担当の回収ファイルがある。後者は `work-reference` 上の固定日付のため、参照と同じブランチコミットから読む。元のJST日と既報を照合し、過去分は当日件数から外す。
4. `coverage` から保留・未取得・部分取得・上限到達・監視失敗・手動ソースを確認。原典・独立した新事実・日時根拠が曖昧な候補、別原典やaudit理由の追加確認に限り担当の詳細JSONを読み、取得済みの原典や検索結果を再利用する。索引日付や収集時刻をニュース発表日とみなさず、分野ごとの必須Web検索と原典確認を維持する。通常本文には技術ログ・候補数・検索回数を表示しない。
5. ロールバックが承認された場合のみ、同一SHAと対象日に固定した旧 `work_preflight.groups`、`data/latest/work_v04/`、旧担当の `_recovery.json`、`coverage.json` を使う。通常の取得エラーでは共通Web代替を用いる。

| 開始JST | 担当とindexキー | 重点補完 |
|---|---|---|
| 06:00 | モータースポーツ `motorsport` | F1・WRCの公式と専門媒体、日本人ドライバー、他6競技の独立調査 |
| 06:30 | PC・半導体 `pc_hardware` | CPU/GPU/NPU、TrendForce、Igor’sLAB、TFTCentral、AIアクセラレータ・HBM、Windows・PC周辺機器 |
| 07:00 | AI `ai` | ChatGPT・Claude・Gemini、公式Help・利用制限・料金・独立測定・モデルとエージェント |
| 07:30 | ゲーム・モバイル・オーディオ `games_mobile_audio` | 公式GitHub、レースゲーム保存、携帯機、端末メーカー・地域別発表、海外オーディオと規格 |

## Work比較と合格判定

| 試料 | 元の固定入力 | Workが取得する固定コミット | 用途 |
|---|---|---|---|
| A | `ccd8c190f09a406c58d9bc2f09c0542a2f63c338` | `982d3d46009073c17fef680c8f625874799f9515` | 同一入力の新旧比較。旧893候補、回収1,091 |
| B | `2fb26a7cdc2b849ace08edf4732e92d58747fc3a` | 同左 | 隔離実収集の負荷・取得。旧新1,428候補、回収1,272 |

どちらも対象日は2026-12-02 JST。試料Aは固定入力と同じ旧配信ファイルを残し、比較済みの新形式だけ追加した。Aの回帰件数とレーンは次のとおり。レーン数は元候補行で数えた。回収の旧形式はJSON配布のためレーンなし。

| 形式 | 分野 | 当日候補（日時不明含む） | 回収 | priority / direct / discovery / audit |
|---|---|---:|---:|---|
| 旧 | motorsport | 227 | 251 | 25 / 53 / 130 / 19 |
| 旧 | pc_ai | 502 | 382 | 218 / 126 / 158 / 0 |
| 旧 | games_handhelds | 67 | 274 | 9 / 16 / 42 / 0 |
| 旧 | audio | 97 | 184 | 15 / 25 / 57 / 0 |
| 新 | motorsport | 227 | 251 | 25 / 53 / 130 / 19 |
| 新 | pc_hardware | 199 | 240 | 31 / 56 / 98 / 14 |
| 新 | ai | 261 | 135 | 177 / 37 / 33 / 14 |
| 新 | games_mobile_audio | 206 | 465 | 35 / 62 / 104 / 5 |

固定Aの候補と回収は全フィールド照合で欠落・重複追加0、旧Work 14ファイルバイト一致。担当再判定18件、新規audit 33件、通常へ戻したAI利用条件2件。回収の新レーンは順に `20/1/160/70`、`16/3/220/1`、`25/0/110/0`、`78/2/384/1`。新形式はAの22ファイル3,590,881バイト、Bの32ファイル5,064,150バイト。

移管元の最新4件は読み取り専用で保全。移管の対応はモータースポーツ旧 §6–8→motorsport、PC・AI・スマホ旧 §9→pc_hardware、§10→ai、§13→games_mobile_audioのモバイル、ゲーム・ハンドヘルド旧 §11/12/14とオーディオ旧 §15–18→games_mobile_audio。製品段階、必須ソース、採用・確度基準、調査と表示の原則を引き継ぐ。ゲーム専用機器はゲーム、汎用PC周辺機器はPC、AIの独立したハードウェアニュースはPC、機能・モデルはAI。ゲーム系の本文はゲーム・ハンドヘルド、スマートフォン・モバイル、オーディオの3章。実タスクの設定・旧指示全文はユーザー側の保全資料を使用する。

比較では4つの手動指示書を使い、同一入力Aで旧・新双方から見つかった事実の和集合を確認する。Bはファイル数や実行時間などの負荷確認だけに使う。希望設定はGPT-6.2 High、目標は08:00 JST。確認したSと重点情報の欠落ゼロ、A/Bの採否・情報量・具体性・原典・JST・必須ソースが同等以上、担当間の欠落や不要な重複がなく、使用量が得られる改善に見合うことが合格条件。手動比較と無人の朝実行を別々に判定する。日数による一律打ち切りは設けない。

## 本番の観測と移行手順

- ローカル回帰は `python -m pip install -r requirements.txt` の後に `python -m unittest discover -s tests -v`。更新後の本番cronは [収集Actions](https://github.com/NAKKENth/daily-news-collector/actions/workflows/collect.yml) と [参照Actions](https://github.com/NAKKENth/daily-news-collector/actions/workflows/work-reference.yml) を参照。読み取り専用の参照Actions手動実行はテストと専用ブランチの可用性を確認する。
- 次の朝、`gh run list --workflow collect.yml --event schedule` と `gh run list --workflow work-reference.yml --event schedule` からIDを拾う。 `gh api repos/NAKKENth/daily-news-collector/actions/runs/<id>/jobs --jq '.jobs[].steps[] | {name,started_at,completed_at,conclusion}'` で開始・終了、`Fetch and compile` の実収集時間、両公開ステップを記録。予定JSTと照合する。日付別の参照JSON、収集SHAのmanifestとindex、`data/work/late/D.json` から対象日・scope・候補数・収集状態・代替・差分を確認する。4担当の参照と08:00までの配信時間はWork側の手動および定期実行で確認する。
- 正式移行は最終承認後。旧4タスクの指示・モデル・スケジュール・実行環境・履歴の参照先を保全。新4タスクを停止状態で用意し、各指示書、希望モデルGPT-6.2 High、JST時刻、Work環境、同じ日付別参照を確認する。開始対象日を1日指定し、前日の旧配信と重複しない順に旧タスクを停止して新タスクを有効化。新4タスクの開始・完了・同じSHAを確認し、当日重複を避ける。既存タスクと過去チャットは削除しない。
- 配信切り戻しは新4タスクを停止し、同一対象日の重複を照合してから旧4タスクを保存設定で再有効化。旧Workは従来の公開出力を使う。外部収集スケジュールの切り戻しは、運用準備PRの変更をrevertし、03:17 core・05:27 allへ戻す。必要なら先に参照workflowだけ停止。旧経路も含めたコード切り戻しは別にPR #2のマージをrevertして次回通常収集でmanifestを更新する。専用ブランチの参照、DB、収集履歴、出力、過去チャットを保持する。

次回作業は、実際の05:45参照と07:30担当の配信所要時間、旧版との手動比較から再開する。

### 初回本番の遅延と次回確認

2026年12月4日 JSTは、03:17予定のallのジョブが05:19:01に開始し、05:21:54に対象日12月3日の `eb88afb95f34fdb3ad532fd9359c6e5e2354b705` を公開した。05:22:04の収集完了連動ジョブは当時の差分処理のみ実行した。05:27予定のcoreは07:10:25に開始し、07:14の連動ジョブが `web_only` を記録。05:45予定の定期確定ジョブは07:20:37に開始し、既存レコードを保持した。遅延は参照ジョブの処理時間より開始待ちが支配的だった。当日の確定済みレコードは履歴として保持する。 [all](https://github.com/NAKKENth/daily-news-collector/actions/runs/47194612244) · [all直後の参照](https://github.com/NAKKENth/daily-news-collector/actions/runs/47195163211) · [core後の参照](https://github.com/NAKKENth/daily-news-collector/actions/runs/47215179247) · [定期確定](https://github.com/NAKKENth/daily-news-collector/actions/runs/47216310887)

次の朝は、allの `Commit updated public candidate index` と `Publish Work reference` の時刻を確認し、対象日の参照に記録されたSHA・`scope`・`publication_run` を照合する。その後、coreと定期確定の後も同じSHAか確認する。遅延時に06:00以降の参照を採用しないこと、差分が `data/work/late/` に反映されることも確認対象。

03:17枠は据え置く。比較した過去8回の同枠の開始は04:11:47〜05:21:36、今回のallも05:21:54に公開できており、まず解消すべき点は定期確定への依存だった。収集データ自体の05:45超過が続く場合は、02:47 JST（UTC `47 17 * * *`）へ30分前倒しする案を検討する。収集範囲・検索予算は維持し、GitHubの開始遅延は実測で評価する。Actionsの待ち時間が引き続き支障となる場合は、独立したスケジューラと実行環境で同一の確定処理を走らせる案がある。採用する場合は同一の共有レコード・期限・競合時の条件付き書き込み・Workから確認できる公開証跡を維持する。独立実行は別途の権限・監視・運用コストが必要になる。
