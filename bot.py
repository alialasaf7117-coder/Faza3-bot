import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests

BOT_TOKEN = os.environ.get("BOT_TOKEN", "ضع_توكن_البوت_هنا")
GROUP_CHAT_ID = -1005714532889

# مركز النطاق الجغرافي (الحرم الجامعي وحي الجامعة - نجران) ونصف القطر بالمتر
CENTER_LAT = 17.6458579
CENTER_LNG = 44.5116894
MAX_RADIUS_METERS = 3500

API_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"
USER_STATES = {}
USER_DRAFTS = {}
ORDERS = {}


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Faza3 bot is running")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = int(os.environ.get("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


def tg_request(method, payload):
    url = f"{API_URL}/{method}"
    resp = requests.post(url, json=payload, timeout=20)
    try:
        return resp.json()
    except Exception:
        return {}


def send_msg(chat_id, text, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "Markdown",
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return tg_request("sendMessage", payload)


def edit_msg(chat_id, message_id, text, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "Markdown",
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return tg_request("editMessageText", payload)


def answer_cb(cb_id, text, show_alert=False):
    return tg_request(
        "answerCallbackQuery",
        {
            "callback_query_id": cb_id,
            "text": text,
            "show_alert": show_alert,
        },
    )


def distance_meters(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    if chat_id == GROUP_CHAT_ID:
        return

    text = (msg.get("text") or "").strip()
    state = USER_STATES.get(chat_id, "IDLE")
    draft = USER_DRAFTS.get(chat_id, {})

    if text in ["/start", "إلغاء", "/cancel"]:
        USER_STATES[chat_id] = "IDLE"
        USER_DRAFTS.pop(chat_id, None)
        send_msg(
            chat_id,
            "يا هلا والله! معك *فزّاع*، موجود لخدمتك داخل *جامعة نجران* و*حي الجامعة*.\n"
            "اضغط *📦 طلب جديد* لبدء طلبك.",
            {"keyboard": [[{"text": "📦 طلب جديد"}]], "resize_keyboard": True},
        )
        return

    if text in ["📦 طلب جديد", "طلب", "طلب جديد"]:
        USER_STATES[chat_id] = "WAIT_ITEM"
        USER_DRAFTS[chat_id] = {}
        send_msg(
            chat_id,
            "أبشر يا الذيب! وش طلبك أو مشوارك بالضبط؟",
            {"keyboard": [[{"text": "إلغاء"}]], "resize_keyboard": True},
        )
        return

    if state == "WAIT_ITEM":
        if not text:
            send_msg(chat_id, "اكتب اسم الطلب أو المشوار نصيًا لاهنت.")
            return
        draft["item"] = text
        USER_DRAFTS[chat_id] = draft
        USER_STATES[chat_id] = "WAIT_ZONE"
        send_msg(
            chat_id,
            f"تمام، سجلنا الطلب: *{draft['item']}*\nاختر النطاق المطلوب:",
            {
                "keyboard": [
                    [{"text": "🏫 الحرم الجامعي"}, {"text": "🏘️ حي الجامعة"}],
                    [{"text": "إلغاء"}],
                ],
                "resize_keyboard": True,
            },
        )
        return

    if state == "WAIT_ZONE":
        if text not in ["🏫 الحرم الجامعي", "🏘️ حي الجامعة"]:
            send_msg(chat_id, "اختر *🏫 الحرم الجامعي* أو *🏘️ حي الجامعة* من الأزرار.")
            return
        draft["zone"] = text.split(" ", 1)[1]
        USER_DRAFTS[chat_id] = draft
        USER_STATES[chat_id] = "WAIT_LOCATION"
        send_msg(
            chat_id,
            "أرسل موقعك الحالي عبر زر *📍 إرسال موقعي الحالي* للتحقق من النطاق:",
            {
                "keyboard": [
                    [{"text": "📍 إرسال موقعي الحالي", "request_location": True}],
                    [{"text": "إلغاء"}],
                ],
                "resize_keyboard": True,
            },
        )
        return

    if state == "WAIT_LOCATION":
        loc = msg.get("location")
        if not loc:
            send_msg(
                chat_id,
                "اضغط زر *📍 إرسال موقعي الحالي* بالأسفل لإرسال موقعك.",
                {
                    "keyboard": [
                        [{"text": "📍 إرسال موقعي الحالي", "request_location": True}],
                        [{"text": "إلغاء"}],
                    ],
                    "resize_keyboard": True,
                },
            )
            return

        lat = loc["latitude"]
        lng = loc["longitude"]
        if distance_meters(CENTER_LAT, CENTER_LNG, lat, lng) > MAX_RADIUS_METERS:
            USER_STATES[chat_id] = "IDLE"
            USER_DRAFTS.pop(chat_id, None)
            send_msg(
                chat_id,
                "عذرًا، موقعك خارج النطاق المعتمد لخدمة *فزّاع* (الحرم الجامعي وحي الجامعة).",
                {"keyboard": [[{"text": "📦 طلب جديد"}]], "resize_keyboard": True},
            )
            return

        draft["lat"] = lat
        draft["lng"] = lng
        draft["location_url"] = f"https://maps.google.com/?q={lat},{lng}"
        USER_DRAFTS[chat_id] = draft
        USER_STATES[chat_id] = "WAIT_PHONE"
        send_msg(
            chat_id,
            "تم التحقق من الموقع ✅\nأرسل رقم جوالك للتواصل أو اكتب *تخطي*:",
            {"keyboard": [[{"text": "تخطي"}], [{"text": "إلغاء"}]], "resize_keyboard": True},
        )
        return

    if state == "WAIT_PHONE":
        draft["phone"] = "-" if (not text or text == "تخطي") else text
        USER_STATES[chat_id] = "IDLE"
        USER_DRAFTS.pop(chat_id, None)
        dispatch_order(chat_id, draft)
        return

    send_msg(
        chat_id,
        "حياك الله! اضغط *📦 طلب جديد* لبدء طلبك مع *فزّاع*.",
        {"keyboard": [[{"text": "📦 طلب جديد"}]], "resize_keyboard": True},
    )


def dispatch_order(customer_chat_id, draft):
    order_id = f"FZ-{int(time.time()) % 1000000}"
    group_res = send_msg(
        GROUP_CHAT_ID,
        f"🆕 *طلب جديد — فزّاع*\n━━━━━━━━━━━━━━\n"
        f"• *رقم الطلب:* `{order_id}`\n"
        f"• *الطلب:* {draft['item']}\n"
        f"• *النطاق:* {draft['zone']}\n"
        f"• *الحالة:* متاح للقبول 🟢",
        {"inline_keyboard": [[{"text": "✅ قبول الطلب", "callback_data": f"ACCEPT:{order_id}"}]]},
    )
    group_msg_id = (group_res.get("result") or {}).get("message_id")
    ORDERS[order_id] = {
        "customer_chat_id": customer_chat_id,
        "item": draft["item"],
        "zone": draft["zone"],
        "location_url": draft["location_url"],
        "phone": draft["phone"],
        "status": "NEW",
        "driver_name": "",
        "group_msg_id": group_msg_id,
    }
    send_msg(
        customer_chat_id,
        f"تم إرسال طلبك بنجاح ✅\n• *رقم الطلب:* `{order_id}`\n• *الطلب:* {draft['item']}\n• *النطاق:* {draft['zone']}",
        {"keyboard": [[{"text": "📦 طلب جديد"}]], "resize_keyboard": True},
    )


def handle_callback(cb):
    data = cb.get("data", "")
    driver = cb.get("from", {})
    driver_id = driver.get("id")
    driver_name = " ".join(filter(None, [driver.get("first_name"), driver.get("last_name")])) or "موصل"

    if data.startswith("ACCEPT:"):
        order_id = data.split(":", 1)[1]
        order = ORDERS.get(order_id)
        if not order or order["status"] != "NEW":
            answer_cb(cb["id"], "الطلب غير متاح أو تم قبوله مسبقًا.", True)
            return

        order["status"] = "ACCEPTED"
        order["driver_name"] = driver_name

        if order.get("group_msg_id"):
            edit_msg(
                GROUP_CHAT_ID,
                order["group_msg_id"],
                f"🚚 *طلب قيد التوصيل — فزّاع*\n━━━━━━━━━━━━━━\n"
                f"• *رقم الطلب:* `{order_id}`\n"
                f"• *الطلب:* {order['item']}\n"
                f"• *النطاق:* {order['zone']}\n"
                f"• *الموصل:* {driver_name}\n"
                f"• *الحالة:* قيد التوصيل 🟡",
                {"inline_keyboard": [[{"text": "✔️ تم تسليم الطلب", "callback_data": f"DELIVERED:{order_id}"}]]},
            )

        dm = send_msg(
            driver_id,
            f"تم إسناد الطلب لك ✅\n• *رقم الطلب:* `{order_id}`\n• *الطلب:* {order['item']}\n"
            f"• *النطاق:* {order['zone']}\n• *الموقع:* {order['location_url']}\n• *الجوال:* {order['phone']}",
        )
        send_msg(
            order["customer_chat_id"],
            f"أبشر! تم قبول طلبك `{order_id}` بواسطة *{driver_name}* وهو في طريقه إليك 🚚",
        )
        answer_cb(cb["id"], "تم قبول الطلب." if dm.get("ok") else "افتح محادثة البوت واضغط /start لتصلك التفاصيل.", not dm.get("ok"))

    elif data.startswith("DELIVERED:"):
        order_id = data.split(":", 1)[1]
        order = ORDERS.get(order_id)
        if not order:
            answer_cb(cb["id"], "الطلب غير موجود.", True)
            return

        order["status"] = "DELIVERED"
        if order.get("group_msg_id"):
            edit_msg(
                GROUP_CHAT_ID,
                order["group_msg_id"],
                f"✅ *تم تسليم الطلب — فزّاع*\n━━━━━━━━━━━━━━\n"
                f"• *رقم الطلب:* `{order_id}`\n"
                f"• *الطلب:* {order['item']}\n"
                f"• *النطاق:* {order['zone']}\n"
                f"• *الموصل:* {order['driver_name'] or driver_name}\n"
                f"• *الحالة:* مكتمل ومسلّم ⚫",
            )
        send_msg(order["customer_chat_id"], f"تم تسليم طلبك `{order_id}` بنجاح ✅")
        answer_cb(cb["id"], "تم تحديث الحالة إلى مسلّم.", False)


def run_polling():
    offset = None
    while True:
        params = {"timeout": 25}
        if offset is not None:
            params["offset"] = offset
        try:
            resp = requests.get(f"{API_URL}/getUpdates", params=params, timeout=30).json()
            if resp.get("ok"):
                for upd in resp.get("result", []):
                    offset = upd["update_id"] + 1
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
        except Exception:
            time.sleep(3)


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    run_polling()
