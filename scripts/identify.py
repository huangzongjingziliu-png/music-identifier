#!/usr/bin/env python3
"""
Music Identifier - 识别视频/音频文件中的背景音乐（BGM）
支持 AudD 和 ACRCloud 两种识别引擎
支持识别后自动下载音乐
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import requests
except ImportError:
    print("❌ 需要安装 requests: pip3 install requests")
    sys.exit(1)


# ============================================================
# 音频提取模块
# ============================================================

def _find_ffmpeg() -> str:
    """自动查找 ffmpeg 可执行文件路径"""
    # 1. 系统PATH中查找
    import shutil
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    # 2. imageio-ffmpeg 自带的二进制
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        pass

    # 3. 常见安装路径
    candidates = [
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
        "/opt/local/bin/ffmpeg",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c

    return "ffmpeg"  # 最后兜底，让报错自然发生


def extract_audio(input_path: str, output_path: str, skip: float = 0, duration: float = 30) -> str:
    """从视频或音频文件中提取音频片段"""
    ffmpeg_bin = _find_ffmpeg()
    print(f"📽️ 正在提取音频: {input_path}")

    cmd = [
        ffmpeg_bin, "-y", "-i", input_path,
        "-vn",                          # 不包含视频
        "-acodec", "libmp3lame",       # MP3编码
        "-q:a", "2",                   # 高质量
    ]

    if skip > 0:
        cmd += ["-ss", str(skip)]

    if duration > 0:
        cmd += ["-t", str(duration)]

    cmd.append(output_path)

    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            print(f"⚠️ ffmpeg 警告: {result.stderr[-200:] if len(result.stderr) > 200 else result.stderr}")
        else:
            size_mb = os.path.getsize(output_path) / (1024 * 1024)
            print(f"✅ 音频提取完成: {output_path} ({size_mb:.1f}MB)")
            return output_path
    except FileNotFoundError:
        print("❌ ffmpeg 未安装，请运行: pip3 install imageio-ffmpeg")
        sys.exit(1)

    return output_path


# ============================================================
# AudD 识别引擎
# ============================================================

def identify_with_audd(audio_path: str, api_token: str = None) -> dict:
    """使用 AudD API 识别音乐"""
    print("🎵 使用 AudD 引擎识别中...")

    url = "https://api.audd.io/recognize"
    data = {
        "api_token": api_token or "test",
        "audio": (os.path.basename(audio_path), open(audio_path, "rb"), "audio/mpeg"),
        "return": "apple_music,spotify",
    }

    # 无Token时用公开演示接口
    if not api_token:
        url = "https://api.audd.io/recognizeWithOffset"
        data.pop("api_token")

    try:
        with open(audio_path, "rb") as f:
            files = {"file": (os.path.basename(audio_path), f, "audio/mpeg")}
            post_data = {}
            if api_token:
                post_data["api_token"] = api_token

            resp = requests.post(
                "https://api.audd.io/recognize",
                files=files,
                data=post_data,
                timeout=30,
            )

        result = resp.json()

        if result.get("status") == "success" and result.get("result"):
            song = result["result"]
            return {
                "title": song.get("title", "未知"),
                "artist": song.get("artist", "未知"),
                "album": song.get("album", "未知"),
                "release_date": song.get("release_date", "未知"),
                "label": song.get("label", "未知"),
                "confidence": song.get("score", 0) / 100 if isinstance(song.get("score"), (int, float)) else 0.9,
                "engine": "AudD",
                "spotify_url": song.get("spotify", {}).get("external_urls", {}).get("spotify", ""),
                "apple_music_url": song.get("apple_music", {}).get("url", ""),
            }
        elif result.get("status") == "no matches":
            return {"error": "未找到匹配的歌曲", "engine": "AudD", "status": "no_match"}
        elif result.get("error"):
            return {"error": result.get("error", {}).get("error_message", "识别失败"), "engine": "AudD"}
        else:
            return {"error": f"未知响应: {json.dumps(result, ensure_ascii=False)[:200]}", "engine": "AudD"}

    except requests.exceptions.Timeout:
        return {"error": "API请求超时", "engine": "AudD"}
    except Exception as e:
        return {"error": f"请求异常: {e}", "engine": "AudD"}


# ============================================================
# ACRCloud 识别引擎
# ============================================================

def identify_with_acrcloud(audio_path: str, host: str, key: str, secret: str) -> dict:
    """使用 ACRCloud API 识别音乐"""
    print("🎵 使用 ACRCloud 引擎识别中...")

    try:
        import hashlib
        import hmac
        import base64
        from urllib.parse import quote_plus

        # ACRCloud 签名
        http_method = "POST"
        http_uri = "/v1/identify"
        data_type = "audio"
        signature_version = "1"
        timestamp = int(time.time())

        # 构造签名字符串
        string_to_sign = "\n".join([
            http_method,
            http_uri,
            data_type,
            signature_version,
            str(timestamp),
        ])

        sign = base64.b64encode(
            hmac.new(
                secret.encode("ascii"),
                string_to_sign.encode("ascii"),
                digestmod=hashlib.sha1,
            ).digest()
        ).decode("ascii")

        with open(audio_path, "rb") as f:
            audio_data = f.read()
            audio_base64 = base64.b64encode(audio_data).decode("ascii")

        req_body = {
            "sample_bytes": len(audio_data),
            "sample": audio_base64,
            "audio_id": str(int(time.time())),
        }

        headers = {
            "Content-Type": "application/json",
            "access-key": key,
            "signature-version": signature_version,
            "signature": sign,
            "timestamp": str(timestamp),
        }

        resp = requests.post(
            f"https://{host}{http_uri}",
            json=req_body,
            headers=headers,
            timeout=30,
        )

        result = resp.json()

        status = result.get("status", {}).get("code", -1)

        if status == 0 and result.get("metadata", {}).get("music"):
            music = result["metadata"]["music"]
            external = music.get("external_metadata", {})
            spotify = external.get("spotify", {})

            # 尝试获取艺术家名
            artists = music.get("artists", [])
            artist_name = artists[0].get("name", "未知") if artists else "未知"

            return {
                "title": music.get("title", "未知"),
                "artist": artist_name,
                "album": music.get("album", {}).get("name", "未知"),
                "release_date": music.get("release_date", "未知"),
                "label": music.get("label", "未知"),
                "confidence": result.get("metadata", {}).get("result_type", "") == "1",
                "engine": "ACRCloud",
                "spotify_url": spotify.get("track", {}).get("external_urls", {}).get("spotify", ""),
            }
        elif status == 3006 or status == 3008:
            return {"error": "未找到匹配的歌曲", "engine": "ACRCloud", "status": "no_match"}
        else:
            msg = result.get("status", {}).get("msg", "识别失败")
            return {"error": f"ACRCloud 错误 ({status}): {msg}", "engine": "ACRCloud"}

    except ImportError:
        return {"error": "缺少依赖，请确保Python版本 >= 3.6", "engine": "ACRCloud"}
    except Exception as e:
        return {"error": f"ACRCloud 请求异常: {e}", "engine": "ACRCloud"}


# ============================================================
# 音乐下载模块
# ============================================================

def _find_ytdlp() -> str:
    """查找 yt-dlp 可执行文件路径"""
    system_ytdlp = shutil.which("yt-dlp")
    if system_ytdlp:
        return system_ytdlp
    return "yt-dlp"


def _sanitize_filename(name: str) -> str:
    """清理文件名中的非法字符"""
    # 移除/替换文件系统不允许的字符
    name = re.sub(r'[\\/:*?"<>|]', '', name)
    name = name.strip('. ')
    return name[:200] if name else "unknown"


def download_music(title: str, artist: str, output_dir: str = None) -> dict:
    """
    通过 yt-dlp 从 YouTube/SoundCloud 搜索并下载音乐
    返回 {"path": "文件路径", "source": "来源URL"} 或 {"error": "..."}
    """
    ytdlp_bin = _find_ytdlp()

    if not output_dir:
        output_dir = os.path.join(os.path.expanduser("~"), "Music", "music-identifier")
    os.makedirs(output_dir, exist_ok=True)

    # 构造搜索关键词
    query = f"{artist} {title}"
    search_url = f"ytsearch1:{query}"

    # 输出文件名模板
    safe_artist = _sanitize_filename(artist)
    safe_title = _sanitize_filename(title)
    output_template = os.path.join(output_dir, f"{safe_artist} - {safe_title}.%(ext)s")

    print(f"⬇️ 正在搜索并下载: {query}")

    cmd = [
        ytdlp_bin,
        "--no-playlist",
        "--extract-audio",
        "--audio-format", "mp3",
        "--audio-quality", "0",  # 最高质量
        "--output", output_template,
        "--no-overwrites",
        "--quiet",
        "--progress",
        search_url,
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)

        if result.returncode == 0:
            # 找到下载的文件
            expected_path = os.path.join(output_dir, f"{safe_artist} - {safe_title}.mp3")
            if os.path.exists(expected_path):
                size_mb = os.path.getsize(expected_path) / (1024 * 1024)
                print(f"✅ 下载完成: {expected_path} ({size_mb:.1f}MB)")
                return {"path": expected_path, "source": search_url, "size_mb": round(size_mb, 2)}
            else:
                # 可能文件名不完全匹配，搜索目录
                for f in os.listdir(output_dir):
                    if safe_title[:20] in f and f.endswith(".mp3"):
                        full_path = os.path.join(output_dir, f)
                        size_mb = os.path.getsize(full_path) / (1024 * 1024)
                        print(f"✅ 下载完成: {full_path} ({size_mb:.1f}MB)")
                        return {"path": full_path, "source": search_url, "size_mb": round(size_mb, 2)}
                return {"error": "下载完成但找不到文件", "source": search_url}
        else:
            err_msg = result.stderr.strip()[-300:] if result.stderr else "未知错误"
            return {"error": f"yt-dlp 下载失败: {err_msg}"}

    except subprocess.TimeoutExpired:
        return {"error": "下载超时（120秒）"}
    except FileNotFoundError:
        return {"error": "yt-dlp 未安装，请运行: pip3 install yt-dlp"}


# ============================================================
# 结果格式化输出
# ============================================================

def format_result(result: dict, format_type: str = "text"):
    """格式化识别结果"""

    if "error" in result:
        if format_type == "json":
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"\n{'='*50}")
            print(f"❌ 识别失败")
            print(f"   引擎: {result.get('engine', 'Unknown')}")
            print(f"   原因: {result['error']}")
            print(f"{'='*50}\n")
        return result

    if format_type == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        confidence_str = f"{result['confidence']*100:.0f}%"
        print(f"\n{'='*55}")
        print(f"🎶 识别成功！")
        print(f"{'='*55}")
        print(f"   🎵 歌曲名称：{result['title']}")
        print(f"   🎤 歌手/厂牌：{result['artist']}")
        print(f"   💿 专辑：{result['album']}")
        print(f"   📅 发行日期：{result['release_date']}")
        print(f"   🏷️ 唱片公司：{result['label']}")
        print(f"   ✅ 匹配度：{confidence_str}")
        print(f"   🔍 引擎：{result['engine']}")
        if result.get('spotify_url'):
            print(f"   🎧 Spotify: {result['spotify_url']}")
        if result.get('apple_music_url'):
            print(f"   🍎 Apple Music: {result['apple_music_url']}")
        if result.get('download_path'):
            print(f"   💾 已下载: {result['download_path']}")
        print(f"{'='*55}\n")

    return result


# ============================================================
# 主入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="Music Identifier - 识别视频/音频中的背景音乐BGM",
        epilog="示例: python3 identify.py video.mp4 --engine audd --skip 5 --duration 30",
    )
    parser.add_argument("input", help="视频或音频文件路径")
    parser.add_argument("--engine", choices=["audd", "acrcloud"], default="audd",
                        help="识别引擎 (默认: audd)")
    parser.add_argument("--skip", type=float, default=0,
                        help="跳过开头N秒 (默认: 0)")
    parser.add_argument("--duration", type=float, default=30,
                        help="识别片段长度，秒 (默认: 30)")
    parser.add_argument("--output", choices=["text", "json"], default="text",
                        help="输出格式 (默认: text)")
    parser.add_argument("--keep-audio", action="store_true",
                        help="保留临时音频文件不删除")
    parser.add_argument("--download", action="store_true",
                        help="识别成功后自动下载音乐（通过 yt-dlp 从 YouTube 搜索）")
    parser.add_argument("--download-dir", type=str, default=None,
                        help="下载目录（默认: ~/Music/music-identifier/）")

    args = parser.parse_args()

    input_path = os.path.abspath(args.input)
    if not os.path.exists(input_path):
        print(f"❌ 文件不存在: {input_path}")
        sys.exit(1)

    print(f"📍 输入文件: {input_path}")
    print(f"⏱️ 提取片段: 第{args.skip}秒开始，时长{args.duration}秒\n")

    # 创建临时目录存放音频
    tmp_dir = tempfile.mkdtemp(prefix="music_identify_")
    audio_path = os.path.join(tmp_dir, "extracted_audio.mp3")

    try:
        # Step 1: 提取音频
        extract_audio(input_path, audio_path, skip=args.skip, duration=args.duration)

        # Step 2: 根据选择的引擎进行识别
        result = None

        if args.engine == "audd":
            token = os.environ.get("AUDD_API_TOKEN")
            if not token:
                print("💡 未设置 AUDD_API_TOKEN，使用公开接口（可能有限制）")
            result = identify_with_audd(audio_path, api_token=token)

        elif args.engine == "acrcloud":
            host = os.environ.get("ACR_HOST")
            key = os.environ.get("ACR_ACCESS_KEY")
            secret = os.environ.get("ACR_SECRET")

            if not (host and key and secret):
                print("❌ ACRCloud 需要配置以下环境变量:")
                print("   export ACR_HOST=\"identify-eu-west-1.acrcloud.com\"")
                print("   export ACR_ACCESS_KEY=\"your-access-key\"")
                print("   export ACR_SECRET=\"your-secret\"")
                print("\n   注册地址: https://www.acrcloud.com/")
                sys.exit(1)

            result = identify_with_acrcloud(audio_path, host, key, secret)

        # Step 3: 输出结果
        format_result(result, args.output)

        # Step 4: 下载音乐（如果指定了 --download）
        if args.download and "error" not in result:
            title = result.get("title", "")
            artist = result.get("artist", "")
            if title and artist:
                dl_result = download_music(title, artist, output_dir=args.download_dir)
                if "error" in dl_result:
                    print(f"⚠️ 下载失败: {dl_result['error']}")
                else:
                    result["download_path"] = dl_result.get("path", "")
                    result["download_size_mb"] = dl_result.get("size_mb", 0)
                    # 重新输出带下载信息的结果
                    format_result(result, args.output)
            else:
                print("⚠️ 无法下载：缺少歌曲名称或歌手信息")

    finally:
        # 清理临时文件
        if not args.keep_audio:
            if os.path.exists(audio_path):
                os.remove(audio_path)
            if os.path.exists(tmp_dir) and not os.listdir(tmp_dir):
                os.rmdir(tmp_dir)


if __name__ == "__main__":
    main()
