# Quri デスクトップアプリ（検証用）

講座と教材はクラウドの Quri から読み込み、AI への質問は受講生の ChatGPT のプランを使って PC の中で処理する
デスクトップアプリの試作です。製品のコードではありません。

## 構成

```
apps/desktop/
├── src/
│   ├── main/       # main プロセス。要求の振り分け、クラウドへのログイン、バックエンドの起動
│   ├── preload/    # 準備画面にだけ公開する操作
│   └── renderer/   # 準備画面（ログインと ChatGPT への接続）。学習の画面は learning-app を使う
└── backend/        # Python のバックエンド（uv のプロジェクト）
```

```
learning-app（app://quri/。ローカル demo-api モードでビルドし、learning-app のコードは変えない）
   │ app://quri/v1/*
   ▼
Electron の main（src/main/router.ts）
   ├─ /v1/chat・/v1/threads・/v1/messages・/v1/artifacts
   │                                      → バックエンド（標準入出力でつなぎ、ポートを開かない）
   └─ そのほかの /v1/*                    → クラウドの Quri。main が WorkOS のトークンを付ける
```

バックエンドは、`packages/chat-core` と `apps/demo-api` のチャット・スレッドの部品を、Pydantic AI の
`openai-chatgpt` provider（Sign in with ChatGPT）で動かします。講座・講義の名前は、main にクラウドへの取得を頼みます。

クラウドの Quri のトークンは main だけが持ち、OS の暗号化（`safeStorage`）で保存します。ChatGPT の資格情報は
バックエンドだけが持ちます。learning-app の画面には、どちらも渡しません。ログインとサインインは OS のブラウザで行います。

メインプロセスは、どの枠でもページのスクリプトより先に WebRTC（`RTCPeerConnection`）を消します（`src/preload/no-webrtc.ts`）。HTML の教材の枠の CSP では止まらず、STUN / TURN の宛先や名前に入力を載せて外へ送れるためです。

## 学習メモリの初回生成

デスクトップ版の保存済み会話から、短い`memory.md`とタスクグループ別の`details/*.md`を生成します。
ChatGPTへのサインイン後、リポジトリのルートから実行します。

```bash
uv run --package quri-desktop-backend quri-desktop-backend generate-memory
# 取得済みの1ユーザーの会話で、別の新規保存先を使う場合
uv run --package quri-desktop-backend quri-desktop-backend generate-memory \
  --from-export /path/to/conversations.json --output /path/to/new-memory
```

既定の保存先は`~/.quri/`です。既存ディレクトリは上書きしません。バックグラウンド更新と回答時の参照は未接続です。
`--from-export`と`--output`には、ホームディレクトリ配下のパスだけを指定できます（シンボリックリンクは解決後の場所で判定）。exportは`.json`のみ読み込みます。
ローカルDBは読み取り専用で、現在表示中の分岐だけを取得します。
exportは`external_id`（UUID）、`title`、`messages`を持つ会話の配列です。
各messageには`role`（user/assistant）、`content`、`sent_at`（タイムゾーン付き日時）が必要です。
`user_sample`または`user_id`が付く場合、全行で同じ所有者であることを検査します。

各記述に元スレッドIDを残し、全会話の根拠が詳細に含まれることを検査してから保存します。
`/chat/<UUID>`へのリンクは、対象スレッドがそのQuriに存在する場合に開けます。
BQから取得した会話は、このコマンドではローカルDBへ取り込みません。

入力・生成物の容量上限を超えた場合や生成に失敗した場合は、切り捨てず失敗とします。
ファイル群を一時ディレクトリに書き終えてから、保存先へまとめて反映します。

## 学習メモリの増分更新（試験実装）

初回生成済みのメモリに、指定したスレッドの未処理分を取り込みます。
全ユーザー履歴を自動取得する更新は行いません。

```bash
uv run --package quri-desktop-backend quri-desktop-backend update-memory \
  --thread-id 00000000-0000-0000-0000-000000000001
# 合成会話など、明示した対象だけを処理する場合
uv run --package quri-desktop-backend quri-desktop-backend update-memory \
  --from-export /path/to/changed-threads.json --output /path/to/existing-memory
```

`--thread-id`は複数指定できます。JSONも対象スレッドの現在の表示経路を渡します。
処理済みメッセージのハッシュと比較し、追加・編集された部分と直前の1往復だけをモデルへ送ります。
アプリ側では対象スレッドの表示経路を読み込んで比較しますが、他のスレッドの本文は取得しません。
更新対象に含めなかったスレッドを削除とは扱いません。

モデルへ最初に渡す既存メモリは`memory.md`だけです。Agentが`read_detail`で関連する詳細を選んで取得し、
保存不要か、概要・詳細の変更かを返します。概要だけの更新も受け付け、その場合の`details`は空辞書です。未読の既存詳細は上書きできません。
無関係な詳細は保持し、新しいグループには索引更新を必須にします。通常取込ではグループの削除・改名は行いません。

保存先の`.processing.json`に、スレッドID・タイトルとメッセージのハッシュを記録します。会話本文や独自の会話日時は保存しません。
メモリと処理状態は同じディレクトリで反映し、保存成功後だけ処理済みにします。
保存不要の判断も処理済みにし、Markdownが変わらなければinode・更新時刻を維持します。
初回生成からの一括移行は未実装です。処理状態のないスレッドは、明示的に処理対象となった最初の1回に表示経路全体を取り込みます。

### 保護と未実装の範囲

ファイルロックで同時書き込みを拒否し、プロセス終了時にはOSがロックを解放します。手動編集を検知した場合は反映しません。
管理対象外のファイルやシンボリックリンク、根拠・索引・容量が不整合な生成物は拒否します。
反映時の例外では元のディレクトリへ戻し、復元自体に失敗した場合も退避先の原本を残します。
ディレクトリ切替中の強制終了・OS障害時は、退避先からの手動復旧が必要になる場合があります。

既存メモリの一括移行、削除・権限変更後の根拠の除去、定期整理、自動実行、回答時の参照は未実装です。
処理対象は明示したスレッドだけです。入力・取得量・出力の上限超過は切り捨てず失敗として扱います。

## 用語

画面の言葉と、コード・API の名前の対応です。

| 画面 | コード・API | 例 |
|---|---|---|
| 教材（種類によらない） | artifact | `/v1/artifacts`、`ArtifactReader`（読む）・`ArtifactRepository`（1 つの種類を読み書きする）、保存先の `artifacts/<artifact_id>/` |
| スライド（1 つの教材） | slide artifact（教材の種類 `slides`） | `write_slide_artifact`、`SlideArtifactPanel` |
| HTML教材 | html artifact（教材の種類 `html`） | `write_html_artifact`、`HtmlArtifactPanel` |
| テキスト教材 | markdown artifact（教材の種類 `markdown`） | `write_markdown_artifact`、`MarkdownArtifactPanel` |
| スライドの 1 枚 | slide | `insert_slides`・`delete_slides`、結果の `slide_count`（枚数） |
| 原稿 | source（スライドは Marp の Markdown） | 保存する側の `source`。API の応答では種類ごとに `markdown`（スライド・テキスト教材）か `html`（HTML教材） |

## 起動

uv と Node.js 24、pnpm が要ります。リポジトリのルートで `pnpm install` を済ませてから、次を実行します。

```bash
cd apps/desktop/backend && uv sync
cd ..
pnpm build:web   # learning-app のデスクトップ版（--mode desktop）を web-dist/ にビルドする
pnpm start       # TypeScript をビルドして起動する（初回は Electron 本体を取得する）
pnpm typecheck   # 型検査だけ
```

接続先は環境変数で渡します。足りないか正しくないと、起動時に知らせて終了します。

| 環境変数 | 内容 |
| --- | --- |
| `QURI_CLOUD_API_URL` | クラウドの Quri の API の URL |
| `QURI_CLOUD_MATERIALS_ORIGIN` | 教材ファイルの配信元のオリジン |
| `QURI_CLOUD_AUTHKIT_DOMAIN` | WorkOS AuthKit のドメイン（ホスト名だけ） |
| `QURI_CLOUD_AUTHKIT_CLIENT_ID` | AuthKit の Connect の OAuth アプリ（public client）の client_id。API がトークンの aud として受け付けるもの |
| `QURI_DESKTOP_MODEL` | 回答するモデル（任意。既定 `gpt-6.1-sol`。ChatGPT のプラン経由では `gpt-5.4` は使えない） |

準備画面で次の 2 つを済ませると、「Quri を開く」で learning-app が開きます。

1. **Quri にログイン**: OS のブラウザで WorkOS AuthKit が開きます。表示されたコードを確かめて承認してください
   （アクセストークンの期限が切れたら、更新用トークンで取り直します。取り直せないときだけログインし直します）
2. **ChatGPT に接続**: **個人の Plus / Pro** のアカウントで「Quri Desktop (dev)」にプランの利用を許可してください。
   組織のワークスペース（Business・Enterprise・Edu）は `3p_delegated_access_policy_denied` で断られることがあります

資格情報は OS のアプリのデータの場所に保存します（mac では `~/Library/Application Support/` の下）。

## テスト

メインプロセスと preload の守りは、Chromium と Electron の挙動そのものに依るので、実物の Electron で確かめます。
ビルドした本体を起動し、画面の親のページとバックエンドだけを差し替える結合テストです。

```bash
pnpm test:integration   # ビルドしてから、実物の Electron で守りを確かめる（初回は Electron 本体を取得する）
```

テストは実装の隣ではなく `integration/` に置きます。

```
integration/
  guards.test.ts   … テスト（describe と it）
  helpers/         … テストから import する TypeScript（本体の起動、手元の受け口、枠の中で動かす攻め手と結果の集め方）
  pages/           … テストが読み込ませる・起動する置き物（親のページ、file: の枠、バックエンドの代わり）
```

テストは、ビルドした本体（`out/`）をそのまま起動します。本体の設定を写した別のメインプロセスは持たないので、
`main.ts` や preload から守りを外すとテストが落ちます。変えるのは本体の外側だけです。learning-app のビルドの代わりに
枠からの知らせを並べるだけのページを `app://quri` で配り、Python のバックエンドの代わりに何もしないプログラムを動かします。
本体が捕まえなかった例外と受け手のない reject は、ウィンドウが開かないまま止まる代わりにすぐ終わらせます（`pages/exit-on-uncaught.cjs`）。

本体の配置（`out/` の隣の `web-dist` と `backend`）は、一時のフォルダに写します（`helpers/staged-app.ts`）。
本体の配置を変えると起動や画面の移動が失敗するので、失敗には写したときの前提を添えます。

HTML の教材の枠は、learning-app が描くときと同じ関数（`buildFrameDocument`）で組み立て、その中から外へ出ようとします
（WebRTC、枠の移動、子の枠、準備画面の操作）。確かめるのは、手元に立てた UDP と TCP の受け口に何も届かないことと、
枠の中から見えたもの・メインプロセスが止めたことです。

検査用のウィンドウ（AI が書いた教材を、保存する前に動かして確かめるウィンドウ）は、バックエンドが検査を頼んだときに開きます。
テストでは、バックエンドの代わりのプログラムに検査を頼む 1 行を送らせ、開いたウィンドウの中で同じ攻め手を動かします。

ウィンドウを開くので、画面のない Linux では `xvfb-run --auto-servernum pnpm test:integration` のように仮の画面の中で動かします（CI も同じ）。

## 配布用のアプリを作る（mac・Apple Silicon）

```bash
pnpm dist:mac            # release/Quri Desktop-<版>-arm64.dmg を作る（証明書があれば署名する）
pnpm dist:mac:unsigned   # 証明書があっても署名しない（手元で確かめるだけのとき）
```

TypeScript、learning-app、Python（`scripts/build-backend.sh`）の順にビルドし、electron-builder で dmg にします。
アプリには次のものを同梱し、受講生の PC に Python や Node.js がなくても動きます。

- `Contents/Resources/python`: 単体で動く Python（python-build-standalone）に、バックエンドのロックファイルどおりの依存と
  バックエンドを入れたもの
- `Contents/Resources/demo-api`: バックエンドが使う demo-api の部品
- `Contents/Resources/web-dist`: learning-app のビルド
- `Contents/Resources/config.json`（任意）: 接続先の設定。キーは環境変数と同じ。リポジトリには置かず、ビルドする側が
  `build/config.json` を用意する（Finder から起動したアプリには環境変数が渡らないため）

electron-builder は依存を調べるために `pnpm` コマンドを呼ぶので、`pnpm` を PATH に通しておきます
（`corepack enable` など）。

手元で確かめるだけなら、Apple Developer Program の証明書は要りません。証明書がなければ署名せずに作り、
作った Mac ではそのまま起動できます。ほかの Mac で開くには、署名と公証が要ります（ないと Gatekeeper に止められます）。

- 署名: キーチェーンに Developer ID Application の証明書があれば、アプリ（同梱した Python を含む）と dmg に
  hardened runtime で署名します。権限は `resources/entitlements.mac.plist`（V8 の JIT だけ）です。署名のときに
  キーチェーンの確認が出たら「常に許可」を選びます（ファイルごとに聞かれるため）
- 公証: 環境変数 `APPLE_KEYCHAIN_PROFILE` に、`xcrun notarytool store-credentials` で登録した資格情報の名前を渡すと、
  electron-builder がアプリを公証します。dmg の公証と staple は、ビルドする側で行います

## 試作での回避（製品では直すもの）

- **教材検索なし**: クラウドに、AI が教材を検索するための API がまだないため、回答は講座名・講義名を踏まえた一般知識
- **教材ファイルの CORS**: 教材の配信元がアプリのオリジンを許可していないため、main が応答に app://quri を許可する
  ヘッダーを足している（製品では配信元の CORS にアプリのオリジンを足すか、main 経由で取得する）
- **PDF の表示部品**: material-viewer が `//unpkg.com/...` から読むため、main が app://unpkg.com を https に回している
  （製品では部品を同梱する）
- **demo-api の利用（暫定）**: チャット・スレッド・フィードバックの API と会話の保存（SQLite）に、learning-app の
  動作確認用の demo-api の部品を流用している。demo-api はパッケージとしてインストールできないため、バックエンドが
  パスを通して読み込み、配布用のアプリにはその部品を同梱している（製品では、この部分を demo-api から独立した
  パッケージに切り出し、demo-api とデスクトップアプリの両方から使う）
