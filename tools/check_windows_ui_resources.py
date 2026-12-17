"""Verify startup laziness, memory backoff and native GUI handle stability."""
from contextlib import ExitStack
import faulthandler
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch


def main():
    with tempfile.TemporaryDirectory(prefix="blog-helper-resources-") as directory, ExitStack() as stack:
        os.environ["BLOG_HELPER_DATA_DIR"] = directory
        os.environ["BLOG_HELPER_DISABLE_UPDATES"] = "1"
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import main as api
        from windows_ui_resources import read_gui_resources

        if os.name != "nt":
            stack.enter_context(patch.object(api, "os", SimpleNamespace(**(vars(os) | {"name": "nt"}))))
        events = [{"seq": str(index), "title": f"Saved event {index}"} for index in range(1, 31)]
        settings = api.WordPressSettings(
            app_theme="화이트테마", public_data_events=events, public_data_selected_seq="1",
            public_data_keyword="saved keyword", adsense_connected=True,
        )
        stack.enter_context(patch.object(api.AppStateStore, "load", return_value=settings))
        stack.enter_context(patch.object(api.AppStateStore, "update_fields"))
        stack.enter_context(patch.object(api.AppStateStore, "save"))
        for method in (
            "_poll_queue", "_load_home_dashboard_keywords", "_load_version_catalog",
            "_start_remote_agent_if_enabled", "_shared_tistory_usage_tick",
            "_automation_publish_scheduler_tick", "_on_window_configure",
        ):
            stack.enter_context(patch.object(api.KeywordApp, method))
        app = api.KeywordApp()
        try:
            errors = []
            app.report_callback_exception = lambda *error: errors.append(error)
            # Map before scheduling quit: CTk's first Windows mainloop sets
            # the title bar using an internal update() that can consume it.
            app.update()

            def settle(milliseconds=40):
                app.after(milliseconds, app.quit)
                app.mainloop()
                assert not errors, errors

            settle()
            assert not hasattr(app, "public_data_scroll"), "Startup allocated hidden public data rows"
            assert app._read_wordpress_settings().public_data_events == events

            app._cancel_adsense_refresh_timer()
            with patch("windows_ui_resources.low_system_memory", return_value=True), \
                 patch.object(api, "AdSenseDashboardWorker") as worker:
                app._start_adsense_refresh()
                worker.assert_not_called()
                assert "메모리" in app.home_adsense_status_label.cget("text")
                assert app._adsense_refresh_job is not None
                app.home_adsense_action_button.invoke()
                worker.return_value.start.assert_called_once()
            app._handle_adsense_error("offline fixture")
            app._cancel_adsense_refresh_timer()

            idle = Mock()
            app.after_idle(idle)
            app.home_control_scrollbar.set(0, 0.8)
            idle.assert_not_called()
            settle()
            idle.assert_called_once()

            before_public = read_gui_resources()
            app._switch_page("public_data")
            settle()
            assert app.public_data_keyword_entry.get() == "saved keyword"
            assert app.selected_public_event_var.get() == "1"
            assert len(app.public_data_result_frame.winfo_children()) == len(events)
            public_frame = app.public_data_scroll
            if os.name == "nt":
                after_public = read_gui_resources()
                assert before_public["user"] > 0 and before_public["gdi"] > 0, before_public
                assert after_public["user"] > before_public["user"], (before_public, after_public)
                print(f"Windows handles before opening saved data {before_public}, after {after_public}")
            app._switch_page("home")
            app._switch_page("public_data")
            assert public_frame is app.public_data_scroll
            app._switch_page("home")
            settle()

            for round_index in range(16):
                app.geometry(f"{980 + (round_index % 3) * 90}x{650 + (round_index % 2) * 90}")
                settle()
            before_resize = read_gui_resources()
            for round_index in range(32):
                app.geometry(f"{980 + (round_index % 3) * 90}x{650 + (round_index % 2) * 90}")
                settle()
            after_resize = read_gui_resources()
            if os.name == "nt":
                for counter in ("gdi", "user"):
                    assert after_resize[counter] <= before_resize[counter] + 32, (before_resize, after_resize)
                print(f"Windows handles after resize warmup {before_resize}, after 32 more resizes {after_resize}")
            print("PASS startup keeps saved rows out of Tk, low-memory refresh waits, and rapid layout settles")
        finally:
            app._cancel_adsense_refresh_timer()
            app.destroy()


if __name__ == "__main__":
    faulthandler.dump_traceback_later(140, exit=True)
    try:
        main()
    finally:
        faulthandler.cancel_dump_traceback_later()
