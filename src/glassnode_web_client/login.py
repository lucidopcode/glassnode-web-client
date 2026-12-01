# -*- coding: utf-8 -*-
import json
import logging
import os
import random
import tempfile
import threading
import time
import urllib.request

import pydub
import requests
import speech_recognition
from patchright.sync_api import TimeoutError as PatchrightTimeoutError
from scrapling.engines._browsers._stealth import StealthySession

TIMEOUT_STANDARD = 60
GLASSNODE_HOME_URL = "https://studio.glassnode.com/home"

if logging.getLogger().level != logging.INFO:
    logging.getLogger().setLevel(logging.INFO)

_login_lock = threading.Lock()
_PROCESS_LOCK_PATH = os.path.join(tempfile.gettempdir(), "glassnode-web-client.login.lock")


def _try_acquire_process_lock():
    lock_file = open(_PROCESS_LOCK_PATH, "a+b")
    lock_file.seek(0, os.SEEK_END)
    if lock_file.tell() == 0:
        lock_file.write(b"\0")
        lock_file.flush()
    lock_file.seek(0)

    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock_file
    except OSError:
        lock_file.close()
        return None


def _release_process_lock(lock_file):
    try:
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    finally:
        lock_file.close()


def _log_login_button_debug(page, reason):
    try:
        diagnostics = page.evaluate("""
            () => {
                const bodyText = document.body ? document.body.innerText : '';
                const html = document.documentElement ? document.documentElement.outerHTML : '';
                const isVisible = (el) => {
                    const style = window.getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    return style.display !== 'none'
                        && style.visibility !== 'hidden'
                        && rect.width > 0
                        && rect.height > 0;
                };
                const elements = Array.from(document.querySelectorAll('button,a,[role="button"]'))
                    .filter(isVisible)
                    .slice(0, 60)
                    .map((el) => {
                        const rect = el.getBoundingClientRect();
                        return {
                            tag: el.tagName.toLowerCase(),
                            text: (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 120),
                            dataCy: el.getAttribute('data-cy'),
                            dataTestid: el.getAttribute('data-testid'),
                            ariaLabel: el.getAttribute('aria-label'),
                            href: el.getAttribute('href'),
                            rect: {
                                x: Math.round(rect.x),
                                y: Math.round(rect.y),
                                width: Math.round(rect.width),
                                height: Math.round(rect.height)
                            }
                        };
                    });
                const frames = Array.from(document.querySelectorAll('iframe'))
                    .slice(0, 30)
                    .map((el) => {
                        const rect = el.getBoundingClientRect();
                        return {
                            title: el.getAttribute('title'),
                            src: (el.getAttribute('src') || '').slice(0, 300),
                            rect: {
                                x: Math.round(rect.x),
                                y: Math.round(rect.y),
                                width: Math.round(rect.width),
                                height: Math.round(rect.height)
                            }
                        };
                    });
                return {
                    url: location.href,
                    title: document.title,
                    readyState: document.readyState,
                    userAgent: navigator.userAgent,
                    webdriver: navigator.webdriver,
                    languages: navigator.languages,
                    viewport: { width: window.innerWidth, height: window.innerHeight },
                    htmlLength: html.length,
                    loginSelectorCount: document.querySelectorAll('button[data-cy="login-btn"]').length,
                    containsLoginBtn: html.includes('login-btn'),
                    containsLoginText: /log in|login|sign in|sign up/i.test(bodyText),
                    possibleBlock: /cloudflare|just a moment|checking your browser|captcha|recaptcha|blocked|access denied|forbidden|verify you are human|验证你是否是真人|请验证/i.test(bodyText),
                    bodyTextHead: bodyText.replace(/\\s+/g, ' ').trim().slice(0, 1200),
                    visibleButtonsAndLinks: elements,
                    iframes: frames
                };
            }
        """)
        diagnostics["reason"] = reason
        logging.error("Patchright login button debug: %s", json.dumps(diagnostics, ensure_ascii=False, default=str))
    except Exception:
        logging.error("Patchright login button debug failed", exc_info=True)


def _solve_scrapling_cloudflare(session, page):
    session._cloudflare_solver(page)
    session._wait_for_page_stability(page, session._config.load_dom, session._config.network_idle)


def _wait_visible(page, selector, timeout=TIMEOUT_STANDARD):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            locator = page.locator(selector).first
            if locator.is_visible(timeout=500):
                return locator
        except Exception:
            pass
    if selector == 'button[data-cy="login-btn"]':
        _log_login_button_debug(page, "登录按钮等待超时或查找异常")
    raise TimeoutError(f"Patchright element not visible: {selector}")


def _recaptcha_is_solved(page):
    try:
        mark = page.frame_locator("iframe[src*='enterprise/anchor'], iframe[title='reCAPTCHA']").locator(
            ".recaptcha-checkbox-checkmark").first
        return mark.get_attribute("style", timeout=3000) is not None
    except Exception:
        return False


def _recaptcha_challenge_is_visible(page):
    try:
        return page.locator(
            "iframe[title*='recaptcha'], iframe[src*='recaptcha'][src*='bframe']"
        ).first.is_visible(timeout=1000)
    except Exception:
        return False


def _process_audio_challenge(audio_url, max_retries=3):
    last_error = None
    for attempt in range(1, max_retries + 1):
        mp3_path = os.path.join(tempfile.gettempdir(), f"{random.randrange(1, 100000)}.mp3")
        wav_path = os.path.join(tempfile.gettempdir(), f"{random.randrange(1, 100000)}.wav")
        try:
            urllib.request.urlretrieve(audio_url, mp3_path)
            sound = pydub.AudioSegment.from_mp3(mp3_path)
            sound.export(wav_path, format="wav")
            recognizer = speech_recognition.Recognizer()
            with speech_recognition.AudioFile(wav_path) as source:
                audio = recognizer.record(source)
            return recognizer.recognize_google(audio)
        except Exception as e:
            last_error = e
            if attempt >= max_retries:
                raise
            wait_seconds = random.uniform(1, 3)
            logging.warning(
                "Patchright reCAPTCHA audio recognition failed, retrying attempt=%s/%s wait=%.1fs error=%s",
                attempt,
                max_retries,
                wait_seconds,
                e,
            )
            time.sleep(wait_seconds)
        finally:
            for path in (mp3_path, wav_path):
                if os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
    raise last_error


def _solve_recaptcha(page):
    try:
        anchor = page.frame_locator("iframe[title='reCAPTCHA']").locator(".rc-anchor-content").first
        anchor.click(timeout=7000)
    except Exception:
        logging.info("Patchright no reCAPTCHA checkbox found")
        return False

    page.wait_for_timeout(500)
    if _recaptcha_is_solved(page):
        return True

    challenge = page.frame_locator("iframe[title*='recaptcha'], iframe[src*='bframe']")
    try:
        challenge.locator("#recaptcha-audio-button").first.click(timeout=TIMEOUT_STANDARD * 1000)
        page.wait_for_timeout(500)
        audio_url = challenge.locator("#audio-source").first.get_attribute("src", timeout=TIMEOUT_STANDARD * 1000)
        if not audio_url:
            return False
        text_response = _process_audio_challenge(audio_url)
        challenge.locator("#audio-response").first.fill(text_response.lower(), timeout=TIMEOUT_STANDARD * 1000)
        challenge.locator("#recaptcha-verify-button").first.click(timeout=TIMEOUT_STANDARD * 1000)
        page.wait_for_timeout(1000)
        return _recaptcha_is_solved(page)
    except Exception:
        logging.error("Patchright solve reCAPTCHA failed", exc_info=True)
        return False


def _cookie_string(context):
    return "; ".join([f"{cookie['name']}={cookie['value']}" for cookie in context.cookies()])


def check_cookie_is_valid(cookie):
    if cookie is None:
        return False
    headers = {
        "accept": "*/*",
        "accept-language": "en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7",
        "content-type": "application/json",
        "origin": "https://studio.glassnode.com",
        "priority": "u=1, i",
        "sec-ch-ua": '"Google Chrome";v="141", "Not?A_Brand";v="8", "Chromium";v="141"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
        "Cookie": cookie,
    }
    url = "https://api.glassnode.com/v1/metrics/market/realized_volatility_1_week?a=BTC&i=24h&referrer=charts"
    try:
        response = requests.get(url, headers=headers)
        logging.info(f"status_code: {response.status_code}, response: {response.text[:100]}")
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict) and (data.get("requiredPlan") == "advanced" or data.get("requiredPlan", None) is not None):
                return False
            return True
        else:
            return False
    except Exception as e:
        logging.error("request glassnode error", exc_info=True)
        return False


class GlassNodePatchright:
    def __init__(self, username, password):
        self.login_success = False
        self.username = username
        self.password = password

    def login(self):
        got_lock = _login_lock.acquire(blocking=False)
        if not got_lock:
            logging.info("另一个线程正在更新 Glassnode cookie，本次跳过")
            return None

        process_lock_file = None
        try:
            process_lock_file = _try_acquire_process_lock()
            if process_lock_file is None:
                logging.info("另一个进程正在更新 Glassnode cookie，本次跳过")
                return None

            username = self.username
            password = self.password
            if not username or not password:
                logging.error("glassnode username or password missing")
                return None

            with StealthySession(
                headless=False,
                solve_cloudflare=True,
                timeout=TIMEOUT_STANDARD * 1000,
            ) as session:
                with session._page_generator(
                    TIMEOUT_STANDARD * 1000,
                    None,
                    False,
                    None,
                    None,
                ) as page_info:
                    page = page_info.page
                    logging.info("Patchright open Glassnode home")
                    page.goto(GLASSNODE_HOME_URL, referer="https://www.google.com/")
                    session._wait_for_page_stability(page, session._config.load_dom, session._config.network_idle)
                    _solve_scrapling_cloudflare(session, page)

                    login_button = _wait_visible(page, 'button[data-cy="login-btn"]')
                    login_button.click(timeout=TIMEOUT_STANDARD * 1000)
                    session._wait_for_networkidle(page, timeout=10000)
                    _solve_scrapling_cloudflare(session, page)

                    email_input = _wait_visible(page, 'input[name="username"]')
                    email_input.fill(username, timeout=TIMEOUT_STANDARD * 1000)
                    password_input = _wait_visible(page, 'input[name="password"]')
                    password_input.fill(password, timeout=TIMEOUT_STANDARD * 1000)

                    if not _solve_recaptcha(page) and _recaptcha_challenge_is_visible(page):
                        logging.error("Patchright reCAPTCHA challenge is still visible, skip submit")
                        return None

                    submit_button = _wait_visible(page, "button:has-text('Continue')")
                    submit_button.click(timeout=TIMEOUT_STANDARD * 1000)
                    session._wait_for_networkidle(page, timeout=15000)
                    _solve_scrapling_cloudflare(session, page)

                    try:
                        page.locator("a:has-text('Dashboard')").first.wait_for(
                            state="visible", timeout=TIMEOUT_STANDARD * 1000)
                        logging.info("Patchright login success")
                    except PatchrightTimeoutError:
                        logging.info("Patchright login may be failed, url=%s title=%s", page.url, page.title())

                    cookie_string = _cookie_string(session.context)
                    logging.info("cookie: %s", cookie_string)

                    if check_cookie_is_valid(cookie_string):
                        self.login_success = True
                        return cookie_string
        except Exception:
            logging.error("Patchright glassnode login error", exc_info=True)
        finally:
            try:
                if process_lock_file is not None:
                    _release_process_lock(process_lock_file)
            finally:
                _login_lock.release()

        return None


def login(username, password):
    return GlassNodePatchright(username, password).login()

