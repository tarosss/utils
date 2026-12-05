from datetime import datetime, timezone
import json
import os
import subprocess
import urllib.parse
import boto3

s3 = boto3.client("s3")

BUCKET_NAME = os.environ["BUCKET_NAME"]
FFMPEG_PATH = "/opt/bin/ffmpeg"


def lambda_handler(event, context):
    if "object_key" not in event:
        raise ValueError("テストJSONに 'object_key' が指定されていません。")

    object_key = urllib.parse.unquote_plus(event["object_key"])
    filename = os.path.basename(object_key)

    if object_key.startswith("clean/"):
        print(f"Skip already sanitized file: {object_key}")
        return {
            "statusCode": 200,
            "body": json.dumps({"message": "Skipped already sanitized file"}),
        }

    # サフィックス "_c" を付与（例: sample.mp4 -> sample_c.mp4）
    stem, _ = os.path.splitext(filename)
    output_filename = f"{stem}_c.mp4"

    if object_key.startswith("raw/"):
        dir_prefix = os.path.dirname(object_key).replace("raw", "clean", 1)
        dest_key = f"{dir_prefix}/{output_filename}"
    else:
        dest_key = f"clean/{output_filename}"

    input_path = f"/tmp/input_{filename}"
    output_path = f"/tmp/{output_filename}"
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    try:
        # 1. バケットから元動画をダウンロード
        print(f"Downloading: s3://{BUCKET_NAME}/{object_key}")
        s3.download_file(BUCKET_NAME, object_key, input_path)

        # 2. FFmpegで無害化＋ローカルPCで確認できるコメントメタデータを付与
        command = [
            FFMPEG_PATH,
            "-y",
            "-i",
            input_path,
            # 映像・音声のみを出力
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            # 元のメタデータとチャプターを全消去
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            # ローカルPCの「プロパティ＞詳細」で確認できる無害化済みの印
            "-metadata",
            f"comment=sanitized ({today_str})",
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

        # 3. S3へアップロード（S3側にも判別用メタデータを付与）
        print(f"Uploading sanitized file to: s3://{BUCKET_NAME}/{dest_key}")
        s3.upload_file(
            output_path,
            BUCKET_NAME,
            dest_key,
            ExtraArgs={
                "ContentType": "video/mp4",
                "Metadata": {
                    "sanitized": "true",
                    "sanitized-date": today_str,
                },
            },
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
