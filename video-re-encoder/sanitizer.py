from datetime import datetime, timezone
import os
import subprocess
import sys
import urllib.parse
import boto3

s3 = boto3.client("s3")

BUCKET_NAME = os.environ["BUCKET_NAME"]
OBJECT_KEY = os.environ["OBJECT_KEY"]
FFMPEG_PATH = os.environ.get("FFMPEG_PATH", "ffmpeg")


def main():
    object_key = urllib.parse.unquote_plus(OBJECT_KEY)
    filename = os.path.basename(object_key)

    if object_key.startswith("clean/"):
        print(f"Skip already sanitized file: {object_key}")
        return

    stem, _ = os.path.splitext(filename)
    output_filename = f"{stem}_c.mp4"

    if object_key.startswith("raw/"):
        dir_prefix = os.path.dirname(object_key).replace("raw", "clean", 1)
        dest_key = f"{dir_prefix}/{output_filename}"
    else:
        dest_key = f"clean/{output_filename}"

    # Fargateのローカルストレージ(/tmp)を使用
    input_path = f"/tmp/input_{filename}"
    output_path = f"/tmp/{output_filename}"
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    try:
        print(f"[1/3] Downloading: s3://{BUCKET_NAME}/{object_key}")
        s3.download_file(BUCKET_NAME, object_key, input_path)

        print(f"[2/3] Running FFmpeg sanitization on {filename}...")
        command = [
            FFMPEG_PATH,
            "-y",
            "-i",
            input_path,
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-metadata",
            f"comment=sanitized ({today_str})",
            "-c:v",
            "libx264",
            "-crf",
            "23",
            "-preset",
            "veryfast",
            "-threads",
            "0",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            output_path,
        ]

        # Fargateでは標準エラー出力をリアルタイムでCloudWatch Logsへ流す
        subprocess.run(command, check=True)

        print(f"[3/3] Uploading to: s3://{BUCKET_NAME}/{dest_key}")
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
        print("Sanitization completed successfully.")

    except subprocess.CalledProcessError as e:
        print(f"FFmpeg Error (exit code {e.returncode})", file=sys.stderr)
        sys.exit(1)

    finally:
        for path in [input_path, output_path]:
            if os.path.exists(path):
                os.remove(path)


if __name__ == "__main__":
    main()
