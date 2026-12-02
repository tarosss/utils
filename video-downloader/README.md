# AWS Lambda Video Downloader（コンソールコピペ版）

ECR にコンテナを登録せず、AWS Lambda コンソールのエディタに **`lambda_function.py` をそのままコピペ**して動かす構成です。

## AWS Lambda への導入手順

### 1. `yt-dlp` の Lambda レイヤーを作成する（初回のみ）

Lambda の標準 Python 3.12 環境には `boto3` は入っていますが `yt-dlp` は入っていないため、レイヤーとして追加します。Docker で以下のスクリプトを実行すると `yt-dlp-layer.zip` が生成されます。

```bash
chmod +x build_layer.sh
./build_layer.sh
```

1. AWS コンソールで **Lambda → レイヤー → レイヤーの作成** を開く
2. `yt-dlp-layer.zip` をアップロード（互換ランタイム: **Python 3.12**）

> ※ 高画質動画（1080p 以上など映像と音声が分離している形式）の結合や MP3 変換を行いたい場合は、別途 `ffmpeg` の Lambda レイヤー（`/opt/bin/ffmpeg` に配置）を追加してください。`ffmpeg` が無い場合でも、単一 MP4 フォーマットへ自動でフォールバックして動作します。

### 2. コードをコピペする

1. Python 3.12 の Lambda 関数を作成（デフォルトのハンドラ `lambda_function.lambda_handler` のままでOK）
2. `lambda_function.py` の中身をそのままエディタに貼り付けて **Deploy**
3. 下部の「レイヤー」から手順 1 で作成した `yt-dlp` レイヤーを追加

### 3. 環境変数・権限の設定

- **環境変数**: `S3_BUCKET` に保存先バケット名を設定（`S3_PREFIX` は任意、デフォルト `videos`）
- **実行ロール**: `s3:PutObject` と `s3:GetObject`（署名付き URL 発行用）の権限を付与
- **タイムアウト / `/tmp`**: 動画サイズに応じてタイムアウト（例: 3〜5 分）やエフェメラルストレージを調整

## ローカルでの動作確認（Docker）

手元で動作を確認したい場合は `docker compose` でそのままテストできます（`S3_BUCKET` 未設定時は `./downloads` に保存されます）。

```bash
docker compose up --build
```

```bash
curl -XPOST "http://localhost:9000/2015-03-31/functions/function/invocations" \
  -d '{"url": "https://example.com/video"}'
```
