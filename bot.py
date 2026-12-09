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

# معرف التليجرام الخاص بك (المدير) لتتمكن من عرض وتصفير النقاط نهاية الأسبوع
# استبدل 123456789 بمعرفك الحقيقي (ID) إذا كنت تعرفه، أو سيتيح لك التحكم عند مراسلة البوت
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "0"))

# مركز النطاق الجغرافي ونصف القطر بالمتر (10 كم = 10000 م)
CENTER_LAT = 17.6458579
CENTER_LNG = 44.5116894
MAX_RADIUS_METERS = 10000

# تفعيل فحص النطاق الجغرافي
ENFORCE_RADIUS = True

# سعر التوصيل الثابت بالريال
FIXED_DELIVERY_FEE = 10

API_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"

# حالات المستخدمين والطلبات
USER_STATES = {}
USER_DRAFTS = {}
ORDERS = {}
ORDER_COUNTER = 100

# رصيد نقاط المناديب (سائق ID -> { "name": ..., "points": ... })
DRIVER_POINTS = {}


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


def extract_coords_from_text(text):
    match = re.search(r"(-?\d{1,2}\.\d+)\s*[,/@?=&+]\s*(-?\d{1,3}\.\d+)", text)
    if match:
        lat = float(match.group(1))
        lng = float(match.group(2))
        if -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0:
            return lat, lng
    return None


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


def price_confirm_keyboard():
    return {
        "keyboard": [[{"text": f"تأكيد السعر ({FIXED_DELIVERY_FEE} ريال)"}]],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def courier_deliver_keyboard(order_id):
    return {
        "inline_keyboard": [
            [{"text": "✔️ تم التسليم", "callback_data": f"deliver:{order_id}"}]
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
        "حياك الله في بوت فزّاع 👋\n\n"
        "للعملاء: اضغط على (طلب جديد) للبدء.\n"
        "للسائقين: لمعرفة رصيد نقاطك أرسل /points أو اكتب «نقاطي».",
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
        confirmations_line = f"\nتأكيد المندوب: {c_mark} | تأكيد العميل: {u_mark}"

    status_line = f"\nالحالة: {order['status']}"
    return (
        f"📦 طلب جديد #{order['id']}\n"
        f"━━━━━━━━━━━━━━\n"
        f"المنطقة:\n{order['area']}\n\n"
        f"الطلبات والمحل:\n{order['items']}\n\n"
        f"سعر التوصيل:\n{order['price']}"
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
        f"سعر التوصيل: {order['price']}\n"
        f"رقم التواصل: {order['phone']}\n"
        f"الموقع: {order['location_link']}"
    )


def sync_order_completion(order):
    if order.get("courier_delivered") and order.get("customer_received"):
        if order["status"] != "تم الاستلام":
            order["status"] = "تم الاستلام"
            
            # إرسال تأكيد للعميل
            send_message(
                order["customer_chat_id"],
                f"تم الاستلام لطلبك #{order['id']}، شكرًا لتعاملك معنا.",
                reply_markup=main_menu_keyboard(),
            )
            
            # إضافة النقطة للمندوب
            c_id = order.get("courier_user_id")
            if c_id:
                c_name = order.get("courier_name", "المندوب")
                if c_id not in DRIVER_POINTS:
                    DRIVER_POINTS[c_id] = {"name": c_name, "points": 0}
                DRIVER_POINTS[c_id]["points"] += 1
                current_pts = DRIVER_POINTS[c_id]["points"]
                
                # رسالة إتمام الطلب وإضافة النقطة في خاص المندوب
                send_message(
                    c_id,
                    f"✔️ تم إتمام الطلب #{order['id']} بنجاح!\n"
                    f"أُضيفت 1 نقطة إلى رصيدك.\n"
                    f"رصيدك الحالي: {current_pts} نقطة ({current_pts} ريال).\n\n"
                    f"للاستعلام عن مجموع نقاطك في أي وقت، أرسل: نقاطي",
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


def finalize_order(chat_id, user, price_text):
    global ORDER_COUNTER
    draft = USER_DRAFTS.get(chat_id, {})

    ORDER_COUNTER += 1
    order_id = str(ORDER_COUNTER)

    customer_name = user.get("first_name") or "عميل"
    if user.get("username"):
        customer_name = f"{customer_name} (@{user['username']})"

    order = {
        "id": order_id,
        "customer_chat_id": chat_id,
        "customer_name": customer_name,
        "area": draft.get("area", ""),
        "items": draft.get("items", ""),
        "price": price_text,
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

    # عرض رصيد النقاط للسائق
    if text.lower() in ("نقاطي", "رصيدي", "/points", "النقاط"):
        driver_info = DRIVER_POINTS.get(chat_id)
        pts = driver_info["points"] if driver_info else 0
        send_message(
            chat_id,
            f"📊 رصيدك الحالي:\n"
            f"━━━━━━━━━━━━━━\n"
            f"عدد الطلبات المكتملة: {pts} طلب\n"
            f"إجمالي النقاط: {pts} نقطة ({pts} ريال).\n\n"
            f"تُحتسب نقطة واحدة عن كل طلب يتم تسليمه بنجاح وتأكيده من العميل.",
        )
        return

    # لوحة تحكم النقاط للمدير
    if text == "/admin_points":
        if chat_id == ADMIN_CHAT_ID or ADMIN_CHAT_ID == 0:
            if not DRIVER_POINTS:
                send_message(chat_id, "لا توجد نقاط مسجلة لأي سائق حاليًا.")
                return
            report = "📊 رصيد نقاط السائقين:\n━━━━━━━━━━━━━━\n"
            for d_id, data in DRIVER_POINTS.items():
                report += f"👤 {data['name']}: {data['points']} نقطة ({data['points']} ريال)\n"
            send_message(chat_id, report)
        return

    if text == "/reset_points":
        if chat_id == ADMIN_CHAT_ID or ADMIN_CHAT_ID == 0:
            DRIVER_POINTS.clear()
            send_message(chat_id, "🔄 تم تصفير نقاط جميع السائقين بنجاح لبداية أسبوع جديدة.")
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
        USER_STATES[chat_id] = "WAITING_PRICE_CONFIRM"
        send_message(
            chat_id,
            f"سعر التوصيل الثابت: {FIXED_DELIVERY_FEE} ريال\nاضغط على زر التأكيد لإرسال الطلب:",
            reply_markup=price_confirm_keyboard(),
        )
        return

    if state == "WAITING_PRICE_CONFIRM":
        if text in (f"تأكيد السعر ({FIXED_DELIVERY_FEE} ريال)", "تأكيد", "موافق", "نعم"):
            finalize_order(chat_id, user, f"{FIXED_DELIVERY_FEE} ريال")
            return
        send_message(
            chat_id,
            f"سعر التوصيل هو {FIXED_DELIVERY_FEE} ريال. اضغط على زر التأكيد لإرسال الطلب:",
            reply_markup=price_confirm_keyboard(),
        )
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
                reply_markup=courier_deliver_keyboard(order_id),
            )
            if not sent_dm.get("ok"):
                send_message(
                    group_chat_id,
                    f"⚠️ {courier_name} لطفًا ابدأ محادثة خاصة مع البوت أولًا ليصلك رقم العميل وموقعه وزر التسليم.",
                )

        send_message(
            order["customer_chat_id"],
            f"تم قبول طلبك #{order_id} بواسطة المندوب {courier_name} وجاري التوصيل.\nعند وصول الطلب، أرسل (تم الاستلام) أو اضغط الزر أدناه:",
            reply_markup=customer_receive_keyboard(order_id),
        )
        answer_callback(cb_id, "تم قبول الطلب وتم إرسال بيانات المستهلك لك في الخاص")
        return

    if action == "deliver":
        if order["status"] == "تم الاستلام":
            answer_callback(cb_id, "تم تأكيد الاستلام مسبقًا", show_alert=True)
            return

        order["courier_delivered"] = True
        sync_order_completion(order)

        if order["status"] == "تم الاستلام":
            answer_callback(cb_id, "تم تأكيد التسليم واكتمال الطلب ونقاطك!")
        else:
            answer_callback(
                cb_id,
                "تم تسجيل تسليمك، وستضاف النقطة فور تأكيد العميل للاستلام أيضًا.",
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
