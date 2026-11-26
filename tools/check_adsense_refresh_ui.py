"""Offline Tk regression for stale AdSense cache, relogin and periodic refresh."""
from contextlib import ExitStack
import argparse
import copy
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import traceback
from unittest.mock import Mock, patch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--theme", choices=("light", "dark"))
    args = parser.parse_args()
    if not args.theme:
        for theme in ("light", "dark"):
            subprocess.run([sys.executable, __file__, "--theme", theme], check=True, timeout=120)
        return
    with tempfile.TemporaryDirectory(prefix="blog-helper-adsense-ui-") as directory, ExitStack() as stack:
        os.environ["BLOG_HELPER_DATA_DIR"] = directory
        os.environ["BLOG_HELPER_DISABLE_UPDATES"] = "1"
        root = Path(directory)
        (root / "app_state.json").write_text("{}", encoding="utf-8")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import main as api
        stack.enter_context(patch.object(api, "PROMPT_DIR", root / "Prompts"))
        for name in ("load_secret", "save_secret", "delete_secret"):
            stack.enter_context(patch.object(api.KeychainStore, name, return_value=""))
        settings = api.WordPressSettings(
            app_theme="화이트테마" if args.theme == "light" else "블랙테마",
            adsense_connected=True, adsense_account_label="pub-fixture",
            adsense_dashboard_url="https://adsense.google.com/adsense/u/0/pub-1234567890/home",
            adsense_summary=dict(today="US$0.02", yesterday="US$0.74", last_7_days="US$6.39",
                                 month_to_date="US$18.40", balance="$57.16",
                                 updated_at="2026-11-24 02:54", updated_at_epoch=1),
            writing_link_sets=[dict(name="유지할 버튼", enabled=True, links=[
                dict(button_text="공식 안내", url="https://example.com", position="본문하단")])],
        )
        settings.thumbnail_presets = api.normalize_thumbnail_presets([], legacy=settings)
        for index, preset in enumerate(settings.thumbnail_presets):
            preset.update(auto_title=False, text=f"저장된 썸네일 {index + 1}")
        api.AppStateStore.save(settings, save_secrets=False)
        state_path = root / "app_state.json"
        for name in ("_start_remote_agent_if_enabled", "_start_update_check", "_start_update_probe", "_poll_queue",
                     "_automation_publish_scheduler_tick", "_load_version_catalog", "_on_window_configure",
                     "_load_home_dashboard_keywords", "_start_naver_kin_clipboard_monitor",
                     "_shared_tistory_usage_tick", "_refresh_shared_tistory_usage_async"):
            stack.enter_context(patch.object(api.KeywordApp, name))
        stack.enter_context(patch.object(socket.socket, "connect", side_effect=AssertionError("Offline fixture")))
        stack.enter_context(patch.object(api.threading.Thread, "start", side_effect=AssertionError("No live workers")))
        worker = stack.enter_context(patch.object(api, "AdSenseDashboardWorker"))
        warning = stack.enter_context(patch.object(api.messagebox, "showwarning"))
        with patch.object(api.KeywordApp, "_start_adsense_refresh"):
            app = api.KeywordApp()
            app.update()
        app.geometry("1340x950+30+50")
        errors = []
        def report_error(*error):
            errors.append(error)
            traceback.print_exception(*error)
        app.report_callback_exception = report_error
        def settle():
            app.update()
            app.after(100, app.quit)
            app.mainloop()
            assert not errors, errors
        try:
            # Exercise the normal startup UI autosave before AdSense as well:
            # empty legacy preset lists are legitimately initialized here.
            app._save_ui_state_now()
            app._start_adsense_refresh(force=True)
            worker.return_value.start.assert_called_once()
            assert app.home_adsense_action_button.cget("state") == "disabled"
            app._handle_adsense_error(dict(message="애드센스 로그인이 만료되었습니다. ‘다시 로그인’을 눌러 전용 Chrome에서 로그인해 주세요.",
                                          login_required=True))
            assert app.home_adsense_action_button.cget("text") == "다시 로그인"
            assert app.home_adsense_value_labels["today"].cget("text") == "US$0.02"
            assert "2026-11-24 02:54" in app.home_adsense_status_label.cget("text")
            assert "로그인이 만료" in app.home_adsense_status_label.cget("text")
            assert app._adsense_refresh_job is None
            # Navigation used to erase the visible failure and reenable busy controls.
            app._switch_page("settings")
            app._switch_settings_section("ai")
            app._switch_settings_tab("adsense")
            settle()
            assert "로그인이 만료" in app.adsense_status_label.cget("text")
            app._switch_page("home")
            settle()
            assert app.home_adsense_action_button.cget("text") == "다시 로그인"
            assert "로그인이 만료" in app.home_adsense_status_label.cget("text")
            assert app.home_adsense_status_label.cget("wraplength") <= (
                app.home_adsense_status_label.winfo_width() / app.home_adsense_status_label._get_widget_scaling())
            assert app.home_adsense_status_label.winfo_height() >= 20
            worker.reset_mock()
            app.home_adsense_action_button.invoke()
            assert worker.call_args.kwargs["interactive"] is True
            app._render_adsense_settings_summary()
            assert app.adsense_refresh_button.cget("state") == "disabled"
            assert app.adsense_disconnect_button.cget("state") == "disabled"
            worker.return_value.is_alive.return_value = False
            app._start_adsense_refresh(force=True)
            assert worker.call_count == 1, "Unprocessed result started a second worker"
            summary = copy.deepcopy(settings.adsense_summary)
            summary.update(today="US$0.18", yesterday="US$0.46", updated_at="2026-11-26 18:10",
                           updated_at_epoch=api.time.time())
            # Compare the state at the actual transaction boundary. A delayed
            # startup/navigation autosave is independent of revenue refresh.
            app._save_ui_state_now()
            initial = json.loads(state_path.read_text(encoding="utf-8"))
            assert [p["text"] for p in initial["thumbnail_presets"]] == [
                f"저장된 썸네일 {i + 1}" for i in range(5)]
            app._handle_adsense_done(dict(summary=summary, account_label="pub-fixture",
                                         dashboard_url=settings.adsense_dashboard_url))
            committed = json.loads(state_path.read_text(encoding="utf-8"))
            unrelated = lambda payload: {key:value for key,value in payload.items() if not key.startswith("adsense_")}
            assert unrelated(committed) == unrelated(initial), "Revenue transaction changed unrelated data"
            settle()
            assert app.home_adsense_value_labels["today"].cget("text") == "US$0.18"
            assert "2026-11-26 18:10" in app.home_adsense_status_label.cget("text")
            assert app.home_adsense_action_button.cget("text") == "새로고침"
            assert not app._adsense_refresh_error and not app._adsense_login_required
            job = app._adsense_refresh_job
            assert job is not None
            app._start_adsense_refresh()
            assert app._adsense_refresh_job == job, "Fresh-cache navigation duplicated the timer"
            updated = json.loads(state_path.read_text(encoding="utf-8"))
            assert updated["adsense_summary"] == summary
            for key in ("writing_link_sets", "thumbnail_presets", "tistory_profiles", "blogspot_profiles"):
                assert updated[key] == initial[key], (key, "Unrelated settings changed")
            warning.assert_not_called()
            print(f"PASS {args.theme}: expiry visible across menus; relogin; one periodic timer; cache and settings preserved")
        finally:
            app._cancel_adsense_refresh_timer()
            app.destroy()


if __name__ == "__main__": main()
