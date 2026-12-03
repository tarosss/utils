#!/bin/bash
set -euo pipefail

# 必要なツールをインストール
dnf install -y tar xz wget zip

# FFmpegの静的ビルド版を取得
wget -q https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz

# 解凍
tar -xf ffmpeg-release-amd64-static.tar.xz

# Lambda Layer用ディレクトリを作成
mkdir -p bin

# FFmpegとFFprobeを配置
cp ffmpeg-*-amd64-static/ffmpeg bin/
cp ffmpeg-*-amd64-static/ffprobe bin/

# 実行権限を付与
chmod +x bin/ffmpeg bin/ffprobe

# 既存のZIPがあれば削除して新規作成
rm -f ffmpeg-layer.zip
zip -r ffmpeg-layer.zip bin/

# 先に一時ファイルを削除してからZIPを作成
rm -rf ffmpeg-*
rm -f ffmpeg-layer.zip
zip -r ffmpeg-layer.zip bin/

# binフォルダを削除
rm -rf bin/

echo "Done: ffmpeg-layer.zip has been created."
