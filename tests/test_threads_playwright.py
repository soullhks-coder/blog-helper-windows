from __future__ import annotations

import inspect
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import main


class ThreadsPlaywrightTests(unittest.TestCase):
    def test_login_and_verification_use_one_browser_and_keep_login_tab_open(self) -> None:
        login = Mock(url="about:blank")
        login.is_closed.return_value = False
        check = Mock()
        context = Mock(pages=[login], new_page=Mock(return_value=check))
        profile = {"username": "tester", "profile_url": "https://www.threads.com/@tester"}
        with (
            patch("playwright.sync_api.sync_playwright", return_value=MagicMock()),
            patch.object(main, "_launch_threads_context", return_value=context) as launch,
            patch.object(main, "_verify_threads_profile", return_value=profile) as verify,
        ):
            try:
                main.open_threads_login_chrome()
                self.assertEqual(main.run_threads_playwright_bootstrap(queue.Queue(), expected_username="tester"),
                                 (True, profile))
                launch.assert_called_once()
                login.goto.assert_called_once_with(main.THREADS_LOGIN_URL, wait_until="domcontentloaded", timeout=30_000)
                verify.assert_called_once_with(check, "tester")
                check.close.assert_called_once()
                login.close.assert_not_called()
                context.close.assert_not_called()
            finally:
                main._close_threads_browser()
            context.close.assert_called_once()

    def test_closing_browser_reopens_only_for_the_next_request(self) -> None:
        first = Mock(pages=[Mock(url="about:blank")])
        second = Mock(pages=[Mock(url="about:blank")])
        with (
            patch("playwright.sync_api.sync_playwright", return_value=MagicMock()),
            patch.object(main, "_launch_threads_context", side_effect=[first, second]) as launch,
        ):
            try:
                main.open_threads_login_chrome()
                first.on.call_args.args[1](first)
                main.open_threads_login_chrome()
                self.assertEqual(launch.call_count, 2)
                first.close.assert_not_called()
            finally:
                main._close_threads_browser()
            second.close.assert_called_once()

    def test_threads_profile_worker_uses_playwright_bootstrap(self) -> None:
        result_queue: queue.Queue = queue.Queue()
        profile = {"username": "tester", "profile_url": "https://www.threads.com/@tester"}
        with patch(
            "main.run_threads_playwright_bootstrap",
            return_value=(True, profile),
        ) as bootstrap:
            worker = main.ThreadsProfileWorker(result_queue, "tester")
            worker.run()

        bootstrap.assert_called_once_with(result_queue, expected_username="tester")
        self.assertEqual(result_queue.get_nowait(), ("threads_profile_done", profile))

    def test_publish_pipeline_uses_playwright_instead_of_graph_api(self) -> None:
        source = inspect.getsource(main.PublishPipelineWorker.run)
        self.assertIn("run_threads_playwright_publish", source)
        self.assertNotIn("ThreadsClient", source)
        self.assertNotIn("threads_access_token", source)
        self.assertNotIn("threads_user_id", source)
        self.assertFalse(hasattr(main, "ThreadsClient"))

    def test_threads_settings_ui_requires_no_api_credentials(self) -> None:
        card_source = inspect.getsource(main.KeywordApp._build_threads_card)
        save_source = inspect.getsource(main.KeywordApp._save_threads_settings)
        test_source = inspect.getsource(main.KeywordApp._test_threads_connection)

        self.assertIn("Threads Playwright", card_source)
        self.assertIn("Chrome에서 로그인", card_source)
        self.assertIn("프로필 연결 확인", card_source)
        self.assertNotIn("Access Token", card_source)
        self.assertNotIn("Threads User ID", card_source)
        self.assertNotIn("threads_access_token", save_source)
        self.assertNotIn("threads_user_id", test_source)
        self.assertIn("ThreadsProfileWorker", test_source)
        settings_fields = main.WordPressSettings.__dataclass_fields__
        self.assertNotIn("threads_access_token", settings_fields)
        self.assertNotIn("threads_user_id", settings_fields)
        self.assertNotIn("threads_app_secret", settings_fields)

    def test_threads_publisher_targets_accessible_composer_controls(self) -> None:
        source = inspect.getsource(main.run_threads_playwright_publish)
        self.assertIn('get_by_role("dialog")', source)
        self.assertIn('[contenteditable="true"][role="textbox"]', source)
        self.assertIn('r"^(게시|Post)$"', source)
        self.assertIn("dialog.wait_for(state=\"hidden\"", source)
        self.assertIn("_verify_threads_profile", source)

    def test_legacy_detected_profile_is_never_used_as_the_intended_account(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "app_state.json"
            state_file.write_text('{"threads_username":"feed_user","threads_auto_publish":true}', encoding="utf-8")
            with (
                patch.object(main, "STATE_FILE", state_file),
                patch.object(main.PromptFileStore, "load_into", side_effect=lambda settings: settings),
                patch.object(main.KeychainStore, "load_secret", return_value=""),
            ):
                settings = main.AppStateStore.load()
                self.assertEqual(settings.threads_username, "feed_user")
                self.assertEqual(settings.threads_target_username, "")
                with self.assertRaisesRegex(RuntimeError, "계정 아이디를 먼저 지정"):
                    main.run_threads_playwright_publish("게시물", queue.Queue(),
                        expected_username=settings.threads_target_username)
                settings.threads_target_username = main.normalize_threads_username(" @_Example ")
                main.AppStateStore.save(settings, save_secrets=False)
                self.assertEqual(main.AppStateStore.load().threads_target_username, "_example")

    def test_publisher_never_opens_composer_when_profile_is_not_owned(self) -> None:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        page = MagicMock(url="https://www.threads.com/@_example")
        page.get_by_role.return_value.or_.return_value.filter.return_value.first.wait_for.side_effect = (
            PlaywrightTimeoutError("edit profile unavailable")
        )
        page.get_by_role.return_value.or_.return_value.filter.return_value.count.return_value = 0
        context = Mock(new_page=Mock(return_value=page))
        with (
            patch.object(main, "_with_threads_browser", side_effect=lambda action: action(context)),
            patch.object(main, "_threads_composer_button") as composer,
        ):
            with self.assertRaisesRegex(RuntimeError, "@_example 프로필"):
                main.run_threads_playwright_publish("게시물", queue.Queue(), expected_username="@_example")
        composer.assert_not_called()
        context.add_cookies.assert_not_called()
        self.assertEqual(page.goto.call_args.args[0], "https://www.threads.com/@_example")
        page.close.assert_called_once()

    def test_signed_out_profile_reports_login_instead_of_account_mismatch(self) -> None:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        page = MagicMock(url="https://www.threads.com/@_example")
        controls = page.get_by_role.return_value.or_.return_value.filter.return_value
        controls.first.wait_for.side_effect = PlaywrightTimeoutError("guest page")
        controls.count.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "로그인이 되어 있지 않습니다"):
            main._verify_threads_profile(page, "_example")

    def test_an_edit_button_on_a_different_profile_cannot_authorize_publishing(self) -> None:
        page = MagicMock(url="https://www.threads.com/@another")
        with self.assertRaisesRegex(RuntimeError, "@_example 프로필을 열지 못했습니다"):
            main._verify_threads_profile(page, "_example")


if __name__ == "__main__":
    unittest.main()
