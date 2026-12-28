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

from gi.repository import Adw, Gdk, GdkPixbuf, Gtk  # noqa: E402

LOGO_PATH = Path(__file__).resolve().parent / "assets" / "clippiz.svg"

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
window.app-window .background {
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
window.app-window .clippiz-settings-tabs image {
    color: #2f69ad;
}
"""

_theme_installed = False


def install_theme() -> None:
    """Install the app-wide dark palette/CSS and force dark widgets."""
    global _theme_installed
    try:
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    except Exception:  # noqa: BLE001 - theme forcing is cosmetic
        pass
    if _theme_installed:
        return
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
            str(LOGO_PATH), size, size, True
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
