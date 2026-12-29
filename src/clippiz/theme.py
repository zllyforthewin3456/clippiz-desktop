"""Shared dark theme, palette, and app logo widget for Clippiz.

The palette is near-black with dark-blue highlights. Libadwaita widgets pick
up the palette through the named colors below; window-specific CSS in
gallery/player adds the remaining surfaces and controls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import paths, theme_config  # noqa: E402

LOGO_PATH = Path(__file__).resolve().parent / "assets" / "clippiz.svg"

LINUX_THEME_DEFAULTS = {
    "name": "Default",
    "app_name": "Clippiz",
    "accent": "#2f69ad",
    "background": "#070a0f",
    "background_alt": "#0c1524",
    "surface": "#0d131d",
    "surface_alt": "#111b29",
    "text": "#e7eef8",
}

_THEME_CSS = b"""
@define-color window_bg_color #0b0e13;
@define-color window_fg_color #e7eef8;
@define-color view_bg_color #0c1016;
@define-color view_fg_color #e7eef8;
@define-color headerbar_bg_color #0d1117;
@define-color headerbar_fg_color #e7eef8;
@define-color headerbar_border_color #222a35;
@define-color headerbar_backdrop_color #0d1117;
@define-color headerbar_shade_color rgba(0, 0, 0, 0.35);
@define-color headerbar_darker_shade_color rgba(0, 0, 0, 0.5);
@define-color sidebar_bg_color #0d1117;
@define-color sidebar_fg_color #e7eef8;
@define-color sidebar_backdrop_color #0d1117;
@define-color sidebar_shade_color rgba(0, 0, 0, 0.35);
@define-color secondary_sidebar_bg_color #0d1117;
@define-color secondary_sidebar_fg_color #e7eef8;
@define-color card_bg_color #12161d;
@define-color card_fg_color #e7eef8;
@define-color card_shade_color #07090d;
@define-color dialog_bg_color #10141b;
@define-color dialog_fg_color #e7eef8;
@define-color popover_bg_color #141922;
@define-color popover_fg_color #e7eef8;
@define-color popover_shade_color #07090d;
@define-color accent_bg_color #2f69ad;
@define-color accent_fg_color #ffffff;
@define-color accent_color #6d9fd3;
@define-color destructive_bg_color #8f343d;
@define-color destructive_fg_color #ffffff;
@define-color destructive_color #dd7b85;
@define-color success_color #43c98a;
@define-color warning_color #d8a840;
@define-color error_color #e36a73;

window.app-window,
window.app-window.background {
    background-color: #0b0e13;
    background-image: none;
    color: #e7eef8;
    font-family: sans-serif;
}
window.app-window headerbar.app-header {
    min-height: 38px;
    padding: 2px 6px;
    background-color: #0d1117;
    background-image: none;
    color: #e7eef8;
    border-bottom: 1px solid #222a35;
    box-shadow: none;
}
window.app-window headerbar.app-header windowcontrols button {
    background-color: transparent;
    background-image: none;
    border: 1px solid transparent;
    border-radius: 2px;
    min-width: 22px;
    min-height: 22px;
    margin: 1px;
    padding: 2px;
    color: #c9d2de;
    box-shadow: none;
}
window.app-window headerbar.app-header windowcontrols button:hover {
    background-color: #1b2330;
    border-color: #303b4a;
}
window.app-window headerbar.app-header windowcontrols button.close:hover {
    background-color: #8f343d;
    border-color: #b64b55;
    color: #ffffff;
}
.app-header-title {
    font-weight: 600;
    font-size: 0.94em;
    color: #e7eef8;
}
.app-logo-frame {
    border-radius: 2px;
    background-color: transparent;
    border: 1px solid #29323f;
    box-shadow: none;
}
.mono,
.mono-row subtitle {
    font-family: monospace;
}
window.app-window button {
    min-height: 26px;
    padding: 3px 8px;
    border-radius: 2px;
    border: 1px solid #2a3442;
    background-color: #151b24;
    background-image: none;
    color: #e7eef8;
    font-weight: 500;
    box-shadow: none;
    transition: none;
}
window.app-window button:hover {
    background-color: #1c2532;
    border-color: #3a4a5f;
}
window.app-window button:active {
    background-color: #243044;
    border-color: #465a75;
}
window.app-window button:disabled {
    opacity: 0.45;
}
window.app-window button.flat {
    background-color: transparent;
    border: 1px solid transparent;
}
window.app-window button.flat:hover {
    background-color: #1a222d;
    border-color: #303c4c;
}
window.app-window button.flat:checked,
window.app-window button.flat:active {
    background-color: #1f2b3c;
    border-color: #3e5878;
}
window.app-window button.suggested-action {
    background-color: #2f69ad;
    background-image: none;
    border: 1px solid #3f7bc0;
    color: #ffffff;
    font-weight: 600;
    box-shadow: none;
}
window.app-window button.suggested-action:hover {
    background-color: #3a79c0;
    border-color: #5e97d5;
}
window.app-window button.suggested-action:active {
    background-color: #275990;
    border-color: #3f7bc0;
}
window.app-window button.suggested-action:disabled {
    background-color: #1a2b3d;
    border-color: #25384e;
    color: rgba(255, 255, 255, 0.55);
}
window.app-window entry,
window.app-window spinbutton {
    font-family: monospace;
}
window.app-window entry,
window.app-window spinbutton,
window.app-window dropdown > button,
window.app-window combobox > box > button {
    min-height: 26px;
    padding: 3px 6px;
    background-color: #0c1016;
    background-image: none;
    border: 1px solid #28313e;
    border-radius: 2px;
    color: #e7eef8;
    box-shadow: none;
}
window.app-window entry:focus-within,
window.app-window spinbutton:focus-within {
    border-color: #4b84bf;
    box-shadow: none;
}
window.app-window checkbutton check,
window.app-window switch {
    border-radius: 2px;
    box-shadow: none;
}
window.app-window checkbutton check:checked,
window.app-window switch:checked {
    background-color: #2f69ad;
    background-image: none;
    border-color: #3f7bc0;
    color: #ffffff;
}
window.app-window preferencespage,
window.app-window preferencespage > scrolledwindow,
window.app-window preferencespage viewport {
    background-color: transparent;
}
window.app-window preferencesgroup > box > label {
    color: #cbd3de;
    font-weight: 600;
}
window.app-window preferencesgroup list,
window.app-window preferencesgroup list.boxed-list {
    background-color: #11161d;
    border: 1px solid #252d38;
    border-radius: 3px;
    box-shadow: none;
}
window.app-window preferencesgroup row {
    background-color: transparent;
    padding-top: 6px;
    padding-bottom: 6px;
}
window.app-window preferencesgroup row:hover {
    background-color: #151c26;
}
window.app-window preferencesgroup row:selected {
    background-color: #1b2b3e;
}
window.app-window .clippiz-settings-tabs {
    background-color: transparent;
    border: 1px solid #232b36;
    border-radius: 2px;
    padding: 0;
    box-shadow: none;
}
window.app-window .clippiz-settings-tabs .settings-tab {
    border-radius: 2px 2px 0 0;
    padding: 4px 9px;
    background-color: transparent;
    border: 1px solid transparent;
    color: #98a3b1;
    font-weight: 500;
    box-shadow: none;
    transition: none;
}
window.app-window .clippiz-settings-tabs .settings-tab:hover {
    background-color: #171e29;
    border-color: #2b3543;
    color: #e7eef8;
}
window.app-window .clippiz-settings-tabs .settings-tab:checked {
    background-color: #1c2a3c;
    border-color: #3f6f9f;
    color: #eef2f7;
}
window.app-window .clippiz-settings-tabs .settings-tab image,
window.app-window .clippiz-settings-tabs image {
    color: #7f96b2;
}
window.app-window .clippiz-settings-tabs .settings-tab:checked image {
    color: #dce8f5;
}
popover.background,
popover.menu {
    background-color: #141922;
    background-image: none;
    border: 1px solid #2a3340;
    border-radius: 3px;
    box-shadow: none;
}
popover.background > contents,
popover.menu > contents {
    background-color: transparent;
    background-image: none;
    border: none;
    border-radius: 3px;
    box-shadow: none;
    padding: 3px;
}
popover.background > arrow,
popover.menu > arrow {
    background-color: transparent;
    border: none;
    box-shadow: none;
    min-width: 0;
    min-height: 0;
    opacity: 0;
}
popover button,
popover modelbutton {
    border-radius: 2px;
    background-color: transparent;
    border: 1px solid transparent;
    box-shadow: none;
}
popover button:hover,
popover modelbutton:hover {
    background-color: #1d2633;
    border-color: #303b4a;
}
toast,
window.app-window toast {
    background-color: #1a222d;
    color: #e7eef8;
    border: 1px solid #344154;
    border-radius: 3px;
    box-shadow: none;
}
window.app-window scrollbar slider {
    background-color: #394657;
    border-radius: 2px;
}
window.app-window scrollbar slider:hover {
    background-color: #4d617a;
}
tooltip {
    background-color: #151b24;
    color: #e7eef8;
    border: 1px solid #303b4a;
    border-radius: 2px;
    box-shadow: none;
    padding: 4px 6px;
}
"""

_theme_installed = False
_dynamic_provider: Any = None
_palette: dict[str, Any] | None = None
_theme_monitor: Any = None
_theme_monitor_callback: Any = None
_theme_monitor_source = 0


def ensure_theme_folder() -> None:
    try:
        theme_config.ensure_theme_folder(
            paths.THEME_DIR, defaults=LINUX_THEME_DEFAULTS
        )
    except Exception:  # noqa: BLE001 - theme personalization is optional
        pass


def active_theme() -> dict[str, Any]:
    global _palette
    if _palette is None:
        _palette = theme_config.load_theme(
            paths.THEME_DIR, defaults=LINUX_THEME_DEFAULTS
        )
    return _palette


def active_app_name() -> str:
    return str(active_theme().get("app_name") or "Clippiz")


def active_icon_path() -> Path:
    icon = str(active_theme().get("icon_path") or "")
    if icon:
        candidate = Path(icon)
        if candidate.is_file():
            return candidate
    return LOGO_PATH


def _dynamic_theme_css(p: dict[str, Any]) -> str:
    tc = theme_config
    accent = p["accent"]
    accent_bright = p["accent_bright"]
    accent_dark = p["accent_dark"]
    accent_text = p["accent_text"]
    bg = p["background"]
    bg_alt = p["background_alt"]
    bg_dark = p["background_dark"]
    surface = p["surface"]
    surface_alt = p["surface_alt"]
    surface_hover = p["surface_hover"]
    header = p["header_bg"]
    text = p["text"]
    muted = p["muted"]
    border = p["border"]
    accent_soft = p["accent_soft"]
    bg_image = str(p.get("background_image") or "")
    if bg_image:
        uri = Path(bg_image).resolve().as_uri()
        window_bg = f'url("{uri}")'
        window_bg_extra = "\n    background-size: cover;\n    background-position: center;"
    else:
        window_bg = "none"
        window_bg_extra = ""
    return f"""
@define-color window_bg_color {bg};
@define-color window_fg_color {text};
@define-color view_bg_color {bg};
@define-color view_fg_color {text};
@define-color headerbar_bg_color {header};
@define-color headerbar_fg_color {text};
@define-color headerbar_border_color {border};
@define-color headerbar_backdrop_color {header};
@define-color sidebar_bg_color {surface};
@define-color sidebar_fg_color {text};
@define-color card_bg_color {surface};
@define-color card_fg_color {text};
@define-color dialog_bg_color {surface};
@define-color dialog_fg_color {text};
@define-color popover_bg_color {surface_alt};
@define-color popover_fg_color {text};
@define-color accent_bg_color {accent};
@define-color accent_fg_color {accent_text};
@define-color accent_color {accent_bright};

window.app-window,
window.app-window.background {{
    background-color: {bg};
    background-image: {window_bg};{window_bg_extra}
    color: {text};
}}
window.app-window headerbar.app-header {{
    background-color: {header};
    background-image: none;
    border-bottom-color: {border};
    color: {text};
}}
window.app-window headerbar.app-header windowcontrols button {{
    color: {muted};
}}
window.app-window headerbar.app-header windowcontrols button:hover {{
    background-color: {surface_hover};
    border-color: {border};
}}
.app-header-title, .player-title, .library-title, .clip-name,
.selection-count, .player-time {{ color: {text}; }}
.category-section-title {{
    background-color: transparent;
    color: {text};
}}
.library-subtitle, .clip-meta, .dim, .player-info, .player-loading-label,
.category-section-count, .status-dot.stopped, .status-dot.offline,
.stat-detail, .hotkey-banner-detail, .filter-label, .stat-caption {{
    color: {muted};
}}
.filter-label {{
    color: {muted};
}}
window.app-window button {{
    background-color: {surface_alt};
    border-color: {border};
    color: {text};
    box-shadow: none;
}}
window.app-window button:hover {{
    background-color: {surface_hover};
    border-color: {border};
}}
window.app-window button.flat {{
    background-color: transparent;
    border-color: transparent;
    color: {text};
}}
window.app-window button.flat:hover {{
    background-color: {surface_hover};
    border-color: {tc.rgba(accent_bright, 0.35)};
}}
window.app-window button.flat:checked {{
    background-color: {accent_soft};
    border-color: {tc.rgba(accent_bright, 0.55)};
}}
window.app-window button.suggested-action,
.clip-actions button.clip-play-btn,
.player-play-button {{
    background-color: {accent};
    background-image: none;
    border-color: {accent_bright};
    color: {accent_text};
    box-shadow: none;
}}
window.app-window button.suggested-action:hover,
.clip-actions button.clip-play-btn:hover,
.player-play-button:hover {{
    background-color: {tc.lighten(accent, 0.10)};
    border-color: {tc.lighten(accent_bright, 0.12)};
}}
window.app-window button.suggested-action:active {{
    background-color: {accent_dark};
}}
window.app-window button.suggested-action:disabled {{
    background-color: {tc.blend(surface_alt, bg, 0.35)};
    color: {muted};
}}
.status-bar {{
    background-color: {surface};
    background-image: none;
    border-color: {border};
    box-shadow: none;
}}
.status-bar.running {{
    background-color: {tc.blend(surface, '#2ec27e', 0.12)};
    border-color: {tc.rgba('#2ec27e', 0.45)};
}}
.status-bar.starting {{
    background-color: {tc.blend(surface, '#e5a50a', 0.12)};
    border-color: {tc.rgba('#e5a50a', 0.42)};
}}
.status-bar.error {{
    background-color: {tc.blend(surface, '#e01b24', 0.12)};
    border-color: {tc.rgba('#e01b24', 0.44)};
}}
.status-bar.stopped, .status-bar.offline {{
    background-color: {surface};
    border-color: {border};
}}
.status-message {{
    color: {text};
}}
.hotkey-hint {{
    background-color: {surface_alt};
    color: {text};
    border-color: {border};
}}
.hotkey-banner {{
    background-color: {tc.rgba('#e5a50a', 0.10)};
    border-color: {tc.rgba('#e5a50a', 0.32)};
}}
.hotkey-banner-title {{
    color: {text};
}}
.library-count {{
    background-color: {surface_alt};
    border-color: {border};
    color: {text};
}}
.filter-bar {{
    background-color: {tc.blend(surface, bg, 0.25)};
    border-color: {border};
}}
.filter-bar searchentry, .filter-bar .search-entry {{
    background-color: {tc.blend(bg, surface, 0.35)};
    border-color: {border};
    color: {text};
}}
.filter-bar dropdown > button {{
    background-color: {surface_alt};
    border-color: {border};
    color: {text};
}}
.clip-card {{
    background-color: {surface_alt};
    background-image: none;
    border-color: {border};
    box-shadow: none;
}}
.stat-card {{
    background-color: {surface};
    background-image: none;
    border-color: {border};
    box-shadow: none;
}}
.stat-value {{
    color: {text};
}}
.clip-card-recent {{
    border-color: {tc.rgba('#2ec27e', 0.48)};
}}
.clip-card:hover {{
    border-color: {accent_bright};
}}
.clip-card-selected {{
    border-color: {accent_bright};
    background-color: {tc.blend(surface_alt, accent, 0.12)};
}}
.clip-thumb-button, .thumb-placeholder {{
    background-color: {bg_dark};
}}
.thumb-scrim {{
    background-color: transparent;
    background-image: none;
}}
.clip-actions {{
    background-color: transparent;
    border-color: {border};
}}
.clip-actions button {{
    color: {muted};
}}
.clip-actions button:hover {{
    background-color: {surface_hover};
    border-color: {border};
    color: {text};
}}
.clip-actions button.favorite-star {{
    color: #d8b45a;
}}
.clip-actions button.favorite-star-off {{
    color: {muted};
}}
.category-chip {{
    background-color: {surface};
    color: {text};
    border-color: {border};
}}
.category-chip:hover {{
    background-color: {surface_hover};
    border-color: {accent_bright};
}}
.category-chip-active {{
    background-color: {accent};
    border-color: {accent_bright};
    color: {accent_text};
    box-shadow: none;
}}
.category-chip-active image {{
    color: {accent_text};
}}
.category-section-drop .category-section-title {{
    color: {accent_bright};
}}
.selection-bar {{
    background-color: {accent_soft};
    background-image: none;
    border-color: {tc.rgba(accent_bright, 0.55)};
    box-shadow: none;
}}
.selection-bar button.selection-action {{
    background-color: {surface};
    border-color: {border};
    color: {text};
}}
.selection-bar button.selection-action:hover {{
    background-color: {surface_hover};
    border-color: {accent_bright};
}}
.storage-warning {{
    background-color: {tc.rgba('#e5a50a', 0.10)};
    border-color: {tc.rgba('#e5a50a', 0.32)};
}}
window.app-window entry, window.app-window spinbutton,
window.app-window dropdown > button, window.app-window combobox > box > button {{
    background-color: {tc.blend(bg, surface, 0.35)};
    border-color: {border};
    color: {text};
    box-shadow: none;
}}
window.app-window entry:focus-within, window.app-window spinbutton:focus-within {{
    border-color: {accent_bright};
    box-shadow: none;
}}
window.app-window preferencesgroup list, window.app-window preferencesgroup list.boxed-list {{
    background-color: {surface};
    border-color: {border};
    box-shadow: none;
}}
window.app-window preferencesgroup row:hover {{
    background-color: {surface_hover};
}}
window.app-window preferencesgroup row:selected {{
    background-color: {accent_soft};
}}
window.app-window .clippiz-settings-tabs {{
    background-color: transparent;
    border-color: {border};
    box-shadow: none;
}}
window.app-window .clippiz-settings-tabs .settings-tab {{
    background-color: transparent;
    border-color: transparent;
    color: {muted};
}}
window.app-window .clippiz-settings-tabs .settings-tab:hover {{
    background-color: {surface_hover};
    border-color: {border};
    color: {text};
}}
window.app-window .clippiz-settings-tabs .settings-tab:checked {{
    background-color: {accent_soft};
    border-color: {accent_bright};
    color: {text};
}}
window.app-window .clippiz-settings-tabs .settings-tab image,
window.app-window .clippiz-settings-tabs image {{
    color: {muted};
}}
window.app-window .clippiz-settings-tabs .settings-tab:checked image {{
    color: {text};
}}
window.app-window switch:checked, window.app-window checkbutton check:checked {{
    background-color: {accent};
    background-image: none;
    border-color: {accent_bright};
    color: {accent_text};
}}
popover.background, popover.menu {{
    background-color: {surface_alt};
    border-color: {border};
}}
popover.background > contents, popover.menu > contents {{
    background-color: transparent;
}}
popover button:hover, popover modelbutton:hover {{
    background-color: {surface_hover};
    border-color: {border};
}}
toast, window.app-window toast {{
    background-color: {surface_alt};
    color: {text};
    border-color: {border};
}}
window.app-window tooltip, tooltip {{
    background-color: {surface_alt};
    color: {text};
    border-color: {border};
}}
.player-root {{
    background-color: transparent;
}}
.player-stage {{
    background-color: {tc.blend(bg, '#000000', 0.45)};
    border-color: {border};
}}
.player-controls {{
    background-color: {surface};
    background-image: none;
    border-color: {border};
    box-shadow: none;
}}
.player-control-button {{
    background-color: transparent;
    border-color: transparent;
    color: {text};
}}
.player-control-button:hover {{
    background-color: {surface_hover};
    border-color: {border};
    color: {text};
}}
.player-speed-button {{
    background-color: {surface};
    border-color: {border};
    color: {text};
}}
.player-speed-button:hover {{
    background-color: {surface_hover};
    border-color: {accent_bright};
}}
.player-center-button {{
    background-color: {tc.rgba(surface_alt, 0.88)};
    border-color: {border};
}}
.player-center-button:hover {{
    background-color: {accent};
    border-color: {accent_bright};
}}
.player-error {{
    color: #ffb4ab;
}}
"""

def reload_theme() -> dict[str, Any]:
    """Reload theme.json and re-apply the dynamic palette CSS."""
    global _palette
    _palette = theme_config.load_theme(
        paths.THEME_DIR, defaults=LINUX_THEME_DEFAULTS
    )
    _install_dynamic_provider()
    return _palette


def _install_dynamic_provider() -> None:
    global _dynamic_provider
    display = Gdk.Display.get_default()
    if display is None:
        return
    if _dynamic_provider is not None:
        try:
            Gtk.StyleContext.remove_provider_for_display(display, _dynamic_provider)
        except Exception:  # noqa: BLE001
            pass
        _dynamic_provider = None
    provider = Gtk.CssProvider()
    try:
        css = _dynamic_theme_css(active_theme())
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(css)
        else:
            provider.load_from_data(css, -1)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 5
        )
        _dynamic_provider = provider
    except Exception:  # noqa: BLE001 - theme is cosmetic
        pass


def start_theme_monitor(callback: Any = None) -> None:
    """Watch the theme folder and reload CSS/branding after file edits."""
    global _theme_monitor, _theme_monitor_callback, _theme_monitor_source
    if _theme_monitor is not None:
        if callback is not None:
            _theme_monitor_callback = callback
        return
    ensure_theme_folder()
    try:
        monitor = Gio.File.new_for_path(str(paths.THEME_DIR)).monitor_directory(
            Gio.FileMonitorFlags.WATCH_MOVES, None
        )
    except Exception as exc:  # noqa: BLE001 - live reload is optional
        try:
            paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
            with open(paths.GUI_LOG, "a", encoding="utf-8") as fh:
                fh.write(f"Theme monitor unavailable: {exc!r}\n")
        except OSError:
            pass
        return
    _theme_monitor_callback = callback

    def schedule(*_args: Any) -> None:
        global _theme_monitor_source
        if _theme_monitor_source:
            try:
                GLib.source_remove(_theme_monitor_source)
            except Exception:  # noqa: BLE001
                pass
        _theme_monitor_source = GLib.timeout_add(250, _fire_theme_reload)

    monitor.connect("changed", schedule)
    _theme_monitor = monitor


def _fire_theme_reload() -> bool:
    global _theme_monitor_source
    _theme_monitor_source = 0
    palette = reload_theme()
    callback = _theme_monitor_callback
    if callback is not None:
        try:
            callback(palette)
        except Exception:  # noqa: BLE001 - callback must not break monitoring
            pass
    return GLib.SOURCE_REMOVE


def install_theme() -> None:
    """Install the app-wide dark palette/CSS and force dark widgets."""
    global _theme_installed
    try:
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    except Exception:  # noqa: BLE001 - theme forcing is cosmetic
        pass
    ensure_theme_folder()
    if not _theme_installed:
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        try:
            if hasattr(provider, "load_from_string"):
                provider.load_from_string(_THEME_CSS.decode("utf-8"))
            else:
                provider.load_from_data(_THEME_CSS, -1)
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2
            )
            _theme_installed = True
        except Exception:  # noqa: BLE001 - theme is cosmetic
            pass
    _install_dynamic_provider()


def make_app_logo(size: int = 30) -> Any:
    """Return a rounded app-logo widget for the top-left header corner."""
    frame = Gtk.Box()
    frame.add_css_class("app-logo-frame")
    frame.set_size_request(size, size)
    frame.set_hexpand(False)
    frame.set_vexpand(False)
    frame.set_halign(Gtk.Align.START)
    frame.set_valign(Gtk.Align.CENTER)
    try:
        frame.set_overflow(Gtk.Overflow.HIDDEN)
    except Exception:  # noqa: BLE001
        pass
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(active_icon_path()), size, size, True
        )
        texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        picture = Gtk.Picture.new_for_paintable(texture)
        picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        picture.set_can_shrink(True)
        picture.set_size_request(size, size)
        picture.set_hexpand(False)
        picture.set_vexpand(False)
        picture.set_halign(Gtk.Align.CENTER)
        picture.set_valign(Gtk.Align.CENTER)
        frame.append(picture)
    except Exception:  # noqa: BLE001 - fallback if SVG loading fails
        icon = Gtk.Image.new_from_icon_name("camera-video-symbolic")
        icon.set_pixel_size(max(16, size - 12))
        frame.append(icon)
    return frame
