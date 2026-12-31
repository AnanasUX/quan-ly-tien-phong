# Zalo <-> Telegram Bot Bridge

Hệ thống cầu nối 2 chiều độc lập giữa **Telegram Bot** và **Zalo Bot**, hỗ trợ:
- Gửi văn bản (`sendMessage`), ảnh (`sendPhoto`), và file (`sendFile`) từ Telegram sang Zalo.
- Nhận tin nhắn từ Zalo qua Webhook (`POST /zalo-webhook`) và chuyển tiếp về Telegram Admin.
- API phát song song 2 kênh (`POST /api/broadcast`) trả về đồng thời cả Telegram và Zalo.
- Quản lý danh bạ ánh xạ `tên -> zalo_chat_id` trong `contacts.json`.

## 1. Cấu trúc thư mục
```
zalo-telegram-bridge/
├── main.py             # Mã nguồn chính (Flask Webhook + Telegram Polling + Dual Broadcast API)
├── requirements.txt    # Thư viện Python cần thiết
├── .env.example        # Mẫu biến môi trường
├── .gitignore          # Chặn .env, contacts.json, logs
├── contacts.json       # (Tự tạo khi thêm danh bạ)
└── README.md           # Hướng dẫn sử dụng
```

## 2. Cài đặt & Chạy thử trên máy (Local)
1. Cài đặt thư viện:
   ```bash
   pip install -r requirements.txt
   ```
2. Tạo file `.env` từ `.env.example` và điền `TELEGRAM_BOT_TOKEN`, `ZALO_BOT_TOKEN`, `ADMIN_TG_ID`.
3. Chạy hệ thống:
   ```bash
   python main.py
   ```
   Server mặc định chạy tại `http://127.0.0.1:5050` (tránh trùng cổng `10000` của bot cũ).

## 3. Các lệnh trên Telegram
- `/add_zalo <tên> <zalo_chat_id>` : Lưu danh bạ nhanh.
- `/list_zalo` : Xem danh bạ đã lưu.
- `/zalo <nội dung>` : Gửi tin nhắn tới `DEFAULT_ZALO_CHAT_ID`.
- `/zalo <tên_hoặc_id> | <nội dung>` : Gửi tới người/nhóm chỉ định.
- Gửi **Ảnh / File** kèm caption `/zalo <tên_hoặc_id> | <chú thích>` để gửi ảnh/file sang Zalo.

## 4. Cấu hình Webhook (Zalo -> Telegram)
- Khi deploy lên Render / VPS (hoặc dùng `ngrok http 5050` khi test local), cấu hình URL Webhook trên Zalo Platforms trỏ về:
  `https://<your-domain>/zalo-webhook`
