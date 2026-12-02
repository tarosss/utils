#!/usr/bin/env bash
set -euo pipefail

# AWS Lambda Layer (Python 3.12) 用の yt-dlp-layer.zip を Docker で作成するスクリプト
rm -rf layer yt-dlp-layer.zip
mkdir -p layer/python

docker run --rm --entrypoint "" \
  -v "$(pwd)/layer:/var/task/layer" \
  public.ecr.aws/lambda/python:3.12 \
  pip install --no-cache-dir yt-dlp -t /var/task/layer/python

(cd layer && zip -r9 ../yt-dlp-layer.zip python)
rm -rf layer

echo "完了: yt-dlp-layer.zip を作成しました。AWS Lambda の「レイヤー」にアップロードしてください。"
