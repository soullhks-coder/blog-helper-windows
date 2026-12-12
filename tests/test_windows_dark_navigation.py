import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main


def _release_button_class():
    class ReleaseButtonStub:
        def __init__(self, *, bounds=(100, 200, 120, 48), state="normal") -> None:
            self._state = state
            self._mouse_inside = False
            self._bounds = bounds
            self.command_calls = 0
            self.release_calls = 0

        def _on_release(self, _event=None):
            self.release_calls += 1
            if self._mouse_inside and self._state != main.tk.DISABLED:
                self.command_calls += 1

        def winfo_rootx(self):
            return self._bounds[0]

        def winfo_rooty(self):
            return self._bounds[1]

        def winfo_width(self):
            return self._bounds[2]

        def winfo_height(self):
            return self._bounds[3]

        def winfo_pointerxy(self):
            return (self._bounds[0] + 1, self._bounds[1] + 1)

    return ReleaseButtonStub


class WindowsDarkNavigationTests(unittest.TestCase):
    def test_automation_page_is_styled_and_shown_before_windows_queue_refresh(self) -> None:
        for theme in ("블랙테마", "화이트테마"):
            with self.subTest(theme=theme):
                events = []
                app = SimpleNamespace(
                    current_page="writing",
                    wordpress_settings=main.WordPressSettings(app_theme=theme),
                    shell_frame=object(),
                    _page_frame_map=lambda: {"automation": object()},
                    _finish_theme_paint=lambda **options: events.append(("paint", options["force"])),
                    _show_only_page_frame=lambda page: events.append(("show", page)),
                    _refresh_automation_queue=Mock(),
                    _schedule_automation_queue_refresh=lambda: events.append(("schedule", "automation")),
                )
                with patch.object(main.os, "name", "nt"):
                    main.KeywordApp._switch_page(app, "automation")
                self.assertEqual(events, [("paint", True), ("show", "automation"), ("schedule", "automation")])
                app._refresh_automation_queue.assert_not_called()

    def test_windows_naver_navigation_keeps_the_current_tab(self) -> None:
        app = SimpleNamespace(
            current_page="writing",
            active_naver_kin_tab="settings",
            naver_kin_tab_frames={"writing": object(), "settings": object()},
            _page_frame_map=lambda: {"naver_kin": object()},
            _show_only_page_frame=Mock(),
            _switch_naver_kin_tab=Mock(),
            _start_naver_kin_clipboard_monitor=Mock(),
            after=Mock(),
        )
        with patch.object(main.os, "name", "nt"):
            main.KeywordApp._switch_page(app, "naver_kin")
        app._show_only_page_frame.assert_called_once_with("naver_kin")
        app._start_naver_kin_clipboard_monitor.assert_called_once()
        app._switch_naver_kin_tab.assert_not_called()
        app.after.assert_not_called()
        self.assertEqual(app.active_naver_kin_tab, "settings")

    def test_windows_activates_incoming_frame_before_hiding_old_frame(self) -> None:
        calls = Mock()
        calls.incoming.winfo_manager.return_value = ""
        calls.outgoing.winfo_manager.return_value = "grid"
        calls.hidden.winfo_manager.return_value = ""
        app = SimpleNamespace(_page_frame_map=lambda: {
            "home": calls.outgoing, "writing": calls.incoming,
            "tistory_v2": calls.incoming, "settings": calls.hidden,
        })
        with patch.object(main.os, "name", "nt"):
            main.KeywordApp._show_only_page_frame(app, "tistory_v2")
        self.assertEqual([call[0] for call in calls.mock_calls if not call[0].endswith("winfo_manager")],
                         ["incoming.grid", "incoming.tkraise", "outgoing.grid_remove"])

    def test_windows_reuses_loaded_home_keyword_cards(self) -> None:
        app = SimpleNamespace(home_keyword_worker=None, home_keywords_loaded=True,
                              home_keyword_action_widgets=[object()], _render_home_keyword_source=Mock())
        actions = app.home_keyword_action_widgets
        with patch.object(main.os, "name", "nt"):
            main.KeywordApp._load_home_dashboard_keywords(app)
        self.assertIs(app.home_keyword_action_widgets, actions)
        app._render_home_keyword_source.assert_not_called()

    def test_windows_dark_release_uses_real_pointer_bounds(self) -> None:
        button_class = _release_button_class()
        button = button_class()
        event = SimpleNamespace(x_root=150, y_root=220)

        with (
            patch.object(main.os, "name", "nt"),
            patch.object(main.ctk, "get_appearance_mode", return_value="Dark"),
        ):
            self.assertTrue(main._install_windows_dark_ctk_button_release_fix(button_class))
            button._on_release(event)

        self.assertEqual(button.release_calls, 1)
        self.assertEqual(button.command_calls, 1)
        self.assertTrue(button._mouse_inside)

    def test_windows_dark_release_rejects_pointer_outside_button(self) -> None:
        button_class = _release_button_class()
        button = button_class()
        event = SimpleNamespace(x_root=50, y_root=50)

        with (
            patch.object(main.os, "name", "nt"),
            patch.object(main.ctk, "get_appearance_mode", return_value="Dark"),
        ):
            main._install_windows_dark_ctk_button_release_fix(button_class)
            button._on_release(event)

        self.assertEqual(button.release_calls, 1)
        self.assertEqual(button.command_calls, 0)
        self.assertFalse(button._mouse_inside)

    def test_light_theme_keeps_customtkinter_release_behavior(self) -> None:
        button_class = _release_button_class()
        button = button_class()
        event = SimpleNamespace(x_root=150, y_root=220)

        with (
            patch.object(main.os, "name", "nt"),
            patch.object(main.ctk, "get_appearance_mode", return_value="Light"),
        ):
            main._install_windows_dark_ctk_button_release_fix(button_class)
            button._on_release(event)

        self.assertEqual(button.release_calls, 1)
        self.assertEqual(button.command_calls, 0)

    def test_windows_release_fix_is_installed_only_once_per_button_class(self) -> None:
        button_class = _release_button_class()
        with patch.object(main.os, "name", "nt"):
            self.assertTrue(main._install_windows_dark_ctk_button_release_fix(button_class))
            self.assertFalse(main._install_windows_dark_ctk_button_release_fix(button_class))


if __name__ == "__main__":
    unittest.main()
