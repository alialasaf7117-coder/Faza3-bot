import math
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote
import requests

BOT_TOKEN = os.environ.get("BOT_TOKEN", "ضع_توكن_البوت_هنا")
GROUP_CHAT_ID = int(os.environ.get("GROUP_CHAT_ID", "-1005714532889"))
PORT = int(os.environ.get("PORT", "10000"))

# مركز النطاق الجغرافي ونصف القطر بالمتر (10 كم = 10000 م)
CENTER_LAT = 17.6458579
CENTER_LNG = 44.5116894
MAX_RADIUS_METERS = 10000

# تفعيل فحص النطاق الجغرافي
ENFORCE_RADIUS = True

# الحد الأقصى لإلغاء الطلبات للمندوب خلال الأسبوع (7 أيام)
MAX_WEEKLY_CANCELS = 5
WEEK_SECONDS = 7 * 24 * 60 * 60

API_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"

# حالات المستخدمين والطلبات وسجل إلغاءات المناديب
USER_STATES = {}
USER_DRAFTS = {}
ORDERS = {}
ORDER_COUNTER = 100
COURIER_CANCEL_HISTORY = {}


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format, *args):
        return


def start_health_server():
    server = HTTPServer(("0.0.0.0", PORT), HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()


def tg_request(method, payload):
    try:
        resp = requests.post(f"{API_URL}/{method}", json=payload, timeout=20)
        data = resp.json()
        if not data.get("ok"):
            print(f"[TG ERROR] {method}: {data}")
        return data
    except Exception as e:
        print(f"[REQUEST ERROR] {method}: {e}")
        return {"ok": False}


def haversine_meters(lat1, lon1, lat2, lon2):
    r = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def normalize_digits(text):
    arabic_map = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
    return text.translate(arabic_map).strip()


def is_valid_phone(phone_text):
    cleaned = re.sub(r"[\s\-\+\(\)]", "", normalize_digits(phone_text))
    return cleaned.isdigit() and 7 <= len(cleaned) <= 15


def format_price(price_raw):
    cleaned = normalize_digits(price_raw)
    if not cleaned:
        return None
    if not re.search(r"[0-9]", cleaned):
        return None
    return cleaned


def extract_coords_from_text(text):
    match = re.search(r"(-?\d{1,2}\.\d+)\s*[,/@?=&+]\s*(-?\d{1,3}\.\d+)", text)
    if match:
        lat = float(match.group(1))
        lng = float(match.group(2))
        if -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0:
            return lat, lng
    return None


def get_recent_cancels(courier_id, now=None):
    if now is None:
        now = time.time()
    timestamps = COURIER_CANCEL_HISTORY.get(courier_id, [])
    recent = [ts for ts in timestamps if now - ts < WEEK_SECONDS]
    COURIER_CANCEL_HISTORY[courier_id] = recent
    return recent


def main_menu_keyboard():
    return {
        "keyboard": [[{"text": "طلب جديد"}]],
        "resize_keyboard": True,
    }


def remove_keyboard():
    return {"remove_keyboard": True}


def campus_area_keyboard():
    return {
        "keyboard": [
            [{"text": "داخل الحرم الجامعي"}],
            [{"text": "خارج الحرم الجامعي (حي الجامعة)"}],
        ],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def courier_active_keyboard(order_id):
    return {
        "inline_keyboard": [
            [{"text": "✔️ تم التسليم", "callback_data": f"deliver:{order_id}"}],
            [{"text": "❌ إلغاء الطلب", "callback_data": f"cancel_order:{order_id}"}],
        ]
    }


def customer_receive_keyboard(order_id):
    return {
        "inline_keyboard": [
            [{"text": "✔️ تم الاستلام", "callback_data": f"cust_recv:{order_id}"}]
        ]
    }


def send_message(chat_id, text, reply_markup=None, parse_mode=None):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    if parse_mode:
        payload["parse_mode"] = parse_mode
    return tg_request("sendMessage", payload)


def edit_message(chat_id, message_id, text, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return tg_request("editMessageText", payload)


def answer_callback(callback_id, text="", show_alert=False):
    return tg_request(
        "answerCallbackQuery",
        {
            "callback_query_id": callback_id,
            "text": text,
            "show_alert": show_alert,
        },
    )


def handle_start(chat_id):
    USER_STATES[chat_id] = "IDLE"
    USER_DRAFTS.pop(chat_id, None)
    send_message(
        chat_id,
        "حياك الله في بوت فزّاع 👋\nاضغط على (طلب جديد) للبدء.",
        reply_markup=main_menu_keyboard(),
    )


def start_new_order(chat_id):
    USER_STATES[chat_id] = "WAITING_ITEMS"
    USER_DRAFTS[chat_id] = {}
    send_message(
        chat_id,
        "حياك الله اكتب لنا طلباتك لاهنت مع ذكر اسم المحل",
        reply_markup=remove_keyboard(),
    )


def handle_location_step(chat_id, message):
    loc = message.get("location")
    text = (message.get("text") or "").strip()

    location_link = None
    coords = None

    if loc and "latitude" in loc and "longitude" in loc:
        lat = float(loc["latitude"])
        lng = float(loc["longitude"])
        coords = (lat, lng)
        location_link = f"https://www.google.com/maps?q={lat},{lng}"
    elif text:
        url_match = re.search(r"(https?://\S+)", text)
        coords = extract_coords_from_text(text)
        if url_match:
            location_link = url_match.group(1)
        elif coords:
            location_link = f"https://www.google.com/maps?q={coords[0]},{coords[1]}"
        else:
            location_link = f"https://www.google.com/maps/search/?api=1&query={quote(text)}"

    if not location_link:
        send_message(
            chat_id,
            "الرجاء فتح الموقع وإرساله يدويًا (دبوس موقع أو رابط قوقل ماب) لاهنت.",
        )
        return

    if ENFORCE_RADIUS and coords:
        dist = haversine_meters(CENTER_LAT, CENTER_LNG, coords[0], coords[1])
        if dist > MAX_RADIUS_METERS:
            send_message(
                chat_id,
                f"عذرا انت خارج النطاق (المسافة التقريبية {int(dist)}م والحد المسموح {MAX_RADIUS_METERS}م).",
            )
            return

    USER_DRAFTS.setdefault(chat_id, {})["location_link"] = location_link
    USER_STATES[chat_id] = "WAITING_PHONE"
    send_message(chat_id, "رقمك للتواصل", reply_markup=remove_keyboard())


def build_group_order_text(order):
    courier_line = ""
    if order.get("courier_name"):
        courier_line = f"\nالمندوب: {order['courier_name']}"

    confirmations_line = ""
    if order["status"] in ("جاري التوصيل", "تم الاستلام"):
        c_mark = "✅" if order.get("courier_delivered") else "⏳"
        u_mark = "✅" if order.get("customer_received") else "⏳"
        confirmations_line = f"\nتأكيد المندوب: {c_mark} | تأكيد المستهلك: {u_mark}"

    status_line = f"\nالحالة: {order['status']}"
    # لا يتم عرض الموقع أو رقم الجوال في رسالة المجموعة العامة حفاظًا على الخصوصية
    return (
        f"📦 طلب جديد #{order['id']}\n"
        f"━━━━━━━━━━━━━━\n"
        f"المنطقة:\n{order['area']}\n\n"
        f"الطلبات والمحل:\n{order['items']}\n\n"
        f"السعر:\n{order['price']}"
        f"{courier_line}"
        f"{confirmations_line}"
        f"{status_line}"
    )


def build_group_keyboard(order):
    if order["status"] == "بانتظار مندوب":
        return {
            "inline_keyboard": [
                [{"text": "✅ قبول الطلب", "callback_data": f"accept:{order['id']}"}]
            ]
        }
    return {"inline_keyboard": []}


def build_courier_private_text(order):
    return (
        f"📋 بيانات المستهلك للطلب #{order['id']}\n"
        f"━━━━━━━━━━━━━━\n"
        f"المنطقة: {order['area']}\n"
        f"الطلبات والمحل: {order['items']}\n"
        f"السعر: {order['price']}\n"
        f"رقم التواصل: {order['phone']}\n"
        f"الموقع: {order['location_link']}"
    )


def sync_order_completion(order):
    if order.get("courier_delivered") and order.get("customer_received"):
        if order["status"] != "تم الاستلام":
            order["status"] = "تم الاستلام"
            send_message(
                order["customer_chat_id"],
                f"تم الاستلام لطلبك #{order['id']}، شكرًا لتعاملك معنا.",
                reply_markup=main_menu_keyboard(),
            )
            if order.get("courier_user_id"):
                send_message(
                    order["courier_user_id"],
                    f"تم تأكيد استلام الطلب #{order['id']} وإتمامه بنجاح.",
                )

    if order.get("group_message_id"):
        edit_message(
            GROUP_CHAT_ID,
            order["group_message_id"],
            build_group_order_text(order),
            reply_markup=build_group_keyboard(order),
        )


def find_active_delivery_for_customer(chat_id):
    for order in reversed(list(ORDERS.values())):
        if (
            order["customer_chat_id"] == chat_id
            and order["status"] == "جاري التوصيل"
            and not order.get("customer_received")
        ):
            return order
    return None


def finalize_order(chat_id, user, price_clean):
    global ORDER_COUNTER
    draft = USER_DRAFTS.get(chat_id, {})

    ORDER_COUNTER += 1
    order_id = str(ORDER_COUNTER)

    customer_name = user.get("first_name") or "مستهلك"
    if user.get("username"):
        customer_name = f"{customer_name} (@{user['username']})"

    order = {
        "id": order_id,
        "customer_chat_id": chat_id,
        "customer_name": customer_name,
        "area": draft.get("area", ""),
        "items": draft.get("items", ""),
        "price": price_clean,
        "location_link": draft.get("location_link", ""),
        "phone": draft.get("phone", ""),
        "status": "بانتظار مندوب",
        "courier_name": None,
        "courier_user_id": None,
        "courier_delivered": False,
        "customer_received": False,
        "group_message_id": None,
    }

    ORDERS[order_id] = order
    USER_STATES[chat_id] = "IDLE"
    USER_DRAFTS.pop(chat_id, None)

    sent = tg_request(
        "sendMessage",
        {
            "chat_id": GROUP_CHAT_ID,
            "text": build_group_order_text(order),
            "reply_markup": build_group_keyboard(order),
            "disable_web_page_preview": False,
        },
    )

    if sent.get("ok") and sent.get("result"):
        order["group_message_id"] = sent["result"].get("message_id")

    send_message(
        chat_id,
        f"تم تسجيل طلبك #{order_id}، بيتواصل معك المندوب .. شكرا لك",
        reply_markup=main_menu_keyboard(),
    )


def handle_message(message):
    if message.get("chat", {}).get("type") != "private":
        return

    chat_id = message["chat"]["id"]
    user = message.get("from", {})
    text = (message.get("text") or "").strip()

    if text == "/start":
        handle_start(chat_id)
        return

    if text == "طلب جديد":
        start_new_order(chat_id)
        return

    state = USER_STATES.get(chat_id, "IDLE")

    if state == "WAITING_ITEMS":
        if not text:
            send_message(chat_id, "حياك الله اكتب لنا طلباتك لاهنت مع ذكر اسم المحل")
            return
        USER_DRAFTS.setdefault(chat_id, {})["items"] = text
        USER_STATES[chat_id] = "WAITING_AREA"
        send_message(
            chat_id,
            "هل الطلب داخل الحرم الجامعي أو خارج الحرم الجامعي (حي الجامعة)؟",
            reply_markup=campus_area_keyboard(),
        )
        return

    if state == "WAITING_AREA":
        if text not in ("داخل الحرم الجامعي", "خارج الحرم الجامعي (حي الجامعة)"):
            send_message(
                chat_id,
                "اختر من الأزرار: داخل الحرم الجامعي أو خارج الحرم الجامعي (حي الجامعة)",
                reply_markup=campus_area_keyboard(),
            )
            return
        USER_DRAFTS.setdefault(chat_id, {})["area"] = text
        USER_STATES[chat_id] = "WAITING_LOCATION"
        send_message(
            chat_id,
            "افتح موقعك وأرسله يدويًا هنا (دبوس موقع أو رابط قوقل ماب) لاهنت",
            reply_markup=remove_keyboard(),
        )
        return

    if state == "WAITING_LOCATION":
        handle_location_step(chat_id, message)
        return

    if state == "WAITING_PHONE":
        if not text or not is_valid_phone(text):
            send_message(chat_id, "لطفًا أدخل رقم جوال صحيح للتواصل (بدون تخطي):")
            return
        USER_DRAFTS.setdefault(chat_id, {})["phone"] = normalize_digits(text)
        USER_STATES[chat_id] = "WAITING_PRICE"
        send_message(chat_id, "اكتب السعر لاهنت:", reply_markup=remove_keyboard())
        return

    if state == "WAITING_PRICE":
        price_clean = format_price(text)
        if not price_clean:
            send_message(chat_id, "لطفًا اكتب السعر بالأرقام (مثال: 25 أو ٢٥):")
            return
        finalize_order(chat_id, user, price_clean)
        return

    if text in ("تم الاستلام", "استلمت"):
        active_order = find_active_delivery_for_customer(chat_id)
        if active_order:
            active_order["customer_received"] = True
            sync_order_completion(active_order)
            if active_order["status"] != "تم الاستلام":
                send_message(
                    chat_id,
                    f"تم تسجيل تأكيد استلامك للطلب #{active_order['id']}، وبانتظار تأكيد التسليم من المندوب ليظهر في المجموعة.",
                )
            return

    send_message(
        chat_id,
        "اضغط على (طلب جديد) للبدء.",
        reply_markup=main_menu_keyboard(),
    )


def handle_callback(callback):
    cb_id = callback.get("id")
    data = callback.get("data") or ""
    from_user = callback.get("from", {})
    msg = callback.get("message", {})
    group_chat_id = msg.get("chat", {}).get("id")
    group_msg_id = msg.get("message_id")
    dm_chat_id = msg.get("chat", {}).get("id")
    dm_msg_id = msg.get("message_id")

    if ":" not in data:
        answer_callback(cb_id)
        return

    action, order_id = data.split(":", 1)
    order = ORDERS.get(order_id)
    if not order:
        answer_callback(cb_id, "الطلب غير متوفر", show_alert=True)
        return

    courier_name = from_user.get("first_name") or "مندوب"
    if from_user.get("username"):
        courier_name = f"{courier_name} (@{from_user['username']})"

    if action == "accept":
        if order["status"] != "بانتظار مندوب":
            answer_callback(cb_id, "تم قبول هذا الطلب مسبقًا", show_alert=True)
            return

        courier_id = from_user.get("id")
        order["status"] = "جاري التوصيل"
        order["courier_name"] = courier_name
        order["courier_user_id"] = courier_id
        order["courier_delivered"] = False
        order["customer_received"] = False

        edit_message(
            group_chat_id,
            group_msg_id,
            build_group_order_text(order),
            reply_markup=build_group_keyboard(order),
        )

        if courier_id:
            sent_dm = send_message(
                courier_id,
                build_courier_private_text(order),
                reply_markup=courier_active_keyboard(order_id),
            )
            if not sent_dm.get("ok"):
                send_message(
                    group_chat_id,
                    f"⚠️ {courier_name} لطفًا ابدأ محادثة خاصة مع البوت أولًا ليصلك رقم المستهلك وموقعه وأزرار التحكم.",
                )

        send_message(
            order["customer_chat_id"],
            f"تم قبول طلبك #{order_id} بواسطة المندوب {courier_name} وجاري التوصيل.\nعند وصول الطلب، أرسل (تم الاستلام) أو اضغط الزر أدناه:",
            reply_markup=customer_receive_keyboard(order_id),
        )
        answer_callback(cb_id, "تم قبول الطلب وتم إرسال بيانات المستهلك لك في الخاص")
        return

    if action == "cancel_order":
        courier_id = from_user.get("id")
        if order["status"] != "جاري التوصيل":
            answer_callback(cb_id, "لا يمكن إلغاء هذا الطلب في حالته الحالية", show_alert=True)
            return

        if order.get("courier_user_id") != courier_id:
            answer_callback(cb_id, "فقط المندوب الذي قبل الطلب يمكنه إلغاؤه", show_alert=True)
            return

        recent_cancels = get_recent_cancels(courier_id)
        if len(recent_cancels) >= MAX_WEEKLY_CANCELS:
            answer_callback(
                cb_id,
                f"لقد بلغت الحد الأقصى للإلغاء ({MAX_WEEKLY_CANCELS} مرات في الأسبوع).",
                show_alert=True,
            )
            return

        recent_cancels.append(time.time())
        used_count = len(recent_cancels)
        remaining_count = MAX_WEEKLY_CANCELS - used_count

        order["status"] = "بانتظار مندوب"
        order["courier_name"] = None
        order["courier_user_id"] = None
        order["courier_delivered"] = False
        order["customer_received"] = False

        if order.get("group_message_id"):
            edit_message(
                GROUP_CHAT_ID,
                order["group_message_id"],
                build_group_order_text(order),
                reply_markup=build_group_keyboard(order),
            )

        if dm_chat_id and dm_msg_id:
            edit_message(
                dm_chat_id,
                dm_msg_id,
                f"❌ تم إلغاء الطلب #{order_id} من قبلك.\nعدد الإلغاءات هذا الأسبوع: {used_count} من {MAX_WEEKLY_CANCELS} (المتبقي: {remaining_count}).",
                reply_markup={"inline_keyboard": []},
            )

        send_message(
            order["customer_chat_id"],
            f"قام المندوب بإلغاء الطلب #{order_id}، وجارٍ البحث عن مندوب آخر.",
        )
        answer_callback(
            cb_id,
            f"تم إلغاء الطلب (المتبقي لك هذا الأسبوع: {remaining_count})",
            show_alert=True,
        )
        return

    if action == "deliver":
        if order["status"] == "تم الاستلام":
            answer_callback(cb_id, "تم تأكيد الاستلام مسبقًا", show_alert=True)
            return

        order["courier_delivered"] = True
        sync_order_completion(order)

        if order["status"] == "تم الاستلام":
            answer_callback(cb_id, "تم تأكيد التسليم واكتمال الطلب")
        else:
            answer_callback(
                cb_id,
                "تم تسجيل تسليمك، ولن يظهر «تم الاستلام» في الجروب حتى يؤكد المستهلك الاستلام أيضًا",
                show_alert=True,
            )
        return

    if action == "cust_recv":
        if order["status"] == "تم الاستلام":
            answer_callback(cb_id, "تم تأكيد الاستلام مسبقًا")
            return

        order["customer_received"] = True
        sync_order_completion(order)
        if order["status"] == "تم الاستلام":
            answer_callback(cb_id, "تم تأكيد الاستلام للطلب واكتماله")
        else:
            answer_callback(
                cb_id,
                "تم تسجيل تأكيدك، وبانتظار تأكيد التسليم من المندوب",
                show_alert=True,
            )
        return

    answer_callback(cb_id)


def poll_updates():
    offset = None
    while True:
        params = {"timeout": 30, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            params["offset"] = offset
        try:
            resp = requests.get(f"{API_URL}/getUpdates", params=params, timeout=40)
            data = resp.json()
            if data.get("ok"):
                for upd in data.get("result", []):
                    offset = upd["update_id"] + 1
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
        except Exception as e:
            print(f"[POLL ERROR] {e}")
            time.sleep(3)


if __name__ == "__main__":
    start_health_server()
    poll_updates()
