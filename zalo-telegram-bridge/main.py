import os
import json
import time
import logging
import threading
import requests
from flask import Flask, request, jsonify
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler

load_dotenv()

# =====================================================================
# 1. CẤU HÌNH & LOGGING
# =====================================================================
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
ZALO_BOT_TOKEN = os.environ.get("ZALO_BOT_TOKEN", "").strip()
ADMIN_TG_ID = str(os.environ.get("ADMIN_TG_ID", "")).strip()
DEFAULT_ZALO_CHAT_ID = os.environ.get("DEFAULT_ZALO_CHAT_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-6.2-sol").strip()
CALENDAR_ID = os.environ.get("CALENDAR_ID", "mrkun28@gmail.com").strip()
GOOGLE_CREDENTIALS_JSON = os.environ.get("GOOGLE_CREDENTIALS_JSON", "").strip()
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "https://quan-ly-tien-phong-1.onrender.com").strip().rstrip("/")
PORT = int(os.environ.get("PORT", "5050"))

TOKENS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "google_tokens.json")
tokens_lock = threading.Lock()

CONTACTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "contacts.json")
contacts_lock = threading.Lock()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("bridge.log", encoding="utf-8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("ZaloTelegramBridge")

app = Flask(__name__)


# =====================================================================
# 2. QUẢN LÝ DANH BẠ ZALO (contacts.json)
# =====================================================================
def load_contacts() -> dict:
    with contacts_lock:
        if os.path.exists(CONTACTS_FILE):
            try:
                with open(CONTACTS_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Lỗi đọc contacts.json: {e}")
        return {}


def save_contacts(contacts: dict) -> None:
    with contacts_lock:
        with open(CONTACTS_FILE, "w", encoding="utf-8") as f:
            json.dump(contacts, f, ensure_ascii=False, indent=2)


def resolve_zalo_target(target_or_name: str) -> str:
    target = (target_or_name or "").strip()
    if not target:
        return DEFAULT_ZALO_CHAT_ID
    contacts = load_contacts()
    # Tìm theo tên gợi nhớ (không phân biệt hoa thường)
    for k, v in contacts.items():
        if k.lower() == target.lower():
            return str(v)
    return target


# =====================================================================
# 3. HÀM GỌI API CÓ TỰ ĐỘNG RETRY KHI MẤT MẠNG
# =====================================================================
def request_with_retry(method: str, url: str, retries: int = 3, **kwargs) -> requests.Response:
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.request(method, url, timeout=kwargs.pop("timeout", 15), **kwargs)
            return resp
        except requests.RequestException as e:
            last_err = e
            logger.warning(f"Lỗi mạng (lần {attempt}/{retries}) khi gọi {url}: {e}")
            if attempt < retries:
                time.sleep(1.5 * attempt)
    raise RuntimeError(f"Không thể kết nối sau {retries} lần thử: {last_err}")


def send_telegram_message(chat_id: str, text: str, parse_mode: str = "HTML") -> dict:
    if not TELEGRAM_BOT_TOKEN:
        return {"ok": False, "error": "Thiếu TELEGRAM_BOT_TOKEN"}
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        resp = request_with_retry("POST", url, json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode
        })
        return resp.json()
    except Exception as e:
        logger.error(f"Lỗi gửi Telegram: {e}")
        return {"ok": False, "error": str(e)}


def send_zalo_api(endpoint: str, payload: dict) -> dict:
    """
    Gọi Zalo Bot HTTP API:
    - sendMessage: {"chat_id": ..., "text": ...}
    - sendPhoto:   {"chat_id": ..., "photo": ..., "caption": ...}
    - sendFile:    {"chat_id": ..., "file": ..., "caption": ...}
    """
    if not ZALO_BOT_TOKEN:
        return {"ok": False, "error": "Thiếu ZALO_BOT_TOKEN trong .env"}
    clean_token = ZALO_BOT_TOKEN.strip()
    if clean_token.startswith("bot"):
        clean_token = clean_token[3:]
    url = f"https://bot-api.zaloplatforms.com/bot{clean_token}/{endpoint}"
    try:
        resp = request_with_retry("POST", url, json=payload)
        data = resp.json()
        if resp.status_code >= 400 or (isinstance(data, dict) and data.get("ok") is False):
            logger.error(f"Zalo API lỗi ({endpoint}): {resp.status_code} - {data}")
        return data
    except Exception as e:
        logger.error(f"Lỗi gọi Zalo API ({endpoint}): {e}")
        return {"ok": False, "error": str(e)}


def get_telegram_file_url(file_id: str) -> str:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getFile"
    resp = request_with_retry("GET", url, params={"file_id": file_id})
    data = resp.json()
    if data.get("ok"):
        file_path = data["result"]["file_path"]
        return f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}"
    raise RuntimeError(f"Không lấy được file Telegram: {data}")


# =====================================================================
# 4. XỬ LÝ LỆNH TELEGRAM -> ZALO
# =====================================================================
chat_histories = {}


def load_user_tokens() -> dict:
    with tokens_lock:
        if os.path.exists(TOKENS_FILE):
            try:
                with open(TOKENS_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}


def save_user_token(zalo_id: str, token_data: dict) -> None:
    with tokens_lock:
        data = {}
        if os.path.exists(TOKENS_FILE):
            try:
                with open(TOKENS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                pass
        data[str(zalo_id)] = token_data
        with open(TOKENS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def get_user_month_events(zalo_id: str) -> tuple[bool, list]:
    """Trả về (đã_đăng_nhập, danh_sách_sự_kiện_trong_tháng)."""
    tokens = load_user_tokens()
    tok = tokens.get(str(zalo_id))
    if not tok:
        return False, []
    access_token = tok.get("access_token")
    refresh_token = tok.get("refresh_token")

    import datetime
    now_vn = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    start_month = now_vn.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if now_vn.month == 12:
        end_month = start_month.replace(year=now_vn.year + 1, month=1)
    else:
        end_month = start_month.replace(month=now_vn.month + 1)

    def _fetch(at: str):
        return requests.get(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            headers={"Authorization": f"Bearer {at}"},
            params={
                "timeMin": start_month.isoformat(),
                "timeMax": end_month.isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime"
            },
            timeout=10
        )

    res = _fetch(access_token)
    if res.status_code == 401 and refresh_token and GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
        ref_res = requests.post("https://oauth2.googleapis.com/token", data={
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token"
        }, timeout=10).json()
        if ref_res.get("access_token"):
            access_token = ref_res["access_token"]
            tok["access_token"] = access_token
            save_user_token(zalo_id, tok)
            res = _fetch(access_token)

    if res.status_code == 200:
        return True, res.json().get("items", [])
    return True, []


def format_month_events_zalo(events: list) -> str:
    if not events:
        return "Chưa có sự kiện gì trong tháng"
    lines = ["📅 LỊCH SỰ KIỆN TRONG THÁNG:"]
    for ev in events:
        summary = ev.get("summary", "(Không tiêu đề)")
        start_obj = ev.get("start", {})
        end_obj = ev.get("end", {})
        start_dt = start_obj.get("dateTime") or ""
        end_dt = end_obj.get("dateTime") or ""
        raw_date = (start_dt or start_obj.get("date") or "")[:10]
        if len(raw_date) == 10:
            y, m, d = raw_date.split("-")
            date_vn = f"{d}/{m}/{y}"
        else:
            date_vn = raw_date
        if len(start_dt) >= 16 and len(end_dt) >= 16:
            time_range = f"{start_dt[11:16]} - {end_dt[11:16]} "
        elif len(start_dt) >= 16:
            time_range = f"{start_dt[11:16]} "
        else:
            time_range = "Cả ngày "
        lines.append(f"Sự kiện: {time_range}{date_vn}; {summary}")
    return "\n".join(lines)


def get_google_calendar_service():
    try:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build
        scopes = ["https://www.googleapis.com/auth/calendar.readonly"]
        if GOOGLE_CREDENTIALS_JSON:
            info = json.loads(GOOGLE_CREDENTIALS_JSON)
            creds = Credentials.from_service_account_info(info, scopes=scopes)
            return build("calendar", "v3", credentials=creds)
        cred_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "credentials.json")
        if os.path.exists(cred_path):
            creds = Credentials.from_service_account_file(cred_path, scopes=scopes)
            return build("calendar", "v3", credentials=creds)
    except Exception as e:
        logger.warning(f"Không khởi tạo được Google Calendar: {e}")
    return None


def get_upcoming_calendar_events(days: int = 2) -> list:
    service = get_google_calendar_service()
    if not service or not CALENDAR_ID:
        return []
    import datetime
    now_vn = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    time_min = now_vn.isoformat()
    time_max = (now_vn + datetime.timedelta(days=days)).isoformat()
    try:
        res = service.events().list(
            calendarId=CALENDAR_ID,
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy="startTime"
        ).execute()
        return res.get("items", [])
    except Exception as e:
        logger.warning(f"Lỗi đọc Google Calendar: {e}")
        return []


def format_calendar_text(events: list, title: str = "📅 LỊCH SỰ KIỆN SẮP TỚI") -> str:
    if not events:
        return f"{title}\n• Không có sự kiện nào sắp tới (hoặc chưa cấu hình GOOGLE_CREDENTIALS_JSON)."
    lines = [title, "━━━━━━━━━━━━━━━━━━━━━"]
    for ev in events[:10]:
        summary = ev.get("summary", "(Không tiêu đề)")
        start = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date") or ""
        lines.append(f"• {start[:16].replace('T', ' ')} — {summary}")
    return "\n".join(lines)


def get_live_gold_context() -> str:
    try:
        res = requests.get("https://anx.io.vn/data/gold.json", timeout=5)
        if res.status_code == 200:
            items = res.json().get("data", [])
            if items:
                lines = [f"- {i.get('productTypeName')}: Mua {i.get('priceIn'):,}đ / Bán {i.get('priceOut'):,}đ (VNĐ/chỉ)" for i in items]
                return "Dữ liệu giá vàng cập nhật mới nhất:\n" + "\n".join(lines)
    except Exception:
        pass
    return ""


def ask_gemini_ai(user_text: str, user_id: str = "default") -> str:
    import datetime
    now_vn = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    thu_vn = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"][now_vn.weekday()]
    time_ctx = f"Thời gian thực tế hiện tại (Việt Nam GMT+7): {thu_vn}, ngày {now_vn.strftime('%d/%m/%Y')}, lúc {now_vn.strftime('%H:%M')}."

    history = chat_histories.get(user_id, [])[-6:]
    extra_ctx = ""
    lower_txt = user_text.lower()
    if any(k in lower_txt for k in ("vàng", "sjc", "phú quý", "nhẫn tròn", "giá vàng")):
        extra_ctx += "\n" + get_live_gold_context()
    if any(k in lower_txt for k in ("lịch", "sự kiện", "hôm nay", "ngày mai", "nhắc", "calendar")):
        evs = get_upcoming_calendar_events(days=3)
        if evs:
            extra_ctx += "\n" + format_calendar_text(evs, "Sự kiện Google Calendar thực tế của người dùng:")

    system_instruction = (
        f"{time_ctx}\n"
        "Bạn là trợ lý AI Anx thông minh. Quy tắc bắt buộc:\n"
        "1. Trả lời THẲNG VÀO TRỌNG TÂM bằng tiếng Việt, ngắn gọn, tự nhiên.\n"
        "2. KHÔNG hỏi vặn lại người dùng nếu có thể trả lời trực tiếp.\n"
        "3. KHÔNG dùng ký tự markdown ** hoặc # vì Zalo không hiển thị được."
        f"{extra_ctx}"
    )

    reply_text = ""
    # 1. Thử quay vòng các model Google Gemini
    if GEMINI_API_KEY and not GEMINI_API_KEY.startswith("sk-"):
        prompt_text = system_instruction + "\n\n"
        for h in history:
            prompt_text += f"{'Người dùng' if h['role'] == 'user' else 'Trợ lý'}: {h['content']}\n"
        prompt_text += f"Người dùng: {user_text}\nTrợ lý:"
        payload = {"contents": [{"parts": [{"text": prompt_text}]}]}
        for model in ("gemini-2.5-flash-lite", "gemini-3-flash-preview", "gemini-2.5-flash"):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            try:
                resp = request_with_retry("POST", url, json=payload, timeout=12)
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                    if text:
                        reply_text = text
                        break
                logger.warning(f"Gemini {model} trả về {resp.status_code}: {resp.text[:150]}")
            except Exception as e:
                logger.warning(f"Lỗi gọi Gemini {model}: {e}")

    # 2. Quay vòng sang Codex / OpenAI-compatible API nếu Gemini không phản hồi
    if not reply_text:
        sk_key = OPENAI_API_KEY or (GEMINI_API_KEY if GEMINI_API_KEY.startswith("sk-") else "")
        if sk_key:
            messages = [{"role": "system", "content": system_instruction}] + history + [{"role": "user", "content": user_text}]
            try:
                resp = request_with_retry(
                    "POST",
                    f"{OPENAI_BASE_URL}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {sk_key}",
                        "Content-Type": "application/json",
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                    },
                    json={"model": OPENAI_MODEL, "messages": messages},
                    timeout=20
                )
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["choices"][0]["message"]["content"].strip()
                    if text:
                        reply_text = text
                else:
                    logger.warning(f"OpenAI/Codex trả về {resp.status_code}: {resp.text[:150]}")
                    if ADMIN_TG_ID:
                        send_telegram_message(ADMIN_TG_ID, f"⚠️ Codex AI lỗi HTTP {resp.status_code}: <code>{resp.text[:120]}</code>")
            except Exception as e:
                logger.error(f"Lỗi gọi OpenAI/Codex AI: {e}")
                if ADMIN_TG_ID:
                    send_telegram_message(ADMIN_TG_ID, f"⚠️ Lỗi kết nối Codex AI: <code>{str(e)[:120]}</code>")

    if reply_text:
        reply_text = reply_text.replace("**", "")
        history.append({"role": "user", "content": user_text})
        history.append({"role": "assistant", "content": reply_text})
        chat_histories[user_id] = history[-6:]
        return reply_text

    # 3. Fallback lịch sự nếu cả 2 API AI đều lỗi, không bao giờ im lặng
    return "Tôi đã nhận được tin nhắn của bạn! Hiện kết nối AI đang tạm bận, bạn có thể gõ /thoitiet, /tintuc hoặc /start để sử dụng ngay nhé."


def handle_telegram_message(msg: dict) -> None:
    chat_id = str(msg.get("chat", {}).get("id", ""))
    from_id = str(msg.get("from", {}).get("id", ""))
    text = (msg.get("text") or msg.get("caption") or "").strip()

    if not text.startswith("/"):
        if text and (GEMINI_API_KEY or OPENAI_API_KEY) and (not ADMIN_TG_ID or from_id == ADMIN_TG_ID):
            ai_reply = ask_gemini_ai(text, chat_id)
            if ai_reply:
                send_telegram_message(chat_id, f"🤖 {ai_reply}", parse_mode="HTML")
        return

    # Kiểm tra quyền Admin
    if ADMIN_TG_ID and from_id != ADMIN_TG_ID:
        send_telegram_message(chat_id, "⛔ Bạn không có quyền sử dụng cầu nối Zalo này.")
        return

    cmd = text.split()[0].split("@")[0].lower()

    if cmd == "/start":
        send_telegram_message(
            chat_id,
            "🌉 <b>ZALO <-> TELEGRAM BRIDGE SẴN SÀNG</b>\n\n"
            "• <code>/zalo &lt;nội dung&gt;</code> : Gửi tới Zalo mặc định\n"
            "• <code>/zalo &lt;tên_hoặc_id&gt; | &lt;nội dung&gt;</code> : Gửi tới người/nhóm chỉ định\n"
            "• <code>/add_zalo &lt;tên&gt; &lt;chat_id&gt;</code> : Lưu danh bạ Zalo\n"
            "• <code>/list_zalo</code> : Xem danh bạ đã lưu\n"
            "• Gửi kèm <b>Ảnh/File</b> với chú thích <code>/zalo ...</code> để chuyển tiếp sang Zalo."
        )
        return

    if cmd == "/add_zalo":
        parts = text.split(maxsplit=2)
        if len(parts) < 3:
            send_telegram_message(chat_id, "⚠️ Cú pháp: <code>/add_zalo &lt;tên&gt; &lt;zalo_chat_id&gt;</code>")
            return
        name, zalo_id = parts[1].strip(), parts[2].strip()
        contacts = load_contacts()
        contacts[name] = zalo_id
        save_contacts(contacts)
        send_telegram_message(chat_id, f"✅ Đã lưu danh bạ Zalo: <b>{name}</b> → <code>{zalo_id}</code>")
        return

    if cmd == "/list_zalo":
        contacts = load_contacts()
        if not contacts:
            send_telegram_message(chat_id, "📭 Danh bạ Zalo đang trống.")
            return
        lines = [f"• <b>{k}</b>: <code>{v}</code>" for k, v in contacts.items()]
        send_telegram_message(chat_id, "📒 <b>DANH BẠ ZALO:</b>\n" + "\n".join(lines))
        return

    if cmd == "/zalo":
        raw_arg = text[len(text.split()[0]):].strip()
        if "|" in raw_arg:
            target_part, content = raw_arg.split("|", 1)
            zalo_chat_id = resolve_zalo_target(target_part)
            content = content.strip()
        else:
            zalo_chat_id = DEFAULT_ZALO_CHAT_ID
            content = raw_arg

        if not zalo_chat_id:
            send_telegram_message(chat_id, "⚠️ Chưa có <code>DEFAULT_ZALO_CHAT_ID</code> và bạn chưa chỉ định người nhận.")
            return

        # Kiểm tra xem có ảnh hoặc file đính kèm không
        photos = msg.get("photo")
        document = msg.get("document")

        if photos:
            file_id = photos[-1]["file_id"]
            try:
                file_url = get_telegram_file_url(file_id)
                res = send_zalo_api("sendPhoto", {
                    "chat_id": zalo_chat_id,
                    "photo": file_url,
                    "caption": content
                })
            except Exception as e:
                res = {"ok": False, "error": str(e)}
        elif document:
            file_id = document["file_id"]
            try:
                file_url = get_telegram_file_url(file_id)
                res = send_zalo_api("sendFile", {
                    "chat_id": zalo_chat_id,
                    "file": file_url,
                    "caption": content
                })
            except Exception as e:
                res = {"ok": False, "error": str(e)}
        else:
            if not content:
                send_telegram_message(chat_id, "⚠️ Vui lòng nhập nội dung cần gửi.")
                return
            res = send_zalo_api("sendMessage", {
                "chat_id": zalo_chat_id,
                "text": content
            })

        if res.get("ok") or res.get("error") == 0:
            send_telegram_message(chat_id, f"✅ Đã gửi sang Zalo (<code>{zalo_chat_id}</code>) thành công!")
        else:
            send_telegram_message(chat_id, f"❌ Gửi Zalo thất bại:\n<code>{json.dumps(res, ensure_ascii=False)}</code>")


def telegram_polling_loop() -> None:
    if not TELEGRAM_BOT_TOKEN:
        logger.warning("Chưa cấu hình TELEGRAM_BOT_TOKEN — tạm dừng Telegram Polling.")
        return
    logger.info("Bắt đầu Telegram Long Polling...")
    offset = 0
    while True:
        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates"
            resp = requests.get(url, params={"offset": offset, "timeout": 30}, timeout=35)
            data = resp.json()
            if data.get("ok"):
                for upd in data.get("result", []):
                    offset = upd["update_id"] + 1
                    if "message" in upd:
                        threading.Thread(
                            target=handle_telegram_message,
                            args=(upd["message"],),
                            daemon=True
                        ).start()
        except Exception as e:
            logger.error(f"Lỗi Telegram Polling: {e}")
            time.sleep(3)


# =====================================================================
# 5. FLASK WEBHOOK (ZALO -> TELEGRAM) & API PHÁT 2 ĐƯỜNG SONG SONG
# =====================================================================
@app.route("/auth/google", methods=["GET"])
def auth_google():
    zalo_id = request.args.get("zalo_id", "").strip()
    if not GOOGLE_CLIENT_ID:
        return "<h3>⚠️ Chưa cấu hình GOOGLE_CLIENT_ID trên Render.</h3>", 500
    import urllib.parse
    redirect_uri = f"{PUBLIC_BASE_URL}/auth/google/callback"
    params = urllib.parse.urlencode({
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/calendar.readonly",
        "access_type": "offline",
        "prompt": "consent",
        "state": zalo_id
    })
    from flask import redirect
    return redirect(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")


@app.route("/auth/google/callback", methods=["GET"])
def auth_google_callback():
    code = request.args.get("code", "")
    zalo_id = request.args.get("state", "").strip()
    if not code:
        return "<h3>❌ Đăng nhập thất bại hoặc bị hủy.</h3>", 400
    redirect_uri = f"{PUBLIC_BASE_URL}/auth/google/callback"
    tok_res = requests.post("https://oauth2.googleapis.com/token", data={
        "code": code,
        "client_id": GOOGLE_CLIENT_ID,
        "client_secret": GOOGLE_CLIENT_SECRET,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code"
    }, timeout=15).json()
    if not tok_res.get("access_token"):
        return f"<h3>❌ Lỗi lấy token Google: {tok_res}</h3>", 400
    if zalo_id:
        save_user_token(zalo_id, tok_res)
        _, month_events = get_user_month_events(zalo_id)
        msg = "✅ Đăng nhập Google Calendar thành công!\n\n" + format_month_events_zalo(month_events)
        send_zalo_api("sendMessage", {"chat_id": zalo_id, "text": msg})
    return "<h2>✅ Đăng nhập thành công! Bạn có thể đóng trang này và quay lại Zalo.</h2>"


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "zalo-telegram-bridge"})


def get_quick_weather_text() -> str:
    try:
        om = requests.get(
            "https://api.open-meteo.com/v1/forecast?latitude=21.0285&longitude=105.8542"
            "&current=temperature_2m,relative_humidity_2m,apparent_temperature,wind_speed_10m&timezone=auto",
            timeout=8
        ).json()
        cur = om.get("current", {})
        return (
            f"🌤 THỜI TIẾT HÀ NỘI HIỆN TẠI\n"
            f"• Nhiệt độ: {cur.get('temperature_2m', '--')}°C (Cảm nhận: {cur.get('apparent_temperature', '--')}°C)\n"
            f"• Độ ẩm: {cur.get('relative_humidity_2m', '--')}%\n"
            f"• Gió: {cur.get('wind_speed_10m', '--')} km/h"
        )
    except Exception as e:
        return f"⚠️ Không lấy được thời tiết lúc này: {e}"


sent_news_links = set()


def get_quick_news_items(exclude_sent: bool = True) -> list:
    import xml.etree.ElementTree as ET
    import re as _re
    rss_urls = [
        "https://vnexpress.net/rss/tin-moi-nhat.rss",
        "https://tuoitre.vn/rss/tin-moi-nhat.rss"
    ]
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    all_articles = []
    for url in rss_urls:
        try:
            res = requests.get(url, headers=headers, timeout=8)
            if res.status_code == 200 and b"<rss" in res.content[:500].lower():
                root = ET.fromstring(res.content)
                for item in root.findall(".//item")[:20]:
                    title = (item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    raw_desc = (item.findtext("description") or "").strip()
                    img_match = _re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw_desc)
                    img_url = img_match.group(1) if img_match else ""
                    clean_desc = _re.sub(r'<[^>]+>', '', raw_desc).strip()
                    if link:
                        all_articles.append({
                            "title": title,
                            "link": link,
                            "desc": clean_desc[:180] + ("..." if len(clean_desc) > 180 else ""),
                            "image": img_url
                        })
        except Exception:
            continue
    if not all_articles:
        return []
    if exclude_sent:
        fresh = [a for a in all_articles if a["link"] not in sent_news_links]
        if len(fresh) < 5:
            sent_news_links.clear()
            fresh = all_articles
        chosen = fresh[:5]
        for a in chosen:
            sent_news_links.add(a["link"])
        return chosen
    return all_articles[:5]


def get_quick_news_text() -> str:
    articles = get_quick_news_items()
    if not articles:
        return "⚠️ Tạm thời không lấy được tin tức RSS lúc này."
    lines = ["📰 5 TIN TỨC MỚI NHẤT:"]
    for i, a in enumerate(articles, 1):
        lines.append(f"{i}. {a['title']}\n🔗 {a['link']}")
    return "\n\n".join(lines)


def send_zalo_news_cards(chat_id: str) -> dict:
    articles = get_quick_news_items()
    if not articles:
        return send_zalo_api("sendMessage", {"chat_id": chat_id, "text": "⚠️ Tạm thời không lấy được tin tức RSS lúc này."})
    last_res = {"ok": True}
    for a in articles:
        caption = f"📌 {a['title']}\n\n📝 {a['desc']}\n\n🔗 {a['link']}"
        if a["image"]:
            last_res = send_zalo_api("sendPhoto", {"chat_id": chat_id, "photo": a["image"], "caption": caption})
        else:
            last_res = send_zalo_api("sendMessage", {"chat_id": chat_id, "text": caption})
    return last_res


AUTO_DELETE_SECONDS = int(os.environ.get("AUTO_DELETE_SECONDS", "60"))


def schedule_delete_zalo_message(chat_id: str, message_id: str, delay: int = AUTO_DELETE_SECONDS) -> None:
    if not chat_id or not message_id or not ZALO_BOT_TOKEN:
        return
    def _del():
        try:
            send_zalo_api("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
        except Exception:
            pass
    threading.Timer(delay, _del).start()


def schedule_delete_tg_message(chat_id: str, message_id: int, delay: int = AUTO_DELETE_SECONDS) -> None:
    if not chat_id or not message_id or not TELEGRAM_BOT_TOKEN:
        return
    def _del():
        try:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/deleteMessage",
                json={"chat_id": chat_id, "message_id": message_id},
                timeout=5
            )
        except Exception:
            pass
    threading.Timer(delay, _del).start()


@app.route("/zalo-webhook", methods=["POST"])
def zalo_webhook():
    """Nhận tin nhắn từ Zalo Bot, tự động trả lời lệnh trên Zalo và forward về Telegram Admin."""
    data = request.get_json(silent=True) or {}
    logger.info(f"Nhận Zalo Webhook: {data}")

    sender_id = (
        data.get("message", {}).get("chat", {}).get("id")
        or data.get("message", {}).get("from", {}).get("id")
        or data.get("sender", {}).get("id")
        or data.get("user_id")
        or "Unknown"
    )
    sender_name = (
        data.get("message", {}).get("from", {}).get("display_name")
        or data.get("message", {}).get("from", {}).get("name")
        or data.get("sender", {}).get("name")
        or "Khách Zalo"
    )
    msg_text = (data.get("message", {}).get("text") or data.get("text") or "").strip()
    zalo_msg_id = data.get("message", {}).get("message_id") or data.get("message_id") or ""

    # Nếu tin nhắn không bắt đầu bằng '/': ưu tiên trả lời bằng AI nếu đã cấu hình GEMINI_API_KEY hoặc OPENAI_API_KEY
    if sender_id != "Unknown" and msg_text and not msg_text.startswith("/"):
        if GEMINI_API_KEY or OPENAI_API_KEY:
            ai_reply = ask_gemini_ai(msg_text, sender_id)
            if ai_reply:
                send_zalo_api("sendMessage", {"chat_id": sender_id, "text": f"🤖 {ai_reply}"})
                if ADMIN_TG_ID:
                    send_telegram_message(
                        ADMIN_TG_ID,
                        f"💬 <b>ZALO AI CHAT</b>\n👤 <b>{sender_name}</b> (<code>{sender_id}</code>): {msg_text}\n🤖 <i>{ai_reply}</i>"
                    )
                return jsonify({"ok": True})

        if zalo_msg_id:
            schedule_delete_zalo_message(sender_id, zalo_msg_id)
        if ADMIN_TG_ID:
            tg_res = send_telegram_message(
                ADMIN_TG_ID,
                f"💬 <b>TIN NHẮN NGOÀI LỆNH TỪ ZALO</b> (tự xóa sau {AUTO_DELETE_SECONDS}s)\n"
                f"👤 Người gửi: <b>{sender_name}</b> (<code>{sender_id}</code>)\n"
                f"📝 Nội dung: {msg_text}"
            )
            if tg_res.get("ok") and tg_res.get("result", {}).get("message_id"):
                schedule_delete_tg_message(ADMIN_TG_ID, tg_res["result"]["message_id"])
        return jsonify({"ok": True})

    # Tự động trả lời các lệnh phổ biến ngay trên Zalo
    if sender_id != "Unknown" and msg_text.startswith("/"):
        z_cmd = msg_text.split()[0].lower()
        auto_reply = None
        if z_cmd == "/start":
            auto_reply = (
                "🤖 HỆ THỐNG ANX - QUẢN LÝ TIỀN PHÒNG & THÔNG TIN\n"
                "━━━━━━━━━━━━━━━━━━━━━━━\n"
                "Danh sách lệnh hỗ trợ:\n"
                "• /thoitiet : Thời tiết hiện tại\n"
                "• /thoitiethientai : Thời tiết & cảnh báo\n"
                "• /tintuc : 5 tin tức mới nhất kèm ảnh\n"
                "• /tinhcn : Tính nhanh điện nước (gõ /tinhcn để xem hướng dẫn)\n"
                "• /shopee : Kho mã giảm giá Shopee hôm nay\n"
                "• /lich : Xem sự kiện Google Calendar sắp tới\n"
                "• /websitecn : Mở giao diện Web thời tiết & tin tức"
            )
        elif z_cmd == "/lich":
            logged_in, month_events = get_user_month_events(sender_id)
            if not logged_in:
                login_url = f"{PUBLIC_BASE_URL}/auth/google?zalo_id={sender_id}"
                auto_reply = (
                    "🔐 Bạn chưa kết nối Google Calendar.\n"
                    f"👉 Bấm vào link để Đăng nhập:\n{login_url}"
                )
            else:
                auto_reply = format_month_events_zalo(month_events)
        elif z_cmd in ("/thoitiet", "/thoitiethientai"):
            auto_reply = get_quick_weather_text()
        elif z_cmd == "/tintuc":
            z_res = send_zalo_news_cards(sender_id)
            if not (z_res.get("ok") or z_res.get("error") == 0) and ADMIN_TG_ID:
                send_telegram_message(
                    ADMIN_TG_ID,
                    f"⚠️ <b>Lỗi gửi tin tức sang Zalo:</b>\n<code>{json.dumps(z_res, ensure_ascii=False)}</code>"
                )
            auto_reply = None
        elif z_cmd == "/shopee":
            import datetime
            ngay = datetime.date.today().strftime('%d/%m/%Y')
            auto_reply = (
                f"🛍️ KHO MÃ SHOPEE HÔM NAY ({ngay})\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"• 🎟️ Kho Tổng Hợp Mã Giảm Giá: https://shopee.vn/m/ma-giam-gia\n"
                f"• ⚡ Săn Voucher Khung Giờ Hot: https://shopee.vn/m/voucher-hot\n"
                f"• 🚚 Mã Freeship Extra: https://shopee.vn/m/mien-phi-van-chuyen"
            )
        elif z_cmd == "/websitecn":
            auto_reply = (
                "🌐 GIAO DIỆN WEB THỜI TIẾT & TIN TỨC ANX\n"
                "• Trang chủ: https://anx.io.vn/\n"
                "• Tụng Kinh Online: https://anx.io.vn/tung-kinh/"
            )
        elif z_cmd == "/tinhcn":
            arg = msg_text[len("/tinhcn"):].strip()
            parts = [p.strip() for p in arg.split(";") if p.strip()]
            if len(parts) < 4:
                auto_reply = (
                    "⚠️ Cú pháp: /tinhcn <số1>;<số2>;<số3>;<số4>;<số5>\n"
                    "Thứ tự 5 số cần nhập:\n"
                    "1️⃣ Số điện cũ\n"
                    "2️⃣ Số điện mới\n"
                    "3️⃣ Số nước cũ\n"
                    "4️⃣ Số nước mới\n"
                    "5️⃣ Số khóa cài đặt (nếu có, không có thì bỏ qua)\n\n"
                    "📌 Ví dụ: /tinhcn 13308;13461;832;840;8"
                )
            else:
                try:
                    import datetime
                    sdcu, sdm, sncu, snm = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
                    sk = int(parts[4]) if len(parts) > 4 else 0
                    so_dien = max(0, sdm - sdcu)
                    so_nuoc = max(0, snm - sncu)
                    tien_nha = 3500000
                    phi_dich_vu = 300000
                    tien_dien = so_dien * 3500
                    tien_nuoc = so_nuoc * 35000
                    tong = tien_nha + tien_dien + tien_nuoc + phi_dich_vu
                    ngay = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime('%d/%m/%Y')
                    auto_reply = (
                        f"🏠 HÓA ĐƠN TIỀN NHÀ ({ngay})\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"• Tiền nhà cố định (AN): {tien_nha:,} VNĐ\n"
                        f"• Số điện: {sdcu} ➔ {sdm} ({so_dien} kWh × 3,500đ) = {tien_dien:,} VNĐ\n"
                        f"• Số nước: {sncu} ➔ {snm} ({so_nuoc} m³ × 35,000đ) = {tien_nuoc:,} VNĐ\n"
                        f"• Phí tiện ích & dịch vụ: {phi_dich_vu:,} VNĐ\n"
                        f"• Số khóa cài đặt: {sk}\n"
                        f"━━━━━━━━━━━━━━━━━━━━━\n"
                        f"👉 TỔNG CỘNG: {tong:,} VNĐ"
                    )
                except ValueError:
                    auto_reply = "⚠️ Vui lòng nhập các số nguyên hợp lệ cách nhau bằng dấu chấm phẩy (;)."

        if auto_reply:
            z_res = send_zalo_api("sendMessage", {"chat_id": sender_id, "text": auto_reply})
            if not (z_res.get("ok") or z_res.get("error") == 0) and ADMIN_TG_ID:
                send_telegram_message(
                    ADMIN_TG_ID,
                    f"⚠️ <b>Lỗi gửi trả lời sang Zalo:</b>\n<code>{json.dumps(z_res, ensure_ascii=False)}</code>"
                )
            elif z_cmd not in ("/thoitiet", "/thoitiethientai", "/tintuc"):
                # Tự động xóa cả tin nhắn người dùng và tin nhắn phản hồi của bot sau AUTO_DELETE_SECONDS
                if zalo_msg_id:
                    schedule_delete_zalo_message(sender_id, zalo_msg_id)
                bot_msg_id = z_res.get("result", {}).get("message_id") or z_res.get("message_id")
                if bot_msg_id:
                    schedule_delete_zalo_message(sender_id, str(bot_msg_id))

    if ADMIN_TG_ID and msg_text:
        forward_text = (
            f"💬 <b>TIN NHẮN MỚI TỪ ZALO</b>\n"
            f"👤 Người gửi: <b>{sender_name}</b> (<code>{sender_id}</code>)\n"
            f"📝 Nội dung: {msg_text}\n\n"
            f"<i>Trả lời nhanh bằng:</i> <code>/zalo {sender_id} | nội dung</code>"
        )
        send_telegram_message(ADMIN_TG_ID, forward_text)

    return jsonify({"ok": True})


@app.route("/api/broadcast", methods=["POST"])
def broadcast_dual():
    """
    API trả về 2 đường song song (1 đường về Telegram, 1 đường về Zalo) giống hệt nhau.
    Body JSON: {"message": "...", "photo_url": "...", "tg_chat_id": "...", "zalo_chat_id": "..."}
    """
    body = request.get_json(silent=True) or {}
    message = (body.get("message") or "").strip()
    photo_url = (body.get("photo_url") or "").strip()
    tg_chat_id = str(body.get("tg_chat_id") or ADMIN_TG_ID).strip()
    zalo_chat_id = resolve_zalo_target(body.get("zalo_chat_id") or DEFAULT_ZALO_CHAT_ID)

    if not message and not photo_url:
        return jsonify({"ok": False, "error": "Thiếu message hoặc photo_url"}), 400

    tg_res = send_telegram_message(tg_chat_id, message) if tg_chat_id else {"ok": False, "error": "No tg_chat_id"}
    if photo_url:
        zalo_res = send_zalo_api("sendPhoto", {"chat_id": zalo_chat_id, "photo": photo_url, "caption": message})
    else:
        zalo_res = send_zalo_api("sendMessage", {"chat_id": zalo_chat_id, "text": message})

    return jsonify({
        "ok": True,
        "telegram": tg_res,
        "zalo": zalo_res
    })


last_tg_pin_id = None


def job_dual_weather():
    """Gửi đồng thời thời tiết mỗi 1 tiếng tới cả Telegram (kèm ghim) và Zalo giống hệt nhau."""
    global last_tg_pin_id
    msg = get_quick_weather_text()
    if ADMIN_TG_ID and TELEGRAM_BOT_TOKEN:
        if last_tg_pin_id:
            try:
                requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/unpinChatMessage",
                              json={"chat_id": ADMIN_TG_ID, "message_id": last_tg_pin_id}, timeout=5)
            except Exception:
                pass
        tg_res = send_telegram_message(ADMIN_TG_ID, msg, parse_mode="HTML")
        if tg_res.get("ok") and tg_res.get("result", {}).get("message_id"):
            new_id = tg_res["result"]["message_id"]
            try:
                requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/pinChatMessage",
                              json={"chat_id": ADMIN_TG_ID, "message_id": new_id, "disable_notification": True}, timeout=5)
                last_tg_pin_id = new_id
            except Exception:
                pass
    if DEFAULT_ZALO_CHAT_ID:
        send_zalo_api("sendMessage", {"chat_id": DEFAULT_ZALO_CHAT_ID, "text": msg})


def job_dual_news():
    """Gửi đồng thời 5 tin tức mới nhất mỗi 30 phút tới cả Telegram và Zalo giống hệt nhau."""
    msg = get_quick_news_text()
    if ADMIN_TG_ID:
        send_telegram_message(ADMIN_TG_ID, msg, parse_mode="HTML")
    if DEFAULT_ZALO_CHAT_ID:
        send_zalo_news_cards(DEFAULT_ZALO_CHAT_ID)


known_calendar_events = {}
reminded_calendar_events = set()


def job_oauth_calendar_watcher():
    """Quét mỗi 5 phút: báo ngay nếu người dùng mới thêm sự kiện, và nhắc trước 1-2 tiếng."""
    import datetime
    now_vn = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    tokens = load_user_tokens()
    for zalo_id in list(tokens.keys()):
        logged_in, events = get_user_month_events(zalo_id)
        if not logged_in:
            continue
        first_run = zalo_id not in known_calendar_events
        if first_run:
            known_calendar_events[zalo_id] = {ev.get("id") for ev in events if ev.get("id")}
        else:
            seen = known_calendar_events[zalo_id]
            new_events = [ev for ev in events if ev.get("id") and ev.get("id") not in seen]
            for ev in new_events:
                seen.add(ev["id"])
                msg = "🆕 BẠN VỪA THÊM LỊCH MỚI:\n" + format_month_events_zalo([ev]).replace("📅 LỊCH SỰ KIỆN TRONG THÁNG:\n", "")
                send_zalo_api("sendMessage", {"chat_id": zalo_id, "text": msg})

        # Nhắc tự động trước 1 - 2 tiếng
        for ev in events:
            ev_id = ev.get("id")
            start_str = ev.get("start", {}).get("dateTime")
            if not ev_id or not start_str or ev_id in reminded_calendar_events:
                continue
            try:
                ev_dt = datetime.datetime.fromisoformat(start_str)
                diff_sec = (ev_dt - now_vn).total_seconds()
                if 1800 <= diff_sec <= 7200:  # Trước 30 phút đến 2 tiếng
                    reminded_calendar_events.add(ev_id)
                    msg = "⏰ NHẮC LỊCH SẮP DIỄN RA (TRƯỚC 1-2 TIẾNG):\n" + format_month_events_zalo([ev]).replace("📅 LỊCH SỰ KIỆN TRONG THÁNG:\n", "")
                    send_zalo_api("sendMessage", {"chat_id": zalo_id, "text": msg})
                    if ADMIN_TG_ID:
                        send_telegram_message(ADMIN_TG_ID, msg, parse_mode="HTML")
            except Exception:
                pass


def job_calendar_reminder():
    """Nhắc lịch tự động lúc 08:00 sáng cho các sự kiện diễn ra vào ngày mai (trước 1 ngày)."""
    import datetime
    tomorrow = (datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))) + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    events = get_upcoming_calendar_events(days=2)
    tomorrow_events = [
        ev for ev in events
        if (ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date") or "").startswith(tomorrow)
    ]
    if not tomorrow_events:
        return
    msg = format_calendar_text(tomorrow_events, f"⏰ NHẮC LỊCH SỰ KIỆN NGÀY MAI ({tomorrow})")
    if ADMIN_TG_ID:
        send_telegram_message(ADMIN_TG_ID, msg, parse_mode="HTML")
    if DEFAULT_ZALO_CHAT_ID:
        send_zalo_api("sendMessage", {"chat_id": DEFAULT_ZALO_CHAT_ID, "text": msg})


if __name__ == "__main__":
    scheduler = BackgroundScheduler(timezone="Asia/Ho_Chi_Minh")
    scheduler.add_job(func=job_dual_weather, trigger="cron", minute=0)
    scheduler.add_job(func=job_dual_news, trigger="cron", minute="*/30")
    scheduler.add_job(func=job_calendar_reminder, trigger="cron", hour=8, minute=0)
    scheduler.add_job(func=job_oauth_calendar_watcher, trigger="interval", seconds=30)
    scheduler.start()
    logger.info("Đã bật lịch tự động 2 kênh: Thời tiết (1h/lần) & Tin tức (30p/lần).")

    if os.environ.get("ENABLE_TG_POLLING", "false").lower() == "true":
        threading.Thread(target=telegram_polling_loop, daemon=True).start()
    else:
        logger.info("Tắt Telegram Polling trên Bridge (ENABLE_TG_POLLING=false) để tránh 409 Conflict với bot chính.")
    logger.info(f"Khởi chạy Zalo-Telegram Bridge trên cổng {PORT}...")
    app.run(host="0.0.0.0", port=PORT, debug=False)
