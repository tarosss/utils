import json
import os
import subprocess
import urllib.parse
import boto3

s3 = boto3.client("s3")

BUCKET_NAME = os.environ["BUCKET_NAME"]
FFMPEG_PATH = "/opt/bin/ffmpeg"


def lambda_handler(event, context):
    # テスト用JSONからオブジェクト名（キー）を取得
    # 例: {"object_key": "raw/sample.mp4"}
    if "object_key" not in event:
        raise ValueError("テストJSONに 'object_key' が指定されていません。")

    object_key = urllib.parse.unquote_plus(event["object_key"])
    filename = os.path.basename(object_key)

    # 【無限ループ防止】すでに無害化済みフォルダ(clean/)のファイルなら処理をスキップ
    if object_key.startswith("clean/"):
        print(f"Skip already sanitized file: {object_key}")
        return {
            "statusCode": 200,
            "body": json.dumps({"message": "Skipped already sanitized file"}),
        }

    # ファイル名と拡張子を分割してサフィックス "_c" を付与（例: sample.mp4 -> sample_c.mp4）
    stem, ext = os.path.splitext(filename)
    # 出力はMP4コンテナとして統一（元の拡張子が .mov などの場合も .mp4 にする）
    output_filename = f"{stem}_c.mp4"

    # 出力先のキーを決定（例: raw/sample.mp4 -> clean/sample_c.mp4）
    if object_key.startswith("raw/"):
        dir_prefix = os.path.dirname(object_key).replace("raw", "clean", 1)
        dest_key = f"{dir_prefix}/{output_filename}"
    else:
        dest_key = f"clean/{output_filename}"

    input_path = f"/tmp/input_{filename}"
    output_path = f"/tmp/{output_filename}"

    try:
        # 1. バケットから元動画をダウンロード
        print(f"Downloading: s3://{BUCKET_NAME}/{object_key}")
        s3.download_file(BUCKET_NAME, object_key, input_path)

        # 2. FFmpegで不要ストリーム・メタデータ・チャプターを削除し再エンコード
        command = [
            FFMPEG_PATH,
            "-y",
            "-i",
            input_path,
            # 映像・音声のみを出力（データストリームや添付ファイルを除外）
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            # メタデータとチャプターを完全に削除
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            # 再エンコード
            "-c:v",
            "libx264",
            "-crf",
            "23",
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            output_path,
        ]

        print("Running FFmpeg...")
        subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )

        # 3. 無害化済みファイル（_c付き）を clean/ フォルダへアップロード
        print(f"Uploading sanitized file to: s3://{BUCKET_NAME}/{dest_key}")
        s3.upload_file(
            output_path,
            BUCKET_NAME,
            dest_key,
            ExtraArgs={"ContentType": "video/mp4"},
        )

        return {
            "statusCode": 200,
            "body": json.dumps({
                "message": "Sanitization completed successfully",
                "output_location": f"s3://{BUCKET_NAME}/{dest_key}",
            }),
        }

    except subprocess.CalledProcessError as e:
        print(f"FFmpeg Error: {e.stderr}")
        raise RuntimeError(
            "動画の再エンコードに失敗しました。不正なファイルの可能性があります。"
        ) from e

    finally:
        for path in [input_path, output_path]:
            if os.path.exists(path):
                os.remove(path)
