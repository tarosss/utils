import os
import subprocess
import tempfile
import logging
from urllib.parse import unquote_plus

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3 = boto3.client("s3")

FFMPEG_PATH = "/opt/bin/ffmpeg"
OUTPUT_BUCKET = os.environ["OUTPUT_BUCKET"]

# 許可する解像度（短辺px: 長辺px）のマッピング
RESOLUTION_MAP = {
    720: (1280, 720),
    480: (854, 480),
    360: (640, 360),
    240: (426, 240),
}


def lambda_handler(event, context):
    input_bucket = event["bucket"]
    input_key = unquote_plus(event["object"])

    # 解像度パラメータの取得（未指定時のデフォルトは 480）
    resolution = int(event.get("resolution", 480))
    if resolution not in RESOLUTION_MAP:
        raise ValueError(
            f"Unsupported resolution: {resolution}. Allowed values: {list(RESOLUTION_MAP.keys())}"
        )

    long_side, short_side = RESOLUTION_MAP[resolution]

    # 無限ループ防止
    if input_key.startswith("converted/"):
        logger.info("Skipping already converted file: %s", input_key)
        return {"statusCode": 200, "body": "Skipped"}

    filename = os.path.basename(input_key)
    name, ext = os.path.splitext(filename)
    output_key = f"converted/{name}_{resolution}p.mp4"

    with tempfile.TemporaryDirectory(dir="/tmp") as tmp_dir:
        input_path = os.path.join(tmp_dir, f"input{ext or '.mp4'}")
        output_path = os.path.join(tmp_dir, "output.mp4")

        # 1. S3から動画をダウンロード
        logger.info("Downloading: s3://%s/%s", input_bucket, input_key)
        s3.download_file(input_bucket, input_key, input_path)

        # 2. FFmpegで指定解像度に変換（横長・縦長自動対応）
        scale_filter = (
            f"scale='if(gte(iw,ih),{long_side},{short_side})':'if(gte(iw,ih),{short_side},{long_side})'"
            ":force_original_aspect_ratio=decrease:force_divisible_by=2"
        )

        command = [
            FFMPEG_PATH,
            "-y",
            "-i", input_path,
            "-vf", scale_filter,
            "-c:v", "libx264",
            "-crf", "23",
            "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            output_path
        ]

        logger.info("Starting FFmpeg conversion to %sp", resolution)
        timeout = max(1, context.get_remaining_time_in_millis() / 1000 - 30)

        try:
            subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=timeout
            )
        except subprocess.CalledProcessError as e:
            logger.error("FFmpeg failed (code=%s): %s", e.returncode, e.stderr)
            raise

        # 3. 変換後の動画をS3にアップロード
        logger.info("Uploading: s3://%s/%s", OUTPUT_BUCKET, output_key)
        s3.upload_file(
            output_path,
            OUTPUT_BUCKET,
            output_key,
            ExtraArgs={"ContentType": "video/mp4"}
        )

    return {
        "statusCode": 200,
        "body": {
            "message": "Video conversion completed",
            "resolution": f"{resolution}p",
            "input": f"s3://{input_bucket}/{input_key}",
            "output": f"s3://{OUTPUT_BUCKET}/{output_key}"
        }
    }
