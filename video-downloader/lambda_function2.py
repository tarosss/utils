import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

import boto3
import yt_dlp

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _find_ffmpeg() -> str | None:
    """PATH または Lambda Layer (/opt/bin) から ffmpeg を探す"""
    for candidate in (shutil.which("ffmpeg"), "/opt/bin/ffmpeg", "/opt/ffmpeg/ffmpeg"):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def download_video(
    url: str,
    output_dir: str,
    audio_only: bool = False,
    referer: str | None = None,
) -> Path:
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    ffmpeg_path = _find_ffmpeg()

    headers: dict[str, str] = {
        "User-Agent": DEFAULT_USER_AGENT,
    }
    if referer:
        headers["Referer"] = referer

    ydl_opts: dict[str, Any] = {
        "outtmpl": str(out_path / "%(title)s [%(id)s].%(ext)s"),
        "noplaylist": True,
        "cachedir": False,
        "quiet": False,
        "no_warnings": False,
        "http_headers": headers,
    }

    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)

    if audio_only:
        if ffmpeg_path:
            ydl_opts.update({
                "format": "bestaudio/best",
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }
                ],
            })
        else:
            ydl_opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
    else:
        if ffmpeg_path:
            ydl_opts.update({
                "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best",
                "merge_output_format": "mp4",
            })
        else:
            # ffmpeg がない場合は結合不要な単一ストリームを選択
            ydl_opts["format"] = "best[ext=mp4]/best"

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        downloaded = Path(ydl.prepare_filename(info))

        if audio_only and ffmpeg_path:
            downloaded = downloaded.with_suffix(".mp3")
        elif not downloaded.exists() and ffmpeg_path:
            mp4_candidate = downloaded.with_suffix(".mp4")
            if mp4_candidate.exists():
                downloaded = mp4_candidate

    if not downloaded.exists():
        files = list(out_path.iterdir())
        if not files:
            raise FileNotFoundError("ダウンロード後のファイルが見つかりませんでした。")
        downloaded = files[0]

    return downloaded


def upload_to_s3(file_path: Path, bucket: str, key_prefix: str = "videos") -> dict[str, Any]:
    s3 = boto3.client("s3")
    prefix = key_prefix.strip("/")
    s3_key = f"{prefix}/{file_path.name}" if prefix else file_path.name

    s3.upload_file(str(file_path), bucket, s3_key)
    presigned_url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": s3_key},
        ExpiresIn=3600,
    )

    return {
        "s3_bucket": bucket,
        "s3_key": s3_key,
        "s3_uri": f"s3://{bucket}/{s3_key}",
        "presigned_url": presigned_url,
    }


def _parse_event(event: dict[str, Any]) -> dict[str, Any]:
    if "body" in event and isinstance(event["body"], str):
        try:
            return json.loads(event["body"])
        except json.JSONDecodeError:
            pass
    return event


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    payload = _parse_event(event or {})
    url = payload.get("url")
    if not url:
        return {
            "statusCode": 400,
            "body": json.dumps({"error": "'url' が指定されていません。"}, ensure_ascii=False),
        }

    audio_only = bool(payload.get("audio_only", False))
    referer = (
        payload.get("referer")
        or payload.get("Referer")
        or os.environ.get("REFERER")
        or ""
    ).strip() or None

    # S3バケットとプレフィックスは環境変数から取得
    s3_bucket = os.environ.get("S3_BUCKET", "").strip()
    s3_prefix = os.environ.get("S3_PREFIX", "videos").strip()

    # AWS Lambda 上では環境変数 S3_BUCKET を必須にする
    is_aws_lambda = bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME")) and not bool(
        os.environ.get("AWS_LAMBDA_RUNTIME_API", "").startswith("127.0.0.1")
    )
    if is_aws_lambda and not s3_bucket:
        return {
            "statusCode": 500,
            "body": json.dumps(
                {
                    "error": "環境変数 'S3_BUCKET' が設定されていません。Lambda の環境変数を設定してください。"
                },
                ensure_ascii=False,
            ),
        }

    job_dir = Path(tempfile.gettempdir()) / f"dl-{uuid.uuid4().hex}"

    try:
        file_path = download_video(
            url,
            str(job_dir),
            audio_only=audio_only,
            referer=referer,
        )
        result: dict[str, Any] = {
            "filename": file_path.name,
            "size_bytes": file_path.stat().st_size,
        }

        if s3_bucket:
            result["saved_to"] = "s3"
            result.update(upload_to_s3(file_path, s3_bucket, s3_prefix))
        else:
            local_dir = Path("/tmp/downloads")
            local_dir.mkdir(parents=True, exist_ok=True)
            dest = local_dir / file_path.name
            shutil.move(str(file_path), str(dest))
            result["saved_to"] = "local"
            result["local_path"] = str(dest)

        return {
            "statusCode": 200,
            "body": json.dumps(result, ensure_ascii=False),
        }
    except Exception as e:
        return {
            "statusCode": 500,
            "body": json.dumps({"error": str(e)}, ensure_ascii=False),
        }
    finally:
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)
