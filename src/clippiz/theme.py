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

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

from . import paths, theme_config  # noqa: E402

LOGO_PATH = Path(__file__).resolve().parent / "assets" / "clippiz.svg"

LINUX_THEME_DEFAULTS = {
    "name": "Default",
    "app_name": "Clippiz",
    "accent": "#355c87",
    "background": "#0d1117",
    "background_alt": "#0c1524",
    "surface": "#151b23",
    "surface_alt": "#1c2430",
    "text": "#e7edf5",
}

_THEME_CSS = b"""
@define-color destructive_bg_color #82363e;
@define-color destructive_color #ec9ca4;
@define-color success_color #82c4a0;
@define-color warning_color #d8b46e;
@define-color error_color #ec9ca4;
@define-color video_bg #080b10;
@define-color video_ink #f0f4f9;
@define-color video_scrim alpha(@video_bg, 0.88);
@define-color video_border alpha(@video_ink, 0.18);

window.app-window {
    background-color: @bg_app;
    color: @ink;
}
window.app-dialog, window.messagedialog, window.dialog {
    border-radius: 8px;
}
window.app-window headerbar {
    min-height: 40px;
    padding: 4px 8px;
    background-color: @bg_panel;
    border-bottom: 1px solid @hairline;
    box-shadow: none;
}
.app-header-title { font-weight: 650; }
.app-logo-frame { border-radius: 6px; }
.mono, .mono-row .subtitle, spinbutton text {
    font-family: monospace;
    font-variant-numeric: tabular-nums;
}
window.app-window button, window.app-window menubutton > button,
window.messagedialog button, window.dialog button, popover button, popover modelbutton {
    min-height: 24px;
    padding: 4px 8px;
    border-radius: 5px;
    border: 1px solid @hairline;
    background-color: @bg_card;
    background-image: none;
    color: @ink;
    box-shadow: none;
    transition: background-color 120ms ease-out, border-color 120ms ease-out,
                color 120ms ease-out, opacity 120ms ease-out;
}
window.app-window button:hover, window.app-window menubutton > button:hover,
window.messagedialog button:hover, window.dialog button:hover,
popover button:hover, popover modelbutton:hover {
    background-color: @hover_fill;
}
window.app-window button.flat, window.app-window menubutton.flat > button,
window.app-window windowcontrols button, popover modelbutton {
    background-color: transparent;
    border-color: transparent;
}
window.app-window button.flat:hover, window.app-window menubutton.flat > button:hover,
window.app-window windowcontrols button:hover, popover modelbutton:hover {
    background-color: @bg_card;
}
window.app-window button:checked, window.app-window button:active,
window.app-window menubutton > button:checked {
    background-color: @selected_fill;
    border-color: @selected_border;
}
window.app-window button.suggested-action, window.messagedialog button.suggested-action,
window.dialog button.suggested-action {
    background-color: @accent_bg_color;
    border-color: @selected_border;
    color: @accent_fg_color;
    font-weight: 650;
}
window.app-window button.suggested-action:hover, window.messagedialog button.suggested-action:hover,
window.dialog button.suggested-action:hover {
    background-color: @accent_hover;
}
window.app-window button.destructive-action, window.messagedialog button.destructive-action,
window.dialog button.destructive-action,
window.app-window windowcontrols button.close:hover {
    background-color: @destructive_bg_color;
    color: white;
}
window.app-window button:disabled, window.app-window menubutton > button:disabled {
    opacity: 0.48;
}
window.app-window button:focus-visible, window.app-window checkbutton:focus-visible,
window.app-window switch:focus-visible, window.app-window scale:focus-visible,
window.app-window row:focus-visible, window.messagedialog button:focus-visible,
window.dialog button:focus-visible,
popover button:focus-visible, popover modelbutton:focus-visible {
    outline: 2px solid @accent_color;
    outline-offset: -2px;
}
window.app-window entry, window.app-window searchentry, window.app-window spinbutton,
window.app-window dropdown > button, window.app-window combobox > box > button {
    min-height: 24px;
    padding: 4px 8px;
    background-color: @bg_app;
    background-image: none;
    border: 1px solid @hairline;
    border-radius: 5px;
    color: @ink;
    box-shadow: none;
    transition: border-color 120ms ease-out;
}
window.app-window entry:focus-within, window.app-window searchentry:focus-within,
window.app-window spinbutton:focus-within {
    border-color: @accent_color;
}
window.app-window checkbutton check, window.app-window switch {
    border-radius: 5px;
    box-shadow: none;
}
window.app-window checkbutton check:checked, window.app-window switch:checked {
    background-color: @accent_bg_color;
    color: @accent_fg_color;
}
/* Preferences and editor dialogs share one surface, divided by rows. */
window.app-dialog preferencespage { background-color: transparent; }
window.app-dialog list.boxed-list {
    background: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
}
window.app-dialog list.boxed-list > row {
    padding: 12px 8px;
    background-color: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
    transition: background-color 120ms ease-out;
}
window.app-dialog list.boxed-list > row + row {
    border-top: 1px solid @hairline;
}
window.app-dialog list.boxed-list > row > box.header {
    min-height: 0;
    padding: 0;
}
window.app-dialog list.boxed-list > row.activatable:hover { background-color: @bg_panel; }
window.app-dialog list.boxed-list > row:selected { background-color: @selected_fill; }
window.app-dialog preferencesgroup > box > box.header { padding-bottom: 8px; }
window.app-dialog preferencesgroup > box > box.header label.heading,
.preference-heading {
    color: @ink_muted;
    text-transform: uppercase;
    font-size: 0.82em;
    font-weight: 650;
    letter-spacing: 0.65px;
}
window.app-dialog preferencesgroup > box > box.header label.dimmed,
window.app-dialog list.boxed-list > row label.subtitle {
    color: @ink_muted;
    opacity: 1;
}
window.app-dialog row.combo > box.header > box.suffixes > listview.inline,
window.app-dialog row.combo > box.header > box.suffixes > listview.inline > row {
    background-color: transparent;
    color: @ink;
}
window.app-dialog row.combo > box.header > box.suffixes image.dropdown-arrow {
    color: @ink_muted;
}
window.app-dialog row.combo popover.menu > contents {
    padding: 4px;
}
window.app-dialog row.combo popover listview > row {
    padding: 8px;
    border-radius: 4px;
}
window.app-dialog row.combo popover listview > row:selected {
    background-color: @selected_fill;
}
window.app-dialog spinbutton {
    padding: 0;
    background-color: @bg_panel;
}
window.app-dialog spinbutton text { padding: 4px 8px; }
window.app-dialog spinbutton button {
    min-width: 18px;
    min-height: 20px;
    padding: 2px 4px;
    border: 0;
    border-left: 1px solid @hairline;
    border-radius: 0;
    background-color: transparent;
}
window.app-dialog spinbutton button:hover { background-color: @hover_fill; }
window.app-dialog switch {
    min-width: 32px;
    min-height: 16px;
    padding: 2px;
    border: 1px solid @hairline;
    border-radius: 9999px;
    background-color: @bg_card;
    box-shadow: none;
    transition: background-color 120ms ease-out, border-color 120ms ease-out;
}
window.app-dialog switch:checked {
    background-color: @accent_bg_color;
    border-color: @selected_border;
}
window.app-dialog switch slider {
    min-width: 14px;
    min-height: 14px;
    border-radius: 9999px;
    background-color: @ink_muted;
    box-shadow: none;
}
window.app-dialog switch:checked slider { background-color: @accent_fg_color; }
window.app-dialog entry.error { border-color: @destructive_color; }
window.app-dialog .hotkey-chip,
window.app-dialog row.hotkey-choice > box.header > box.suffixes > listview.inline {
    background-color: @bg_panel;
    border: 1px solid @hairline;
    border-radius: 4px;
    padding: 3px 8px;
    font-family: monospace;
    font-variant-numeric: tabular-nums;
}
window.app-dialog entry.hotkey-chip:focus-within { border-color: @accent_color; }
window.app-dialog entry.hotkey-chip.error { border-color: @destructive_color; }
window.settings-window { border-radius: 14px; }
window.settings-window button,
window.settings-window entry,
window.settings-window .hotkey-chip,
window.settings-window row.hotkey-choice > box.header > box.suffixes > listview.inline,
window.settings-window row.combo popover listview > row {
    border-radius: 10px;
}
window.settings-window list.boxed-list > row .suffixes button.flat,
window.settings-window row.combo:not(.hotkey-choice) > box.header > .suffixes > listview.inline {
    background-color: @bg_panel;
    border: 1px solid @hairline;
    border-radius: 10px;
}
window.settings-window list.boxed-list > row .suffixes button.flat:hover,
window.settings-window row.combo:not(.hotkey-choice):hover > box.header > .suffixes > listview.inline {
    background-color: @hover_fill;
}
window.settings-window row.combo:not(.hotkey-choice) > box.header > .suffixes > listview.inline {
    padding: 4px 8px;
}
window.settings-window row.combo popover.menu > contents { border-radius: 12px; }
window.settings-window spinbutton {
    border-radius: 12px;
    padding: 2px;
}
window.settings-window spinbutton button {
    min-width: 22px;
    min-height: 22px;
    margin: 2px;
    padding: 0;
    border: 1px solid @hairline;
    border-radius: 11px;
    background-color: @bg_card;
}
window.settings-window spinbutton button:hover {
    background-color: @hover_fill;
    border-color: @selected_border;
}
window.settings-window .clippiz-settings-tabs {
    background-color: @bg_panel;
    border-bottom: 1px solid @hairline;
    padding: 0 12px;
}
window.settings-window button.settings-tab {
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 10px 10px 0 0;
    color: @ink_muted;
    padding: 8px 4px;
}
window.settings-window button.settings-tab:hover { background-color: @bg_card; }
window.settings-window button.settings-tab:checked {
    background-color: transparent;
    border-bottom-color: @accent_color;
    color: @ink;
}
window.messagedialog .message-area {
    background-color: @bg_panel;
    padding: 16px;
}
window.messagedialog .response-area {
    padding: 8px;
    border-top: 1px solid @hairline;
}
window.messagedialog .response-area button:not(.suggested-action) {
    background-color: transparent;
    border-color: transparent;
}
window.messagedialog .response-area button:not(.suggested-action):hover {
    background-color: @bg_card;
}
window.messagedialog .response-area button.destructive-action { color: @destructive_color; }
popover.background { background: transparent; box-shadow: none; }
popover.background > contents, toast {
    background-color: @bg_card;
    border: 1px solid @hairline;
    border-radius: 8px;
    box-shadow: none;
}
popover.background > arrow {
    background-color: @bg_card;
    border-color: @hairline;
    box-shadow: none;
}
window.app-window scrollbar slider { border-radius: 4px; }
tooltip {
    background-color: @bg_card;
    color: @ink;
    border: 1px solid @hairline;
    border-radius: 5px;
    box-shadow: none;
    padding: 4px 8px;
}
.dim { color: @ink_muted; }
.dialog-error { color: @error_color; }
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


def inline_entry_row(title: str) -> tuple[Adw.ActionRow, Gtk.Entry]:
    """A preference label and its editable value on the same line."""
    row = Adw.ActionRow(title=title)
    entry = Gtk.Entry(width_chars=18, max_width_chars=24, valign=Gtk.Align.CENTER)
    entry.update_property([Gtk.AccessibleProperty.LABEL], [title])
    row.add_suffix(entry)
    return row, entry


def inline_combo_row(value_width: int = 20) -> Adw.ComboRow:
    """Keep a string choice legible in the row without widening its popup."""
    row = Adw.ComboRow()
    row.set_list_factory(row.get_factory())
    factory = Gtk.SignalListItemFactory()

    def setup(_factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        item.set_child(Gtk.Label(
            xalign=1.0, single_line_mode=True, ellipsize=Pango.EllipsizeMode.END,
            width_chars=value_width, max_width_chars=value_width,
        ))

    def bind(_factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        value = item.get_item().get_string()
        label = item.get_child()
        label.set_label(value)
        label.set_tooltip_text(value)

    factory.connect("setup", setup)
    factory.connect("bind", bind)
    row.set_factory(factory)
    return row


def active_icon_path() -> Path:
    icon = str(active_theme().get("icon_path") or "")
    if icon:
        candidate = Path(icon)
        if candidate.is_file():
            return candidate
    return LOGO_PATH


def _dynamic_theme_css(p: dict[str, Any]) -> str:
    # Gtk named colors serve as the shared surface tokens on GTK versions
    # that predate support for CSS custom properties.
    background_image = p["background_image"]
    image_css = ""
    if background_image:
        uri = Path(background_image).as_uri()
        image_css = f"""
window.app-window {{
    background-image: url("{uri}");
    background-size: cover;
    background-position: center;
}}
"""
    return f"""
@define-color bg_app {p["background"]};
@define-color bg_panel {p["surface"]};
@define-color bg_card {p["surface_alt"]};
@define-color ink {p["text"]};
@define-color ink_muted {p["muted"]};
@define-color hairline {p["border"]};
@define-color hover_fill {p["surface_hover"]};
@define-color selected_fill mix(@bg_card, @accent_bg_color, 0.30);
@define-color selected_border mix(@hairline, @accent_color, 0.55);
@define-color accent_hover mix(@accent_bg_color, @accent_color, 0.28);
@define-color window_bg_color @bg_app;
@define-color window_fg_color @ink;
@define-color view_bg_color @bg_app;
@define-color view_fg_color @ink;
@define-color headerbar_bg_color @bg_panel;
@define-color headerbar_backdrop_color @bg_panel;
@define-color headerbar_fg_color @ink;
@define-color headerbar_border_color @hairline;
@define-color sidebar_bg_color @bg_panel;
@define-color sidebar_fg_color @ink;
@define-color card_bg_color @bg_card;
@define-color card_fg_color @ink;
@define-color dialog_bg_color @bg_panel;
@define-color dialog_fg_color @ink;
@define-color popover_bg_color @bg_card;
@define-color popover_fg_color @ink;
@define-color accent_bg_color {p["accent"]};
@define-color accent_fg_color {p["accent_text"]};
@define-color accent_color {p["accent_bright"]};
{image_css}"""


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
            provider.load_from_data(css.encode("utf-8"), -1)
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
    if _dynamic_provider is None:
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
