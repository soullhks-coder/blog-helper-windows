"""AdSense session expiry, redirect grace and cache-safe refresh lifecycle."""
import copy
from pathlib import Path
import queue
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import main


SUMMARY = dict(today="US$0.18", yesterday="US$0.46", last_7_days="US$6.35",
               month_to_date="US$19.41", balance="$57.16", updated_at="2026-11-26 18:00",
               updated_at_epoch=1_000_000)
DASHBOARD = "https://adsense.google.com/adsense/u/0/pub-1234567890/home"
BODY = "\n".join(f"{labels[0]}\n{SUMMARY[key]}" for key, labels in main.ADSENSE_DASHBOARD_VALUE_LABELS.items())


class Widget:
    def __init__(self):
        self.values = {}

    def configure(self, **values):
        self.values.update(values)


def app_fixture():
    app = SimpleNamespace(
        wordpress_settings=main.WordPressSettings(adsense_connected=True, adsense_account_label="pub-old",
            adsense_dashboard_url=DASHBOARD, adsense_summary=dict(SUMMARY)),
        result_queue=queue.Queue(), adsense_worker=None, adsense_worker_interactive=False,
        _adsense_refresh_job=None, _adsense_refresh_error="", _adsense_login_required=False,
        _adsense_progress_message="", _adsense_last_attempt=None,
        after=Mock(return_value="refresh-timer"), after_cancel=Mock(), _update_quick_status=Mock(),
        home_adsense_value_labels={key:Widget() for key in main.ADSENSE_DASHBOARD_VALUE_LABELS},
        adsense_settings_value_labels={key:Widget() for key in main.ADSENSE_DASHBOARD_VALUE_LABELS},
    )
    for name in ("home_adsense_action_button", "home_adsense_status_label", "adsense_status_label",
                 "adsense_connect_button", "adsense_refresh_button", "adsense_disconnect_button"):
        setattr(app, name, Widget())
    for name in ("_render_home_adsense_summary", "_render_adsense_settings_summary", "_on_home_adsense_action",
                 "_cancel_adsense_refresh_timer", "_schedule_adsense_refresh", "_run_scheduled_adsense_refresh",
                 "_start_adsense_refresh", "_handle_adsense_done", "_handle_adsense_error", "_disconnect_adsense"):
        setattr(app, name, getattr(main.KeywordApp, name).__get__(app))
    return app


class AdSenseRefreshTests(unittest.TestCase):
    def test_expired_login_is_visible_after_navigation_and_cache_is_unchanged(self):
        app = app_fixture()
        before = copy.deepcopy(vars(app.wordpress_settings))
        with patch.object(main.AppStateStore, "update_fields") as save, patch.object(main.messagebox, "showwarning") as warning:
            app._handle_adsense_error(dict(message="로그인 만료 · 다시 로그인해 주세요.", login_required=True))
            app._render_home_adsense_summary()
            app._render_adsense_settings_summary()
        self.assertEqual(vars(app.wordpress_settings), before)
        self.assertEqual(app.home_adsense_value_labels["today"].values["text"], SUMMARY["today"])
        self.assertIn("로그인 만료", app.home_adsense_status_label.values["text"])
        self.assertIn(SUMMARY["updated_at"], app.home_adsense_status_label.values["text"])
        self.assertIn("로그인 만료", app.adsense_status_label.values["text"])
        self.assertEqual(app.home_adsense_action_button.values["text"], "다시 로그인")
        save.assert_not_called()
        warning.assert_not_called()
        app.after.assert_not_called()  # Do not repeatedly reopen Chrome while authentication is required.
        app._start_adsense_refresh = Mock()
        app._on_home_adsense_action()
        app._start_adsense_refresh.assert_called_once_with(force=True, interactive=True)

    def test_automatic_refresh_does_not_retry_an_expired_session(self):
        app = app_fixture()
        app._adsense_login_required = True
        with patch.object(main, "AdSenseDashboardWorker") as worker:
            app._start_adsense_refresh()
        worker.assert_not_called()

    def test_success_saves_only_adsense_then_updates_ui_and_schedules_one_refresh(self):
        app = app_fixture()
        app._adsense_login_required = True
        app._adsense_refresh_error = "로그인 필요"
        app.adsense_worker = Mock()
        result = dict(summary=dict(SUMMARY), account_label="pub-new", dashboard_url=DASHBOARD)
        with patch.object(main.AppStateStore, "update_fields", return_value={}) as save:
            app._handle_adsense_done(result)
        self.assertEqual(set(save.call_args.kwargs), {
            "adsense_connected", "adsense_account_label", "adsense_dashboard_url", "adsense_summary"})
        self.assertEqual(app.wordpress_settings.adsense_account_label, "pub-new")
        self.assertFalse(app._adsense_login_required)
        self.assertEqual(app._adsense_refresh_error, "")
        self.assertIsNone(app.adsense_worker)
        self.assertEqual(app.home_adsense_action_button.values, dict(state="normal", text="새로고침"))
        app._schedule_adsense_refresh()
        app.after.assert_called_once_with(600_000, app._run_scheduled_adsense_refresh)

    def test_save_failure_or_partial_result_does_not_advance_cached_time(self):
        for result, failure in ((dict(summary=SUMMARY), OSError("disk full")),
                                (dict(summary=SUMMARY), None),
                                (dict(summary={"today":"US$9"}), False)):
            with self.subTest(result=result, failure=failure):
                app = app_fixture()
                before = copy.deepcopy(vars(app.wordpress_settings))
                with patch.object(main.AppStateStore, "update_fields", side_effect=failure if failure else None,
                                  return_value=None) as save:
                    app._handle_adsense_done(result)
                self.assertEqual(vars(app.wordpress_settings), before)
                self.assertTrue(app._adsense_refresh_error)
                self.assertIsNone(app.adsense_worker)
                if failure is False:
                    save.assert_not_called()

    def test_fresh_cache_gets_a_timer_and_future_or_invalid_cache_still_refreshes(self):
        for cached_epoch in (999_700, float("nan"), float("inf"), 1_000_999, "bad"):
            with self.subTest(cached_epoch=cached_epoch):
                app = app_fixture()
                app.wordpress_settings.adsense_summary["updated_at_epoch"] = cached_epoch
                with patch.object(main.time, "time", return_value=1_000_000), patch.object(main, "AdSenseDashboardWorker") as worker:
                    app._start_adsense_refresh()
                if cached_epoch == 999_700:
                    worker.assert_not_called()
                    app.after.assert_called_once_with(300_100, app._run_scheduled_adsense_refresh)
                else:
                    worker.return_value.start.assert_called_once()

    def test_transient_failure_is_visible_and_navigation_respects_retry_cooldown(self):
        app = app_fixture()
        app._adsense_last_attempt = 1000
        with patch.object(main.time, "monotonic", return_value=1010), patch.object(main.time, "time", return_value=1_010_000), \
                patch.object(main, "AdSenseDashboardWorker") as worker:
            app._handle_adsense_error(dict(message="네트워크 연결 실패"))
            for _ in range(3):
                app._start_adsense_refresh()
                app._render_home_adsense_summary()
        worker.assert_not_called()
        app.after.assert_called_once_with(600_000, app._run_scheduled_adsense_refresh)
        self.assertIn("네트워크 연결 실패", app.home_adsense_status_label.values["text"])
        self.assertEqual(app.home_adsense_action_button.values["text"], "새로고침")

    def test_finished_worker_with_unhandled_result_still_blocks_duplicate_start_and_disconnect(self):
        app = app_fixture()
        app.adsense_worker = Mock(is_alive=Mock(return_value=False))
        with patch.object(main, "AdSenseDashboardWorker") as worker, patch.object(main.messagebox, "showinfo"), \
                patch.object(main.messagebox, "askyesno") as confirm:
            app._start_adsense_refresh(force=True)
            app._render_home_adsense_summary()
            app._render_adsense_settings_summary()
            app._disconnect_adsense()
        worker.assert_not_called()
        confirm.assert_not_called()
        for widget in (app.home_adsense_action_button, app.adsense_connect_button,
                       app.adsense_refresh_button, app.adsense_disconnect_button):
            self.assertEqual(widget.values["state"], "disabled")

    def test_disconnect_cancels_timer_and_clears_only_adsense(self):
        app = app_fixture()
        app._adsense_refresh_job = "old-timer"
        with tempfile.TemporaryDirectory() as directory, patch.object(main, "ADSENSE_CHROME_PROFILE_DIR", Path(directory)/"missing"), \
                patch.object(main.messagebox, "askyesno", return_value=True), patch.object(main.AppStateStore, "update_fields") as save:
            app._disconnect_adsense()
        app.after_cancel.assert_called_once_with("old-timer")
        self.assertIsNone(app._adsense_refresh_job)
        self.assertFalse(app.wordpress_settings.adsense_connected)
        self.assertEqual(set(save.call_args.kwargs), {
            "adsense_connected", "adsense_account_label", "adsense_dashboard_url", "adsense_summary"})
        app._schedule_adsense_refresh()
        app.after.assert_not_called()

    def test_timer_callback_clears_id_before_next_attempt_and_close_does_not_start(self):
        app = app_fixture()
        app._adsense_refresh_job = "old-timer"
        start = app._start_adsense_refresh = Mock()
        app._run_scheduled_adsense_refresh()
        self.assertIsNone(app._adsense_refresh_job)
        start.assert_called_once_with()
        app._app_closing = True
        with patch.object(main, "AdSenseDashboardWorker") as worker:
            main.KeywordApp._start_adsense_refresh(app, force=True)
            app._schedule_adsense_refresh()
        worker.assert_not_called()
        app.after.assert_not_called()


class FakePage:
    def __init__(self, states):
        self.states = states
        self.ticks = 0
        self.frames = [self]

    @property
    def url(self):
        return self.states[min(self.ticks, len(self.states)-1)][0]

    def locator(self, _selector): return self
    def inner_text(self, **_kwargs): return self.states[min(self.ticks, len(self.states)-1)][1]
    def goto(self, *args, **kwargs): pass
    def set_default_timeout(self, *args): pass
    def set_default_navigation_timeout(self, *args): pass
    def wait_for_timeout(self, _milliseconds): self.ticks += 1


class AdSenseBrowserTests(unittest.TestCase):
    def run_dashboard(self, states, interactive=False):
        page = FakePage(states)
        context = SimpleNamespace(pages=[page], close=Mock())
        chromium = SimpleNamespace(launch_persistent_context=Mock(return_value=context))
        manager = Mock()
        manager.__enter__ = Mock(return_value=SimpleNamespace(chromium=chromium))
        manager.__exit__ = Mock(return_value=False)
        events = queue.Queue()
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(main, "ADSENSE_CHROME_PROFILE_DIR", Path(directory)), \
                patch.object(main, "require_google_chrome_executable", return_value=Path("fixture-chrome")), \
                patch("playwright.sync_api.sync_playwright", return_value=manager), \
                patch.object(main.time, "monotonic", side_effect=lambda: page.ticks):
            try:
                return main.run_adsense_dashboard_playwright(events, DASHBOARD, interactive=interactive), events
            finally:
                context.close.assert_called_once()

    def test_persistent_expiry_is_distinguished_from_a_transient_google_redirect(self):
        login = ("https://accounts.google.com/ServiceLogin", "로그인")
        with self.assertRaises(main.AdSenseLoginRequiredError):
            self.run_dashboard([login])
        result, events = self.run_dashboard([login, login, (DASHBOARD, BODY)])
        self.assertEqual(result["summary"]["today"], SUMMARY["today"])
        self.assertEqual(result["account_label"], "pub-1234567890")
        self.assertEqual(events.qsize(), 1)  # Background redirect must not request an invisible login window.

    def test_interactive_login_can_finish_and_partial_card_waits_for_all_five_metrics(self):
        result, events = self.run_dashboard([
            ("https://accounts.google.com/signin", "로그인"),
            (DASHBOARD, BODY.replace("이번 달\nUS$19.41", "")),
            (DASHBOARD, BODY),
        ], interactive=True)
        self.assertTrue(all(result["summary"].get(key) for key in main.ADSENSE_DASHBOARD_VALUE_LABELS))
        self.assertEqual(events.qsize(), 2)

    def test_worker_passes_expiry_flag_without_erasing_connection_or_saving(self):
        events = queue.Queue()
        with patch.object(main, "run_adsense_dashboard_playwright", side_effect=main.AdSenseLoginRequiredError("로그인 만료")), \
                patch.object(main.AppStateStore, "update_fields") as save:
            main.AdSenseDashboardWorker(events).run()
        event, payload = events.get_nowait()
        self.assertEqual(event, "adsense_error")
        self.assertTrue(payload["login_required"])
        self.assertFalse(payload["interactive"])
        save.assert_not_called()


if __name__ == "__main__": unittest.main()
