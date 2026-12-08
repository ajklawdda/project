import os
import logging
import time
import imaplib
import email
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
import threading
import subprocess
from flask import Flask, jsonify, request
from stem import Signal
from stem.control import Controller
import requests


logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

app = Flask(__name__)

logging.getLogger('stem').setLevel(logging.CRITICAL)
logging.getLogger('stem.control').setLevel(logging.CRITICAL)
logging.getLogger('stem.socket').setLevel(logging.CRITICAL)
logging.getLogger('stem.connection').setLevel(logging.CRITICAL)

# Глобальные переменные для хранения состояния
SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']
last_emails = []
tor_ip = None
service = None
data = {}
last_code = ""
reconnections = 0
last_email = ""
ct_for_duck_password = 0
duck_passwords = [os.environ.get("DUCK_PASSWORD")]


def get_duck_password():
    global ct_for_duck_password
    ret = duck_passwords[ct_for_duck_password]
    ct_for_duck_password += 1
    if ct_for_duck_password >= len(duck_passwords):
        ct_for_duck_password = 0
    return ret


def get_last_email():
    IMAP_SERVER = "imap.gmail.com"
    IMAP_PORT = 993

    FOLDERS = ["INBOX", "[Gmail]/Spam"]
    
    email_address = "fhsjarij@gmail.com"
    app_password = os.environ.get("APP_PASSWORD")

    mail = imaplib.IMAP4_SSL(IMAP_SERVER, IMAP_PORT)
    try:
        mail.login(email_address, app_password)

        latest = None  # (date, subject)

        for folder in FOLDERS:
            status, _ = mail.select(f'"{folder}"', readonly=True)
            if status != "OK":
                continue

            status, messages = mail.search(None, '(FROM "hidemy.name")')
            if status != "OK" or not messages[0]:
                continue

            # самое новое письмо в этой папке
            email_id = messages[0].split()[-1]
            status, msg_data = mail.fetch(
                email_id, "(BODY.PEEK[HEADER.FIELDS (SUBJECT DATE)])"
            )
            if status != "OK":
                continue

            msg = email.message_from_bytes(msg_data[0][1])
            date = parsedate_to_datetime(msg["Date"])
            subject = str(make_header(decode_header(msg["Subject"])))

            if latest is None or date > latest[0]:
                latest = (date, subject)

        if latest is None:
            return None

        subject = latest[1]
        return subject[subject.find(":") + 1:].strip()
    finally:
        mail.logout()


def get_current_ip(proxies):
    """Получить текущий IP через Tor"""
    try:
        session = requests.Session()
        session.proxies = proxies
        session.keep_alive = False
        response = session.get('https://check.torproject.org/api/ip', timeout=10)
        session.close()
        return response.json()['IP']
    except Exception as e:
        logging.info(f"get_current_ip error: {e}")
        return None


def restart_tor():
    """Перезапуск Tor внутри контейнера"""
    try:

        subprocess.run(['pkill', 'tor'], capture_output=True)
        time.sleep(2)
        subprocess.Popen(['tor', '-f', '/etc/tor/torrc'],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)

        time.sleep(10)  # Ждём полного запуска
        logging.info("✅ Tor перезапущен")
        return True

    except Exception as e:
        logging.error(f"❌ Ошибка перезапуска Tor: {e}")
        return False


def renew_tor_ip(delay=5):
    """Смена IP через Tor"""
    global reconnections, controller
    if reconnections >= 30:
        logging.info("Перезапуск Tor")
        reconnections = 0
        result = restart_tor()
        return result
    try:
        if 'controller' not in globals() or controller is None:
            controller = Controller.from_port(port=9051)
            controller.authenticate()
        controller.signal(Signal.NEWNYM)
        time.sleep(delay)
        reconnections += 1
        return True
    except Exception as e:
        logging.error(f"❌ Ошибка смены IP: {e}")
        try:
            controller = Controller.from_port(port=9051)
            controller.authenticate()
            controller.signal(Signal.NEWNYM)
            time.sleep(delay)
            reconnections += 1
            return True
        except:
            controller = None
            return False


def send_post_through_tor(data, url, headers=None):
    """Отправить POST-запрос через Tor"""
    proxies = {
        'http': 'socks5h://127.0.0.1:9050',
        'https': 'socks5h://127.0.0.1:9050'
    }

    session = requests.Session()
    session.proxies = proxies
    session.keep_alive = False
    response = session.post(url, data=data, timeout=10, headers=headers)
    session.close()
    return response


def get_new_duck_email():
    global last_email
    logging.info(f"get_new_duck_email: started, last_email: {last_email}")

    headers = {
        "accept": "*/*",
        "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "authorization": get_duck_password(),
        "origin": "https://duckduckgo.com",
        "priority": "u=1, i",
        "referer": "https://duckduckgo.com/",
        "sec-ch-ua": '"Chromium";v="158", "Not.A/Brand";v=\"24\", "Google Chrome";v="158"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "sec-gpc": "1",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/158.0.0.0 Safari/537.36"
        ),
    }
    
    prob_email = send_post_through_tor(None, "https://quack.duckduckgo.com/api/email/addresses", headers
    ).json()["address"] + "@duck.com"
    if prob_email == last_email:
        time.sleep(10)
        return get_new_duck_email()
    last_email = prob_email
    return prob_email


# Глобальный флаг
is_busy = False
busy_lock = threading.Lock()


def background_code_finder():
    """Вся логика поиска кода в фоне"""
    global is_busy, last_code

    try:

        url = "https://hide-my-name.me/demo/success/"
        data["demo_mail"] = get_new_duck_email()
        logging.info(f"Почта: {data['demo_mail']}")

        proxies = {
            'http': 'socks5h://127.0.0.1:9050',
            'https': 'socks5h://127.0.0.1:9050'
        }

        ip = get_current_ip(proxies)
        if ip is None:
            logging.info("!!! ip is None")
            return

        logging.info(f"ip: {ip}")
        delay = 5
        number_of_try = 0

        ok = False
        while not ok:
            response1 = send_post_through_tor(data, url)
            text = response1.text
            ok = "Тестовый доступ уже был запрошен ранее" not in text
            logging.info(f"ok: {ok}")

            while True:
                did = renew_tor_ip(delay=delay)
                if did:
                    new_ip = get_current_ip(proxies)
                    if new_ip == ip:
                        continue
                    else:
                        ip = new_ip
                        logging.info(f"Новый IP: {ip}")
                        break
                logging.info("Trying again to find new ip")

            number_of_try += 1
            if number_of_try > 40:
                number_of_try = 0
                data["demo_mail"] = get_new_duck_email()
                logging.info(f"Новая почта: {data['demo_mail']}")

        logging.info(f"Код найден и отправлен на почту {data['demo_mail']}")
        logging.info("Попытка взять код:")

        for _ in range(3):
            try:
                logging.info(f"Попытка номер: {_ + 1}")
                code = get_last_email()
                if code == last_code:
                    logging.info("Trying again")
                    time.sleep(5)
                    continue
                else:
                    logging.info(f"Найден код: {code}")
                    break
            except Exception as e:
                logging.error(e)
        else:
            logging.info("Не получилось извлечь код, пропустим шаг")

        logging.info(f"Закончено, все коды: {code}")

        last_code = code

        #print("✅ Поиск кода завершён")
        logging.info("Поиск кода завершен")

    except Exception as e:
        logging.info(f"Ошибка в фоновой задаче: {e}")
    finally:
        # ВАЖНО: освобождаем флаг
        with busy_lock:
            is_busy = False
            logging.info("Сервер снова свободен")


@app.route("/start-finding-new-code", methods=["GET"])
def find_new_code():
    global is_busy

    # Проверяем, не занят ли сервер
    with busy_lock:
        if is_busy:
            return "busy"

        # Занимаем сервер
        is_busy = True

    # Запускаем фоновую задачу
    thread = threading.Thread(target=background_code_finder)
    thread.daemon = True
    thread.start()

    # Мгновенный ответ
    return "starting"


@app.route("/status", methods=["GET"])
def status():
    """Проверить статус сервера"""
    with busy_lock:
        return jsonify({
            'busy': is_busy,
            'message': 'Finding code in progress' if is_busy else 'Ready for new requests'
        })


@app.route("/get-last-code", methods=["GET"])
def get_last_code():
    global last_code
    return last_code


if __name__ == "__main__":
    # Инициализация

    # Запускаем Tor (он уже должен быть запущен отдельно)
    time.sleep(5)

    # Запускаем веб-сервер (Render ожидает, что сервис слушает порт)
    port = int(os.environ.get('PORT', 10000))
    app.run(host='0.0.0.0', port=port)
