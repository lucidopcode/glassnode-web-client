import multiprocessing
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, Mock, call, patch


def _install_dependency_stubs():
    pydub = types.ModuleType("pydub")
    pydub.AudioSegment = Mock()
    sys.modules.setdefault("pydub", pydub)

    requests = types.ModuleType("requests")
    requests.get = Mock()
    sys.modules.setdefault("requests", requests)

    speech_recognition = types.ModuleType("speech_recognition")
    speech_recognition.Recognizer = Mock
    speech_recognition.AudioFile = Mock
    sys.modules.setdefault("speech_recognition", speech_recognition)

    patchright = types.ModuleType("patchright")
    patchright_sync_api = types.ModuleType("patchright.sync_api")
    patchright_sync_api.TimeoutError = type("PatchrightTimeoutError", (Exception,), {})
    sys.modules.setdefault("patchright", patchright)
    sys.modules.setdefault("patchright.sync_api", patchright_sync_api)

    scrapling = types.ModuleType("scrapling")
    engines = types.ModuleType("scrapling.engines")
    browsers = types.ModuleType("scrapling.engines._browsers")
    stealth = types.ModuleType("scrapling.engines._browsers._stealth")
    stealth.StealthySession = Mock
    sys.modules.setdefault("scrapling", scrapling)
    sys.modules.setdefault("scrapling.engines", engines)
    sys.modules.setdefault("scrapling.engines._browsers", browsers)
    sys.modules.setdefault("scrapling.engines._browsers._stealth", stealth)


_install_dependency_stubs()

from glassnode_web_client import login
from glassnode_web_client.login import (
    GlassNodePatchright,
    _cookie_string,
    _login_lock,
    _release_process_lock,
    _try_acquire_process_lock,
    check_cookie_is_valid,
)


def _try_process_lock_in_child(lock_path, result_queue):
    import importlib

    login_module = importlib.import_module("glassnode_web_client.login")
    login_module._PROCESS_LOCK_PATH = lock_path
    lock_file = login_module._try_acquire_process_lock()
    result_queue.put(lock_file is not None)
    if lock_file is not None:
        login_module._release_process_lock(lock_file)


class LoginTests(unittest.TestCase):
    def test_cookie_string_matches_existing_format(self):
        context = Mock()
        context.cookies.return_value = [
            {"name": "first", "value": "one"},
            {"name": "second", "value": "two"},
        ]
        self.assertEqual(_cookie_string(context), "first=one; second=two")

    def test_public_login_passes_credentials_to_compatible_class(self):
        with patch.object(GlassNodePatchright, "login", return_value="a=b") as login_method:
            self.assertEqual(login("user", "secret"), "a=b")
            login_method.assert_called_once_with()

    def test_missing_credentials_return_none_without_opening_browser(self):
        with patch("glassnode_web_client.login.StealthySession") as session:
            self.assertIsNone(GlassNodePatchright("", "secret").login())
            session.assert_not_called()

    def test_process_lock_allows_only_one_holder(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = os.path.join(temp_dir, "login.lock")
            with patch("glassnode_web_client.login._PROCESS_LOCK_PATH", lock_path):
                first = _try_acquire_process_lock()
                self.assertIsNotNone(first)
                self.assertIsNone(_try_acquire_process_lock())
                _release_process_lock(first)

                next_holder = _try_acquire_process_lock()
                self.assertIsNotNone(next_holder)
                _release_process_lock(next_holder)

    def test_process_lock_blocks_another_python_process(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = os.path.join(temp_dir, "login.lock")
            with patch("glassnode_web_client.login._PROCESS_LOCK_PATH", lock_path):
                parent_lock = _try_acquire_process_lock()
                self.assertIsNotNone(parent_lock)

                context = multiprocessing.get_context("spawn")
                result_queue = context.Queue()
                process = context.Process(
                    target=_try_process_lock_in_child,
                    args=(lock_path, result_queue),
                )
                process.start()
                process.join(timeout=10)

                self.assertFalse(process.is_alive())
                self.assertEqual(process.exitcode, 0)
                self.assertFalse(result_queue.get(timeout=2))
                _release_process_lock(parent_lock)
                result_queue.close()
                result_queue.join_thread()

    def test_busy_process_lock_skips_login_and_releases_thread_lock(self):
        with (
            patch("glassnode_web_client.login._try_acquire_process_lock", return_value=None),
            patch("glassnode_web_client.login.StealthySession") as session,
        ):
            self.assertIsNone(GlassNodePatchright("user", "secret").login())

        session.assert_not_called()
        self.assertFalse(_login_lock.locked())

    def test_busy_thread_lock_skips_login(self):
        _login_lock.acquire()
        try:
            with patch("glassnode_web_client.login.StealthySession") as session:
                self.assertIsNone(GlassNodePatchright("user", "secret").login())
                session.assert_not_called()
        finally:
            _login_lock.release()

    def test_login_keeps_existing_browser_flow_and_returns_valid_cookie(self):
        session = MagicMock()
        session.__enter__.return_value = session
        page = MagicMock()
        page_info = Mock(page=page)
        page_context = MagicMock()
        page_context.__enter__.return_value = page_info
        session._page_generator.return_value = page_context
        session._config.load_dom = "load-dom"
        session._config.network_idle = "network-idle"
        session.context.cookies.return_value = [{"name": "session", "value": "cookie"}]

        login_button = Mock()
        email_input = Mock()
        password_input = Mock()
        submit_button = Mock()

        process_lock_file = Mock()
        with (
            patch(
                "glassnode_web_client.login._try_acquire_process_lock",
                return_value=process_lock_file,
            ),
            patch("glassnode_web_client.login._release_process_lock") as release_process_lock,
            patch("glassnode_web_client.login.StealthySession", return_value=session) as session_class,
            patch(
                "glassnode_web_client.login._wait_visible",
                side_effect=[login_button, email_input, password_input, submit_button],
            ) as wait_visible,
            patch("glassnode_web_client.login._solve_scrapling_cloudflare") as solve_cloudflare,
            patch("glassnode_web_client.login._solve_recaptcha", return_value=True),
            patch("glassnode_web_client.login.check_cookie_is_valid", return_value=True) as check_cookie,
        ):
            client = GlassNodePatchright("user", "secret")
            self.assertEqual(client.login(), "session=cookie")

        self.assertTrue(client.login_success)
        session_class.assert_called_once_with(headless=False, solve_cloudflare=True, timeout=60000)
        session._page_generator.assert_called_once_with(60000, None, False, None, None)
        page.goto.assert_called_once_with(
            "https://studio.glassnode.com/home", referer="https://www.google.com/"
        )
        wait_visible.assert_has_calls([
            call(page, 'button[data-cy="login-btn"]'),
            call(page, 'input[name="username"]'),
            call(page, 'input[name="password"]'),
            call(page, "button:has-text('Continue')"),
        ])
        login_button.click.assert_called_once_with(timeout=60000)
        email_input.fill.assert_called_once_with("user", timeout=60000)
        password_input.fill.assert_called_once_with("secret", timeout=60000)
        submit_button.click.assert_called_once_with(timeout=60000)
        session._wait_for_networkidle.assert_has_calls([
            call(page, timeout=10000),
            call(page, timeout=15000),
        ])
        self.assertEqual(solve_cloudflare.call_count, 3)
        check_cookie.assert_called_once_with("session=cookie")
        release_process_lock.assert_called_once_with(process_lock_file)

    def test_cookie_validation_rejects_required_plan_response(self):
        response = Mock(status_code=200, text='{"requiredPlan":"advanced"}')
        response.json.return_value = {"requiredPlan": "advanced"}
        with patch("glassnode_web_client.login.requests.get", return_value=response):
            self.assertFalse(check_cookie_is_valid("a=b"))

    def test_cookie_validation_accepts_metric_response(self):
        response = Mock(status_code=200, text="[]")
        response.json.return_value = []
        with patch("glassnode_web_client.login.requests.get", return_value=response):
            self.assertTrue(check_cookie_is_valid("a=b"))


if __name__ == "__main__":
    unittest.main()

