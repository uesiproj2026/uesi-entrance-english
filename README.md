# UESI 入試英語解析システム

高校・大学入試の英文を解析し、統一JSONで蓄積するローカルアプリです。英文・和訳・段落構造・構文・語彙を検索し、蓄積した解析データからオリジナル教材の作成依頼を組み立てられます。

統一JSON変換AI v0.7.3+bundle.20261207 の解析手順と、入試予想問題生成GPT v0.4.0 の出題設計・採点規格を取り込んでいます。アプリからCodex CLIを起動して解析・作問できます。依頼ZIPによる手動連携も利用できます。

## 独立した公開版・統一英文JSON解析スキル

[統一英文JSON解析スキル（公開版 v1.0）](skills/unified-english-json-analysis/SKILL.md) は、AIエージェントで単独利用できるスキルです。フォルダー `skills/unified-english-json-analysis/` を参照し、`SKILL.md` と同梱の参照ファイルを一緒に利用してください。

- [公開版JSON Schema](skills/unified-english-json-analysis/references/schema.json)
- [構文解説要領](skills/unified-english-json-analysis/references/syntax-analysis.md)
- [オリジナル英文の解析サンプル](skills/unified-english-json-analysis/references/sample.json)

公開版では独自文法タグを廃止し、文法分析を自然言語で記述します。難度タグは維持します。既存アプリのデータ仕様とは異なる独立形式のため、変換せずに既存DBへ登録することは想定していません。既存アプリの解析・作問仕様は変更していません。

## Codex CLIで解析・作問する

[Codex CLI](https://developers.openai.com/codex/cli/) を導入し、アプリを起動する端末で `codex login` と `codex login status` を実行します。CLIには `--ephemeral` と `--ignore-user-config` を使える版が必要です。

- 「AI連携 → 英文解析」の「過去問の画像」にPNG・JPEG・WebPを添付すると、Codexに自動送信して大問ごとに英文・和訳・解析JSONを表示します。続きのページは読む順にまとめて選択します（8枚、計30 MB、各2500万画素まで）。画像と照合後にJSONを修正・保存し、必要な大問だけDBに登録できます。
- 「AI連携 → 英文解析」で出典・年度・レベル・英文を入力し、「Codexで英文を解析」を押します。返答は入力欄に入り、原文との照合後に内容を確認して登録できます。
- 「予想問題作成」で出典・対象名と条件を選び、「Codexで作問」を押します。選択資料と内部指示を一時フォルダーに展開し、読み取り専用の `codex exec` を起動します。入力英文や参照資料はCodexに送信されます。実行上限は1回20分です。
- 「原稿編集・PDF出力」で、問題・解答用紙・解答解説をそれぞれ編集し、Markdownを保存するか「PDFを作成」からA4版を保存します。自由原稿には手元のMarkdownを貼り付けられます。見出し・表・リスト・太字を使用できます。HTMLと画像の埋め込みは対象外です。
- 生成結果はセッション内に保持します。再作問や再接続の前に必要なファイルを保存してください。採点JSONの機械検証後も原稿の修正は手動で採点データに反映してください。

## 起動

Python 3.14 を使用します。

**macOS / Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-tested.txt
python -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

**Windows PowerShell**

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-tested.txt
.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

表示されたURLを開きます。初回は空のSQLiteから始まります。サンプルとして、オリジナル英文の [解析JSON](tests/fixtures/analysis.json) を「新規解析(JSON)」から登録できます。

## 検索結果から作問する

「AI連携 → 予想問題作成」でDBまたは解析JSONLを選びます。「AND検索」に `立命館大学 2025 RGL3-4` のように入力すると、同じ本文の出典・年度・テーマ・英文・和訳・文法・語彙などに全語が含まれる資料が残ります。半角・全角スペースと区切り語 `AND` を使えます。英字の大文字・小文字は区別しません。

「作問用レベルタグ」は複数選択でき、選んだタグのいずれかに一致する資料を検索結果から抽出します。タグ単独でも検索できます。既定では全ヒットを採用し、必要なら「検索結果から個別に選択」で番号を指定します。対象名の候補と採用件数を確認して「Codexで作問」を押します。検索条件が空のときは出典を直接選べます。

画像解析・英文解析・作問の実行中は、Codex CLIの接続、コマンド実行状況、利用者向けの進捗通知、経過秒数を表示します。進捗通知の頻度はCLIの出力によります。

## 英文解析から教材作成まで

1. **AI連携 → 英文解析**
   年度・大問・レベルと、原文照合済みの英文を指定します。過去問PDFを使う場合は、本文の範囲と空所の補完を公式資料で確認してから入力します。「解析依頼ZIP」を展開し、[解析指示](analysis/analysis_prompt_ex.md)、`analysis_request.json`、同梱のスキーマとタグ体系を利用するAIに渡します。返却されたJSONまたは単独のJSONコードブロックを貼り付けます。アプリが原文、語数、段落参照、タグ、出典・年度・レベルを確認します。利用者が内容と保存先を確認すると、選択中のDBに「未監査」として追加します。
2. **AI連携 → 予想問題作成**
   選択中のDB、または複数の解析JSONL（合計10 MBまで）から出典・大問を選び、正式な対象名を割り当てます。同じ対象の出典には同じ名前を指定します。単独型・大学群融合型・大学間ハイブリッド型から選択し、必要に応じて重みや次元別参照先、設問の条件を入力します。ZIPには [生成指示](analysis/generate_prompt_ex.md)、採用行のJSONL、対象別の実測語数・段落数・文法タグ等の集計、採点スキーマが入ります。生成AIに渡す過去問資料・JSONLは、利用先で使用できるものを選んでください。
3. **AI連携 → 採点データ検証**
   教材の `grading.json` を貼り付けます。任意で `source_profile.json` と `metadata.json` を添えると、教材IDと対象設定を照合します。採点JSONは v1.1.0 と旧 v1.0.0 に対応します。標準の納品は採点JSON、出題プロファイル、メタデータ、問題PDF、解答用紙PDF、解説PDFの6点です。出力したPDFと採点データの照合、訳・正答・採点基準の確認は講師が行います。

## 画像の設問と解法

「閲覧」で本文IDを選び、「設問・解法」で小問を切り替えます。「解答・解説を表示」をオフにすると設問と選択肢だけで演習できます。根拠の引用から「段落全体を読む」を開くと前後の文脈を確認できます。

小問ごとに番号・掲載ページ・形式・指示文・条件・選択肢を記録します。解答の区分は `official`（添付された公式解答と照合）、`proposed`（AI解答例）、`unresolved`（未確定）です。`evidence` は段落番号と引用、`solution_steps` は学習者向けの解法、`choice_explanations` は選択肢別の解説です。引用と段落の一致や記号の存在を検証します。公式解答の出典と解法の正確さは登録前に画像と照合してください。

## データ仕様と既存DB

- [本文解析スキーマ](schema/schema.json) は `meta`、`text`、`structure`、`grammar_analysis`、`vocab_analysis`、`exam_intent` の6キーに、画像から採録した設問配列 `questions` が加わります。英文のみの場合は空配列です。旧6キーのJSONも読み込めます。新規解析の `tag_ver2` と作問時の `skills.rg_tags` は [RGL](schema/tag_system.txt) を使います。JSONL出力と作問資料にはタグ表にあるコードだけを含めます。
- 「新規解析(JSON)」では従来どおり単一JSONを直接追加・更新できます。「閲覧」「DB編集」「文法抜粋」「語彙一覧」「JSONL書き出し」も利用できます。同じ出典・年度・テーマ・文章タイプの再登録は、上書きを指定した場合に更新します。
- 既定DBは `app.py` と同じ場所の `english_kb.sqlite` です。既存ファイルを `user_dbs/` に置くと、サイドバーで選べます。別の場所を使用する場合は、起動前に環境変数 `UESI_DB_PATH` と `UESI_DB_DIR` を設定できます。
- SQLiteのバックアップと復元はアプリの停止中に行います。JSONLは本文解析の交換形式です。ローカルの本文ID、確認状態、再利用メモの完全なバックアップにはSQLiteを使用してください。

## コマンドラインで検証

```sh
python validation.py analysis.json --source passage.txt
python validate_grading.py grading.json --source-profile source_profile.json --metadata metadata.json
python -m unittest discover -s tests -v
```

`--source`、`--source-profile`、`--metadata` は任意です。テストは一時DBを使います。macOSで動作を確認し、GitHub ActionsにはmacOS・Linux・Windowsのテストを設定しています。[GitHub ActionsのPythonテスト手順](https://docs.github.com/en/actions/tutorials/build-and-test-code/python)

## 公開範囲

公開するのはアプリ、公開用に整理した指示書とデータ仕様、オリジナルのサンプルです。公開用ソースにSQLite、入試過去問、作業中の教材、元のプラグイン配布アーカイブは含みません。既存の非公開作業履歴は公開用リポジトリへ移さず、公開用ソースの初回コミットから始めます。

アプリの実行はローカルのループバック接続を前提とします。GitHubでソースを公開した後も、利用者は手元のPCでアプリを起動します。

## ライセンス

本リポジトリのアプリ、検証ツール、公開用の解析・生成指示書（`analysis/`）、データ仕様・タグ体系（`schema/`）、公開版スキル（`skills/`）、テスト、同梱の自作サンプルは [MIT License](LICENSE) で提供します。

利用者が取り込む入試過去問、第三者の文章・資料、既存のSQLiteや解析JSONなどに、このライセンスによる利用許諾は及びません。取り込んだ素材を出力に含める場合も、元の素材に適用される条件に従ってください。
