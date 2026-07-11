import os, json, re, time, logging
from datetime import datetime
import os
os.environ["TZ"] = "Asia/Tokyo"
from pathlib import Path
import requests
from dotenv import load_dotenv
from google import genai

load_dotenv(".env.ai")
YOUTUBE_API_KEY    = os.getenv("YOUTUBE_API_KEY")
GEMINI_API_KEY     = os.getenv("GEMINI_API_KEY")
PLAYLIST_ID        = os.getenv("PLAYLIST_ID")
OBSIDIAN_VAULT     = os.getenv("OBSIDIAN_VAULT_PATH")
OBSIDIAN_SUBFOLDER = os.getenv("OBSIDIAN_SUBFOLDER", "AI活用ナレッジ蓄積/obsidian活用")
STATE_FILE         = os.getenv("STATE_FILE", "seen_videos_ai.json")
GEMINI_MODEL       = "gemini-2.5-flash"

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler("playlist_watcher_ai.log")])
log = logging.getLogger(__name__)

def fetch_playlist_video_ids(playlist_id):
    url, videos, page_token = "https://www.googleapis.com/youtube/v3/playlistItems", [], None
    while True:
        params = {"part":"snippet","playlistId":playlist_id,"maxResults":50,"key":YOUTUBE_API_KEY}
        if page_token: params["pageToken"] = page_token
        res = requests.get(url, params=params, timeout=10); res.raise_for_status()
        data = res.json()
        for item in data.get("items", []):
            s = item["snippet"]; vid = s.get("resourceId", {}).get("videoId")
            if vid: videos.append({"video_id":vid,"title":s.get("title",""),"channel":s.get("videoOwnerChannelTitle","")})
        page_token = data.get("nextPageToken")
        if not page_token: break

    for v in videos:
        v["published_at"] = get_video_published_date(v["video_id"])
    return videos

def get_video_published_date(video_id):
    try:
        url = "https://www.googleapis.com/youtube/v3/videos"
        params = {"part":"snippet","id":video_id,"key":YOUTUBE_API_KEY}
        res = requests.get(url, params=params, timeout=10); res.raise_for_status()
        data = res.json()
        if data.get("items"):
            pub_date = data["items"][0].get("snippet", {}).get("publishedAt", "")
            if pub_date and len(pub_date) >= 10:
                return pub_date[:10]
    except Exception as e:
        log.warning("公開日取得エラー " + video_id + ": " + str(e))
    return "不明"

def load_seen(f):
    p = Path(f)
    return set(json.loads(p.read_text(encoding="utf-8"))) if p.exists() else set()

def save_seen(f, seen):
    Path(f).write_text(json.dumps(list(seen)), encoding="utf-8")

def transcribe_with_gemini(video_id, title):
    client = genai.Client(api_key=GEMINI_API_KEY)
    yt_url = "https://www.youtube.com/watch?v=" + video_id
    prompt = (
        "以下のフォーマットでマークダウン形式で出力してください。タイトルは出力しないでください。\n\n"
        "## 概要\n"
        "（動画全体を300字程度で要約）\n\n"
        "## タイムスタンプ\n"
        "### HH:MM セクションタイトル\n"
        "- [MM:SS] トピック\n"
        "  - 具体的な内容・数字・銘柄名など詳細ポイント\n"
        "  - さらに詳細なポイント\n"
        "- [MM:SS] 次のトピック\n"
        "  - 詳細\n\n"
        "（以降同様に時系列で続ける）\n\n"
        "タイトル: " + title
    )
    for attempt in range(1, 4):
        try:
            res = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=[prompt, genai.types.Part.from_uri(file_uri=yt_url, mime_type="video/youtube")]
            )
            return res.text
        except Exception as e:
            log.warning("Geminiエラー attempt " + str(attempt) + ": " + str(e))
            if attempt < 3: time.sleep(5 * attempt)
            else: raise

def save_to_obsidian(video, transcript):
    vault = Path(OBSIDIAN_VAULT) / OBSIDIAN_SUBFOLDER
    vault.mkdir(parents=True, exist_ok=True)
    title_safe = re.sub(r'[\\/*?:"<>|]', "", video["title"])[:80]
    fname = video["published_at"] + " " + title_safe + ".md"
    content = (
        "---\n"
        "tags:\n"
        "- ステータス/未読\n"
        + ("- " + os.getenv("OBSIDIAN_TAG", "") + "\n" if os.getenv("OBSIDIAN_TAG") else "")
        + "video_id: " + video["video_id"] + "\n"
        "channel: " + video["channel"] + "\n"
        "url: https://www.youtube.com/watch?v=" + video["video_id"] + "\n"
        "published: " + video["published_at"] + "\n"
        "added: " + datetime.now().strftime("%Y-%m-%d %H:%M") + "\n"
        "---\n\n"
        "# " + video["title"] + "\n\n"
        + transcript + "\n"
    )
    (vault / fname).write_text(content, encoding="utf-8")
    log.info("保存: " + str(vault / fname))

def run():
    log.info("=== playlist_watcher_ai 開始 ===")
    for k, v in [("YOUTUBE_API_KEY",YOUTUBE_API_KEY),("GEMINI_API_KEY",GEMINI_API_KEY),("PLAYLIST_ID",PLAYLIST_ID),("OBSIDIAN_VAULT_PATH",OBSIDIAN_VAULT)]:
        if not v: raise EnvironmentError(k + " が未設定です")
    seen = load_seen(STATE_FILE)
    videos = fetch_playlist_video_ids(PLAYLIST_ID)
    new_videos = [v for v in videos if v["video_id"] not in seen]
    log.info("新規: " + str(len(new_videos)) + "件")
    for video in new_videos:
        log.info("処理: " + video["title"])
        try:
            transcript = transcribe_with_gemini(video["video_id"], video["title"])
            save_to_obsidian(video, transcript)
            seen.add(video["video_id"]); save_seen(STATE_FILE, seen)
        except Exception as e:
            log.error("スキップ: " + video["video_id"] + " / " + str(e))
            save_to_obsidian(video, "<!-- 文字起こし失敗: " + str(e)[:100] + " -->")
            seen.add(video["video_id"]); save_seen(STATE_FILE, seen)
    log.info("=== 完了 ===")

if __name__ == "__main__":
    run()
