#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Script khôi phục và dọn sạch thông tin mô tả rác (Spam Description) của Telegram Bot
Cách dùng:
  python clear_bot_spam_description.py <TELEGRAM_BOT_TOKEN>
Hoặc đặt biến môi trường:
  set TELEGRAM_BOT_TOKEN=your_token
  python clear_bot_spam_description.py
"""

import sys
import os
import requests

def reset_bot_profile(token: str):
    if not token:
        print("❌ Lỗi: Chưa cung cấp TELEGRAM_BOT_TOKEN!")
        print("Cách chạy: python clear_bot_spam_description.py <TOKEN_CỦA_BẠN>")
        return False

    base_url = f"https://api.telegram.org/bot{token}"

    # 1. Kiểm tra tính hợp lệ của token
    print(">>> [1/4] Kiểm tra thông tin Bot...")
    try:
        r = requests.get(f"{base_url}/getMe", timeout=10)
        data = r.json()
        if not data.get("ok"):
            print(f"❌ Token không hợp lệ hoặc đã bị thu hồi: {data.get('description')}")
            return False
        bot_info = data.get("result", {})
        print(f"    ✓ Đã kết nối thành công: @{bot_info.get('username')} ({bot_info.get('first_name')})")
    except Exception as e:
        print(f"❌ Không thể kết nối tới Telegram API: {e}")
        return False

    # 2. Đặt lại Description chuẩn (Màn hình 'What can this bot do?')
    official_desc = (
        "Hệ thống AnX — Quản lý tiền phòng, tính hóa đơn điện nước tự động, "
        "cập nhật tin tức và dự báo thời tiết thời gian thực."
    )
    print("\n>>> [2/4] Đang dọn sạch và cập nhật Mô tả bot (Description)...")
    try:
        r = requests.post(f"{base_url}/setMyDescription", json={"description": official_desc}, timeout=10)
        res = r.json()
        if res.get("ok"):
            print("    ✓ Đã xóa sạch nội dung tiếng Nga rác và đặt lại Description tiếng Việt chuẩn!")
        else:
            print(f"    ⚠️ Lỗi khi setMyDescription: {res.get('description')}")
    except Exception as e:
        print(f"    ❌ Lỗi kết nối setMyDescription: {e}")

    # 3. Đặt lại Short Description
    official_short_desc = "Bot Quản lý AnX — Tiền phòng, điện nước & tin tức"
    print("\n>>> [3/4] Đang cập nhật Mô tả ngắn (Short Description)...")
    try:
        r = requests.post(f"{base_url}/setMyShortDescription", json={"short_description": official_short_desc}, timeout=10)
        res = r.json()
        if res.get("ok"):
            print("    ✓ Đã cập nhật Short Description thành công!")
        else:
            print(f"    ⚠️ Lỗi khi setMyShortDescription: {res.get('description')}")
    except Exception as e:
        print(f"    ❌ Lỗi kết nối setMyShortDescription: {e}")

    # 4. Kiểm tra lại thông tin sau khi cập nhật
    print("\n>>> [4/4] Xác minh thông tin mô tả mới trên máy chủ Telegram...")
    try:
        r = requests.get(f"{base_url}/getMyDescription", timeout=10)
        desc_res = r.json().get("result", {}).get("description", "")
        print(f"    Nội dung hiện tại:\n    \"{desc_res}\"")
        print("\n✅ HOÀN TẤT: Bot đã được xóa sạch thông tin spam và khôi phục giao diện chuyên nghiệp!")
        return True
    except Exception as e:
        print(f"    ⚠️ Không thể truy vấn lại getMyDescription: {e}")
        return False

if __name__ == "__main__":
    token = ""
    if len(sys.argv) > 1:
        token = sys.argv[1].strip()
    else:
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

    if not token:
        token = input("Nhập TELEGRAM_BOT_TOKEN của bạn để dọn sạch spam: ").strip()

    reset_bot_profile(token)
