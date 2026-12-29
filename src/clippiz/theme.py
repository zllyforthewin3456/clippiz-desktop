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
@define-color window_bg_color #070a0f;
@define-color window_fg_color #e7eef8;
@define-color view_bg_color #090e16;
@define-color view_fg_color #e7eef8;
@define-color headerbar_bg_color #080c12;
@define-color headerbar_fg_color #e7eef8;
@define-color headerbar_border_color #152132;
@define-color headerbar_backdrop_color #080c12;
@define-color headerbar_shade_color rgba(0, 0, 0, 0.38);
@define-color headerbar_darker_shade_color rgba(0, 0, 0, 0.55);
@define-color sidebar_bg_color #0a0f17;
@define-color sidebar_fg_color #e7eef8;
@define-color sidebar_backdrop_color #0a0f17;
@define-color sidebar_shade_color rgba(0, 0, 0, 0.38);
@define-color secondary_sidebar_bg_color #0a0f17;
@define-color secondary_sidebar_fg_color #e7eef8;
@define-color card_bg_color #0e141d;
@define-color card_fg_color #e7eef8;
@define-color card_shade_color #060a10;
@define-color dialog_bg_color #0b111a;
@define-color dialog_fg_color #e7eef8;
@define-color popover_bg_color #101822;
@define-color popover_fg_color #e7eef8;
@define-color popover_shade_color #060a10;
@define-color accent_bg_color #1f4b80;
@define-color accent_fg_color #ffffff;
@define-color accent_color #4a7fb8;
@define-color destructive_bg_color #7a2d36;
@define-color destructive_fg_color #ffffff;
@define-color destructive_color #e07a84;
@define-color success_color #2ec27e;
@define-color warning_color #e5a50a;
@define-color error_color #e01b24;

window.app-window,
window.app-window.background {
    background-color: #070a0f;
    color: #e7eef8;
}
window.app-window headerbar.app-header {
    background-image: none;
    background-color: #080c12;
    color: #e7eef8;
    border-bottom: 1px solid #152132;
    box-shadow: none;
}
window.app-window headerbar.app-header windowcontrols button {
    background-color: transparent;
    color: #dce6f3;
}
window.app-window headerbar.app-header windowcontrols button:hover {
    background-color: #152235;
}
window.app-window headerbar.app-header windowcontrols button.close:hover {
    background-color: #7a2d36;
    color: #ffffff;
}
.app-header-title {
    font-weight: 750;
    color: #e7eef8;
}
.app-logo-frame {
    border-radius: 9px;
    background-color: #0d131d;
    border: 1px solid rgba(255, 255, 255, 0.12);
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.32);
}
window.app-window button.suggested-action {
    background-color: #1f4b80;
    color: #ffffff;
}
window.app-window button.suggested-action:hover {
    background-color: #285a96;
}
window.app-window button.suggested-action:active {
    background-color: #183e6c;
}
window.app-window button.suggested-action:disabled {
    background-color: #173353;
    color: rgba(255, 255, 255, 0.55);
}
window.app-window preferencespage,
window.app-window preferencespage > scrolledwindow,
window.app-window preferencespage viewport {
    background-color: transparent;
}
window.app-window preferencesgroup list,
window.app-window preferencesgroup list.boxed-list {
    background-color: #0d131d;
    border-color: #192639;
}
window.app-window preferencesgroup row {
    background-color: transparent;
}
window.app-window preferencesgroup row:hover {
    background-color: #121c2a;
}
window.app-window preferencesgroup row:selected {
    background-color: #163253;
}
window.app-window entry:focus-within {
    border-color: #2b5f9b;
    box-shadow: 0 0 0 2px rgba(43, 95, 155, 0.28);
}
window.app-window checkbutton check:checked,
window.app-window switch:checked {
    background-color: #1f4b80;
    border-color: #2b5f9b;
}
popover.background,
popover.menu {
    background-color: #0d131d;
    background-image: none;
    border: none;
    border-radius: 12px;
    box-shadow: none;
}
popover.background > contents,
popover.menu > contents {
    background-color: transparent;
    background-image: none;
    border: none;
    border-radius: 12px;
    box-shadow: none;
    padding: 4px;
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
window.app-window .clippiz-settings-tabs image {
    color: #4b8dd4;
}

/* ---- refined shared surfaces and controls ---- */
window.app-window,
window.app-window.background {
    background-color: #070a0f;
    background-image: linear-gradient(155deg, #0c1524 0%, #080d16 44%, #060910 100%);
}
window.app-window headerbar.app-header {
    min-height: 54px;
    padding: 4px 8px;
    background-image: linear-gradient(to bottom, #0c131f, #080d15);
    border-bottom: 1px solid #172539;
    box-shadow: 0 1px 0 rgba(255, 255, 255, 0.02);
}
window.app-window headerbar.app-header windowcontrols button {
    border-radius: 8px;
    min-width: 26px;
    min-height: 26px;
    margin: 3px;
}
window.app-window button {
    border-radius: 10px;
    transition: background-color 140ms ease, border-color 140ms ease, color 140ms ease;
}
window.app-window button.flat {
    background-color: transparent;
    border: 1px solid transparent;
}
window.app-window button.flat:hover {
    background-color: rgba(47, 103, 164, 0.22);
    border-color: rgba(75, 141, 212, 0.26);
}
window.app-window button.pill {
    border-radius: 999px;
    padding: 7px 15px;
    font-weight: 650;
}
window.app-window button.suggested-action {
    background-image: linear-gradient(to bottom, #2c63a2, #1f4b80);
    border: 1px solid #3d78bd;
    box-shadow: 0 3px 12px rgba(12, 35, 66, 0.45);
    font-weight: 650;
}
window.app-window button.suggested-action:hover {
    background-image: linear-gradient(to bottom, #3875ba, #275a96);
    border-color: #5a9be6;
}
window.app-window button.suggested-action:active {
    background-image: linear-gradient(to bottom, #24558f, #183e6c);
}
window.app-window entry,
window.app-window spinbutton,
window.app-window dropdown > button,
window.app-window combobox > box > button {
    background-color: #0a111a;
    border: 1px solid #22354d;
    border-radius: 10px;
    box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.25);
}
window.app-window entry:focus-within,
window.app-window spinbutton:focus-within {
    border-color: #4b8dd4;
    box-shadow: 0 0 0 2px rgba(75, 141, 212, 0.22);
}
window.app-window preferencesgroup list,
window.app-window preferencesgroup list.boxed-list {
    border-radius: 14px;
    box-shadow: 0 4px 18px rgba(0, 0, 0, 0.22);
}
window.app-window preferencesgroup row {
    padding-top: 10px;
    padding-bottom: 10px;
}
window.app-window .clippiz-settings-tabs {
    background-color: rgba(11, 18, 28, 0.78);
    border: 1px solid #1c2d43;
    border-radius: 14px;
    padding: 4px;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.22);
}
window.app-window .clippiz-settings-tabs .settings-tab {
    border-radius: 10px;
    padding: 5px 10px;
    background-color: transparent;
    border: 1px solid transparent;
    color: #aebfd4;
    font-weight: 550;
    box-shadow: none;
}
window.app-window .clippiz-settings-tabs .settings-tab:hover {
    background-color: rgba(47, 103, 164, 0.18);
    border-color: rgba(75, 141, 212, 0.22);
    color: #e4eefb;
}
window.app-window .clippiz-settings-tabs .settings-tab:checked {
    background-image: linear-gradient(to bottom, #23558f, #1a4273);
    border-color: #4b8dd4;
    color: #ffffff;
    box-shadow: 0 3px 10px rgba(10, 30, 55, 0.48);
}
window.app-window .clippiz-settings-tabs .settings-tab image {
    color: #6ea8e0;
}
window.app-window .clippiz-settings-tabs .settings-tab:checked image {
    color: #ffffff;
}
window.app-window switch:checked {
    background-image: linear-gradient(to bottom, #2c63a2, #1f4b80);
    border-color: #3d78bd;
}
window.app-window checkbutton check:checked {
    background-image: linear-gradient(to bottom, #2c63a2, #1f4b80);
    border-color: #3d78bd;
}
window.app-window scrollbar slider {
    background-color: rgba(111, 145, 186, 0.45);
    border-radius: 999px;
}
window.app-window scrollbar slider:hover {
    background-color: rgba(90, 155, 230, 0.78);
}
tooltip {
    background-color: #101923;
    color: #e7eef8;
    border: 1px solid #2a415d;
    border-radius: 8px;
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
    padding: 6px 8px;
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
        window_bg = (
            f'linear-gradient(155deg, {bg_alt} 0%, {bg} 48%, {bg_dark} 100%), '
            f'url("{uri}")'
        )
        window_bg_extra = "\n    background-size: cover;\n    background-position: center;"
    else:
        window_bg = f"linear-gradient(155deg, {bg_alt} 0%, {bg} 48%, {bg_dark} 100%)"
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
    background-image: linear-gradient(to bottom, {header}, {bg});
    border-bottom-color: {border};
    color: {text};
}}
window.app-window headerbar.app-header windowcontrols button {{
    color: {muted};
}}
window.app-window headerbar.app-header windowcontrols button:hover {{
    background-color: {surface_hover};
}}
.app-header-title, .player-title, .library-title, .clip-name,
.selection-count, .player-time, .category-section-title {{
    color: {text};
}}
.category-section-title {{
    background-color: #eef4fc;
    color: #0a1018;
}}
.library-subtitle, .clip-meta, .dim, .player-info, .player-loading-label,
.category-section-count, .status-dot.stopped, .status-dot.offline {{
    color: {muted};
}}
.library-eyebrow, .filter-label {{
    color: {accent_bright};
}}
window.app-window button {{
    color: {text};
}}
window.app-window button.flat:hover {{
    background-color: {tc.rgba(accent, 0.22)};
    border-color: {tc.rgba(accent_bright, 0.28)};
}}
window.app-window button.suggested-action,
.clip-actions button.clip-play-btn,
.player-play-button {{
    background-image: linear-gradient(to bottom, {accent_bright}, {accent_dark});
    border-color: {accent_bright};
    color: {accent_text};
    box-shadow: 0 3px 12px {tc.rgba(accent_dark, 0.42)};
}}
window.app-window button.suggested-action:hover,
.clip-actions button.clip-play-btn:hover,
.player-play-button:hover {{
    background-image: linear-gradient(to bottom, {tc.lighten(accent_bright, 0.10)}, {accent});
    border-color: {tc.lighten(accent_bright, 0.18)};
}}
window.app-window button.suggested-action:active {{
    background-image: linear-gradient(to bottom, {accent}, {accent_dark});
}}
window.app-window button.suggested-action:disabled {{
    background-image: none;
    background-color: {tc.blend(surface_alt, bg, 0.35)};
    color: {muted};
}}
.status-bar {{
    background-image: linear-gradient(to right, {surface_alt}, {surface} 55%, {surface_alt});
    border-color: {border};
}}
.status-bar.running {{
    background-image: linear-gradient(to right, {tc.blend(surface, '#2ec27e', 0.12)}, {surface} 55%, {tc.blend(surface, '#2ec27e', 0.08)});
    border-color: {tc.rgba('#2ec27e', 0.42)};
}}
.status-bar.stopped, .status-bar.offline {{
    background-image: linear-gradient(to right, {surface}, {bg} 55%, {surface});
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
.library-count {{
    background-image: linear-gradient(to bottom, {surface_alt}, {surface});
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
    background-image: linear-gradient(180deg, {surface_alt} 0%, {surface} 100%);
    border-color: {border};
    box-shadow: 0 5px 18px {tc.rgba(bg_dark, 0.72)};
}}
.stat-card {{
    background-image: linear-gradient(180deg, {surface_alt} 0%, {surface} 100%);
    border-color: {border};
}}
.stat-caption {{
    color: {accent_bright};
}}
.stat-value {{
    color: {text};
}}
.stat-detail {{
    color: {muted};
}}
.clip-card-recent {{
    border-color: {tc.rgba('#2ec27e', 0.62)};
    box-shadow: 0 0 0 1px {tc.rgba('#2ec27e', 0.16)}, 0 10px 28px {tc.rgba('#081e17', 0.48)};
}}
.clip-card:hover {{
    border-color: {tc.rgba(accent_bright, 0.76)};
    box-shadow: 0 14px 32px {tc.rgba(bg_dark, 0.78)}, 0 0 0 1px {tc.rgba(accent_bright, 0.16)};
}}
.clip-card-selected {{
    border-color: {accent_bright};
    box-shadow: 0 0 0 1px {tc.rgba(accent_bright, 0.88)}, 0 14px 32px {tc.rgba(bg_dark, 0.72)};
}}
.clip-thumb-button, .thumb-placeholder {{
    background-color: {bg_dark};
}}
.clip-actions {{
    background-color: {tc.blend(surface, bg, 0.55)};
    border-color: {tc.rgba(text, 0.06)};
}}
.clip-actions button {{
    color: {muted};
}}
.clip-actions button:hover {{
    background-color: {tc.rgba(accent, 0.34)};
    color: {text};
}}
.clip-actions button.favorite-star {{
    color: #ffd166;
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
    border-color: {tc.rgba(accent_bright, 0.52)};
}}
.category-chip-active {{
    background-image: linear-gradient(to bottom, {accent_bright}, {accent_dark});
    border-color: {accent_bright};
    color: {accent_text};
    box-shadow: 0 3px 12px {tc.rgba(accent_dark, 0.42)};
}}
.category-chip-active image {{
    color: {accent_text};
}}
.selection-bar {{
    background-image: linear-gradient(to right, {accent_soft}, {surface} 55%, {accent_soft});
    border-color: {tc.rgba(accent_bright, 0.52)};
}}
.selection-bar button.selection-action {{
    color: {text};
}}
.selection-bar button.selection-action:hover {{
    background-color: {tc.rgba(accent_bright, 0.28)};
    border-color: {tc.rgba(accent_bright, 0.42)};
}}
.storage-warning {{
    background-color: {tc.rgba('#e5a50a', 0.10)};
    border-color: {tc.rgba('#e5a50a', 0.24)};
}}
window.app-window entry, window.app-window spinbutton,
window.app-window dropdown > button, window.app-window combobox > box > button {{
    background-color: {tc.blend(bg, surface, 0.35)};
    border-color: {border};
    color: {text};
}}
window.app-window entry:focus-within, window.app-window spinbutton:focus-within {{
    border-color: {accent_bright};
    box-shadow: 0 0 0 2px {tc.rgba(accent_bright, 0.22)};
}}
window.app-window preferencesgroup list, window.app-window preferencesgroup list.boxed-list {{
    background-color: {surface};
    border-color: {border};
}}
window.app-window preferencesgroup row:hover {{
    background-color: {surface_hover};
}}
window.app-window preferencesgroup row:selected {{
    background-color: {accent_soft};
}}
window.app-window .clippiz-settings-tabs {{
    background-color: {tc.blend(surface, bg, 0.25)};
    border-color: {border};
}}
window.app-window .clippiz-settings-tabs .settings-tab {{
    color: {muted};
}}
window.app-window .clippiz-settings-tabs .settings-tab:hover {{
    background-color: {tc.rgba(accent, 0.18)};
    color: {text};
}}
window.app-window .clippiz-settings-tabs .settings-tab:checked {{
    background-image: linear-gradient(to bottom, {accent_bright}, {accent_dark});
    border-color: {accent_bright};
    color: {accent_text};
}}
window.app-window .clippiz-settings-tabs .settings-tab image {{
    color: {accent_bright};
}}
window.app-window .clippiz-settings-tabs .settings-tab:checked image {{
    color: {accent_text};
}}
window.app-window switch:checked, window.app-window checkbutton check:checked {{
    background-image: linear-gradient(to bottom, {accent_bright}, {accent_dark});
    border-color: {accent_bright};
}}
@define-color popover_bg_color {surface_alt};
@define-color popover_fg_color {text};
popover.background, popover.menu {{
    background-color: {surface_alt};
}}
popover.background > contents, popover.menu > contents {{
    background-color: transparent;
}}
window.app-window tooltip {{
    background-color: {surface_alt};
}}
.player-root {{
    background-color: transparent;
}}
.player-stage {{
    background-color: {tc.blend(bg, '#000000', 0.45)};
    border-color: {border};
}}
.player-controls {{
    background-image: linear-gradient(180deg, {surface_alt}, {surface});
    border-color: {border};
}}
.player-control-button {{
    color: {text};
}}
.player-control-button:hover {{
    background-color: {tc.rgba(accent, 0.36)};
    border-color: {tc.rgba(accent_bright, 0.30)};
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
    background-color: {tc.rgba(surface_alt, 0.86)};
}}
.player-center-button:hover {{
    background-color: {tc.rgba(accent, 0.94)};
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
