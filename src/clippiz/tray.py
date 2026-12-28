"""System tray integration for Clippiz (StatusNotifierItem over D-Bus).

The tray icon is owned by the background capture daemon, so it stays visible
when the gallery window is closed and while recording is stopped.  It uses the
standard KDE/freedesktop StatusNotifierItem protocol (supported by Quickshell,
KDE Plasma, Waybar, etc.) because GTK4 has no built-in tray API.

When capture is running the icon includes a green status dot; otherwise the
plain Clippiz symbol is shown.  Clicking the icon opens the gallery.
"""

from __future__ import annotations

import logging
import math
import os
import threading
from typing import Any, Callable, Optional

import cairo
import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

log = logging.getLogger("clippiz.tray")

IFACE = "org.kde.StatusNotifierItem"
OBJECT_PATH = "/StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
MENU_OBJECT_PATH = "/MenuBar"
MENU_ITEM_OPEN = 1
MENU_ITEM_SEPARATOR = 2
MENU_ITEM_QUIT = 3
MENU_ITEM_SAVE = 4
MENU_ITEM_CAPTURE = 5
MENU_ITEM_SEPARATOR2 = 6
MENU_ITEM_OPEN_FOLDER = 7
MENU_ITEM_SAVE_LAST = 8
MENU_ITEM_SAVE_30 = 9
MENU_ITEM_SAVE_60 = 10
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_IFACE = "org.kde.StatusNotifierWatcher"
TRAY_ENABLED = os.environ.get("CLIPPIZ_NO_TRAY", "0").lower() not in (
    "1",
    "true",
    "yes",
    "on",
)
ICON_SIZES = (16, 22, 24, 32, 48, 64)

_SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
"""


_MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
  </interface>
</node>
"""


def _rounded_rect(cr: Any, x: float, y: float, width: float, height: float, radius: float) -> None:
    cr.new_sub_path()
    cr.arc(x + width - radius, y + radius, radius, -math.pi / 2.0, 0.0)
    cr.arc(x + width - radius, y + height - radius, radius, 0.0, math.pi / 2.0)
    cr.arc(x + radius, y + height - radius, radius, math.pi / 2.0, math.pi)
    cr.arc(x + radius, y + radius, radius, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _render_pixmap(size: int, recording: bool) -> bytes:
    """Render a tray icon at *size* and return big-endian ARGB32 bytes."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    scale = size / 64.0
    cr.scale(scale, scale)

    # App symbol: rounded dark tile.
    gradient = cairo.LinearGradient(0.0, 0.0, 64.0, 64.0)
    gradient.add_color_stop_rgb(0.0, 0.188, 0.204, 0.310)
    gradient.add_color_stop_rgb(1.0, 0.059, 0.067, 0.118)
    cr.set_source(gradient)
    _rounded_rect(cr, 4.0, 4.0, 56.0, 56.0, 14.0)
    cr.fill()
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.16)
    cr.set_line_width(1.6)
    _rounded_rect(cr, 4.8, 4.8, 54.4, 54.4, 13.2)
    cr.stroke()

    # Ring and play glyph.
    gold = cairo.LinearGradient(0.0, 12.0, 0.0, 48.0)
    gold.add_color_stop_rgb(0.0, 1.0, 0.820, 0.400)
    gold.add_color_stop_rgb(1.0, 0.957, 0.467, 0.231)
    cr.set_source(gold)
    cr.arc(32.0, 29.0, 18.5, 0.0, 2.0 * math.pi)
    cr.fill()
    cr.set_source_rgb(0.082, 0.094, 0.141)
    cr.arc(32.0, 29.0, 13.0, 0.0, 2.0 * math.pi)
    cr.fill()
    cr.set_source_rgb(1.0, 1.0, 1.0)
    cr.set_line_width(2.2)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(27.0, 20.5)
    cr.line_to(42.0, 29.0)
    cr.line_to(27.0, 37.5)
    cr.close_path()
    cr.fill_preserve()
    cr.stroke()

    if recording:
        # Green recording dot with a dark cut-out border, bottom-right.
        cr.set_source_rgb(0.043, 0.051, 0.071)
        cr.arc(51.0, 51.0, 12.0, 0.0, 2.0 * math.pi)
        cr.fill()
        cr.set_source_rgb(0.180, 0.761, 0.494)
        cr.arc(51.0, 51.0, 9.0, 0.0, 2.0 * math.pi)
        cr.fill()

    surface.flush()
    stride = surface.get_stride()
    raw = bytes(surface.get_data())
    out = bytearray(size * size * 4)
    idx = 0
    for y in range(size):
        row = y * stride
        for x in range(size):
            p = row + x * 4
            b = raw[p]
            g = raw[p + 1]
            r = raw[p + 2]
            a = raw[p + 3]
            if a and a != 255:
                # Cairo uses premultiplied alpha; SNI wants straight ARGB32.
                r = min(255, (r * 255 + a // 2) // a)
                g = min(255, (g * 255 + a // 2) // a)
                b = min(255, (b * 255 + a // 2) // a)
            # Network byte order ARGB32 -> A, R, G, B bytes.
            out[idx] = a
            out[idx + 1] = r
            out[idx + 2] = g
            out[idx + 3] = b
            idx += 4
    return bytes(out)


_pixmaps_plain: Optional[list[tuple[int, int, bytes]]] = None
_pixmaps_recording: Optional[list[tuple[int, int, bytes]]] = None
_pixmap_lock = threading.Lock()


def tray_pixmaps(recording: bool) -> list[tuple[int, int, bytes]]:
    """Return cached SNI IconPixmap entries for the plain/recording icon."""
    global _pixmaps_plain, _pixmaps_recording
    with _pixmap_lock:
        if recording:
            if _pixmaps_recording is None:
                _pixmaps_recording = [
                    (size, size, _render_pixmap(size, True))
                    for size in ICON_SIZES
                ]
            return list(_pixmaps_recording)
        if _pixmaps_plain is None:
            _pixmaps_plain = [
                (size, size, _render_pixmap(size, False))
                for size in ICON_SIZES
            ]
        return list(_pixmaps_plain)


class TrayService:
    """StatusNotifierItem living in the daemon's background process.

    The D-Bus service runs a GLib main loop on its own thread so the daemon's
    capture loop and Unix socket server stay independent.  If the session bus
    or a StatusNotifierWatcher is unavailable, the daemon keeps working
    normally; the item re-registers when a watcher appears later.
    """

    def __init__(
        self,
        on_activate: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
        on_save: Optional[Callable[[], None]] = None,
        on_toggle_capture: Optional[Callable[[], None]] = None,
        on_save_seconds: Optional[Callable[[int], None]] = None,
        on_open_folder: Optional[Callable[[], None]] = None,
    ) -> None:
        self._on_activate = on_activate
        self._on_quit = on_quit
        self._on_save = on_save
        self._on_toggle_capture = on_toggle_capture
        self._on_save_seconds = on_save_seconds
        self._on_open_folder = on_open_folder
        self._service_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._loop = GLib.MainLoop()
        self._conn: Optional[Gio.DBusConnection] = None
        self._registration_id = 0
        self._menu_registration_id = 0
        self._menu_revision = 1
        self._watcher_watch_id = 0
        self._register_retry_id = 0
        self._registered = False
        self._stopping = False
        self._state = "stopped"
        self._title = "Clippiz"
        self._description = "Capture stopped"
        self._last_clip = ""
        self._recording = False
        self._update_scheduled = False
        self._sni_info = Gio.DBusNodeInfo.new_for_xml(_SNI_XML).interfaces[0]
        self._menu_info = Gio.DBusNodeInfo.new_for_xml(_MENU_XML).interfaces[0]

    # ---------------------------------------------------------------- public
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="bm-tray", daemon=True)
        self._thread.start()

    def set_capture_state(self, state: str, message: str = "") -> None:
        recording = state == "running"
        if state == "running":
            title = "Clippiz — Recording"
            description = message or "Capturing the replay buffer"
        elif state == "stopped":
            title = "Clippiz — Stopped"
            description = "Recording is stopped"
        elif state == "starting":
            title = "Clippiz — Starting"
            description = message or "Waiting for the screen picker"
        elif state == "error":
            title = "Clippiz — Capture error"
            description = message or "Capture failed"
        else:
            title = "Clippiz"
            description = message or state
        with self._lock:
            changed = (
                recording != self._recording
                or title != self._title
                or description != self._description
            )
            self._state = state
            self._recording = recording
            self._title = title
            self._description = description
            thread = self._thread
        if changed and thread is not None and thread.is_alive() and not self._stopping:
            self._schedule_update()

    def set_last_clip(self, name: str) -> None:
        """Show the most recent clip name in the tray tooltip."""
        cleaned = str(name or "").strip()
        with self._lock:
            if cleaned == self._last_clip:
                return
            self._last_clip = cleaned
            thread = self._thread
        if thread is not None and thread.is_alive() and not self._stopping:
            self._schedule_update()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            self._registered = False
        try:
            self._loop.quit()
        except Exception:  # noqa: BLE001
            pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    # ------------------------------------------------------------- main loop
    def _run(self) -> None:
        conn: Optional[Gio.DBusConnection] = None
        try:
            if self._stopping:
                return
            try:
                address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
            except GLib.Error as exc:
                log.debug("Tray unavailable: no session bus (%s)", exc)
                return
            if not address:
                return
            conn = Gio.DBusConnection.new_for_address_sync(
                address,
                Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                None,
                None,
            )
            if self._stopping:
                return
            self._conn = conn
            self._registration_id = conn.register_object(
                OBJECT_PATH,
                self._sni_info,
                self._on_method_call,
                self._on_get_property,
                None,
            )
            self._menu_registration_id = conn.register_object(
                MENU_OBJECT_PATH,
                self._menu_info,
                self._on_menu_method_call,
                self._on_menu_get_property,
                None,
            )
            reply = conn.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "RequestName",
                GLib.Variant("(su)", (self._service_name, 0)),
                GLib.VariantType.new("(u)"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            code = reply.unpack()[0] if reply is not None else 0
            if code not in (1, 4):
                log.debug("Tray bus name not acquired (code %s)", code)
                return
            self._registered = True
            self._watcher_watch_id = Gio.bus_watch_name_on_connection(
                conn,
                WATCHER_NAME,
                Gio.BusNameWatcherFlags.NONE,
                self._on_watcher_appeared,
                self._on_watcher_vanished,
            )
            log.info("Tray service registered as %s", self._service_name)
            if not self._stopping:
                self._loop.run()
        except GLib.Error as exc:
            log.debug("Tray service unavailable: %s", exc)
        except Exception as exc:  # noqa: BLE001 - tray must never break capture
            log.debug("Tray service error: %r", exc)
        finally:
            self._cleanup(conn)

    def _cleanup(self, conn: Optional[Gio.DBusConnection]) -> None:
        self._registered = False
        with self._lock:
            self._registered = False
        if conn is not None:
            if self._register_retry_id:
                try:
                    GLib.source_remove(self._register_retry_id)
                except Exception:  # noqa: BLE001
                    pass
                self._register_retry_id = 0
            if self._watcher_watch_id:
                try:
                    Gio.bus_unwatch_name(self._watcher_watch_id)
                except Exception:  # noqa: BLE001
                    pass
                self._watcher_watch_id = 0
            if self._registration_id:
                try:
                    conn.unregister_object(self._registration_id)
                except Exception:  # noqa: BLE001
                    pass
                self._registration_id = 0
            if self._menu_registration_id:
                try:
                    conn.unregister_object(self._menu_registration_id)
                except Exception:  # noqa: BLE001
                    pass
                self._menu_registration_id = 0
            try:
                conn.call_sync(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "ReleaseName",
                    GLib.Variant("(s)", (self._service_name,)),
                    GLib.VariantType.new("(u)"),
                    Gio.DBusCallFlags.NONE,
                    500,
                    None,
                )
            except Exception:  # noqa: BLE001
                pass
            try:
                conn.close_sync(None)
            except Exception:  # noqa: BLE001
                pass
        self._conn = None

    # ---------------------------------------------------------- watcher logic
    def _on_watcher_appeared(
        self, _conn: Gio.DBusConnection, _name: str, _owner: str
    ) -> None:
        self._register_with_watcher()

    def _on_watcher_vanished(self, _conn: Gio.DBusConnection, _name: str) -> None:
        log.debug("StatusNotifierWatcher disappeared; waiting for it to reappear")

    def _register_with_watcher(self) -> None:
        conn = self._conn
        if conn is None or self._stopping:
            return
        try:
            conn.call(
                WATCHER_NAME,
                WATCHER_PATH,
                WATCHER_IFACE,
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self._service_name,)),
                GLib.VariantType.new("()"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
                self._on_registered,
                None,
            )
        except GLib.Error as exc:
            log.debug("Could not register tray item: %s", exc)
            self._schedule_retry()

    def _on_registered(
        self, conn: Gio.DBusConnection, result: Gio.AsyncResult, _data: Any
    ) -> None:
        try:
            conn.call_finish(result)
            log.info("Registered tray item with StatusNotifierWatcher")
        except GLib.Error as exc:
            log.debug("Tray registration failed: %s", exc)
            self._schedule_retry()

    def _schedule_retry(self) -> None:
        if self._stopping or self._register_retry_id:
            return
        self._register_retry_id = GLib.timeout_add(2000, self._retry_register)

    def _retry_register(self) -> bool:
        self._register_retry_id = 0
        if self._stopping:
            return False
        self._register_with_watcher()
        return False

    # ------------------------------------------------------------ properties
    def _on_method_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        method_name: str,
        _parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method_name in ("Activate", "SecondaryActivate"):
            callback = self._on_activate
            if callback is not None:
                try:
                    callback()
                except Exception as exc:  # noqa: BLE001
                    log.debug("Tray activate callback failed: %s", exc)
        invocation.return_value(None)

    # ----------------------------------------------------------- DBusMenu
    def _menu_properties_for_item(self, item_id: int) -> dict[str, GLib.Variant]:
        if item_id == 0:
            return {
                "children-display": GLib.Variant("s", "submenu"),
                "visible": GLib.Variant("b", True),
            }
        if item_id in (MENU_ITEM_SEPARATOR, MENU_ITEM_SEPARATOR2):
            return {
                "type": GLib.Variant("s", "separator"),
                "visible": GLib.Variant("b", True),
            }
        if item_id == MENU_ITEM_SAVE_LAST:
            return {
                "children-display": GLib.Variant("s", "submenu"),
                "label": GLib.Variant("s", "Save last"),
                "visible": GLib.Variant("b", True),
            }
        with self._lock:
            state = self._state
        enabled = True
        if item_id == MENU_ITEM_OPEN:
            label = "Open Clippiz"
        elif item_id == MENU_ITEM_SAVE:
            label = "Save Clip"
            enabled = state == "running"
        elif item_id == MENU_ITEM_SAVE_30:
            label = "Save last 30 seconds"
            enabled = state == "running"
        elif item_id == MENU_ITEM_SAVE_60:
            label = "Save last 60 seconds"
            enabled = state == "running"
        elif item_id == MENU_ITEM_CAPTURE:
            label = "Stop Capture" if state in ("running", "starting") else "Start Capture"
        elif item_id == MENU_ITEM_OPEN_FOLDER:
            label = "Open clips folder"
        elif item_id == MENU_ITEM_QUIT:
            label = "Quit Clippiz"
        else:
            return {}
        return {
            "type": GLib.Variant("s", "standard"),
            "label": GLib.Variant("s", label),
            "enabled": GLib.Variant("b", enabled),
            "visible": GLib.Variant("b", True),
        }

    @staticmethod
    def _menu_children_for_item(item_id: int) -> list[int]:
        if item_id == 0:
            return [
                MENU_ITEM_OPEN,
                MENU_ITEM_SEPARATOR,
                MENU_ITEM_SAVE,
                MENU_ITEM_SAVE_LAST,
                MENU_ITEM_CAPTURE,
                MENU_ITEM_OPEN_FOLDER,
                MENU_ITEM_SEPARATOR2,
                MENU_ITEM_QUIT,
            ]
        if item_id == MENU_ITEM_SAVE_LAST:
            return [MENU_ITEM_SAVE_30, MENU_ITEM_SAVE_60]
        return []

    def _filter_menu_props(
        self, props: dict[str, GLib.Variant], names: Any
    ) -> dict[str, GLib.Variant]:
        wanted = {str(name) for name in (names or [])}
        if not wanted:
            return props
        return {key: value for key, value in props.items() if key in wanted}

    def _menu_layout_node(
        self, item_id: int, depth: int, names: Any
    ) -> tuple[int, dict[str, GLib.Variant], list[GLib.Variant]]:
        props = self._filter_menu_props(
            self._menu_properties_for_item(item_id), names
        )
        children: list[GLib.Variant] = []
        if depth != 0:
            for child_id in self._menu_children_for_item(item_id):
                child_depth = -1 if depth < 0 else depth - 1
                children.append(
                    GLib.Variant(
                        "(ia{sv}av)",
                        self._menu_layout_node(child_id, child_depth, names),
                    )
                )
        return (item_id, props, children)

    def _on_menu_method_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        _interface_name: str,
        method_name: str,
        parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        try:
            if method_name == "GetLayout":
                parent_id, depth, names = parameters.unpack()
                node = self._menu_layout_node(int(parent_id), int(depth), names)
                invocation.return_value(
                    GLib.Variant("(u(ia{sv}av))", (self._menu_revision, node))
                )
                return
            if method_name == "GetGroupProperties":
                ids, names = parameters.unpack()
                result = []
                for raw_id in ids:
                    item_id = int(raw_id)
                    props = self._filter_menu_props(
                        self._menu_properties_for_item(item_id), names
                    )
                    if props:
                        result.append((item_id, props))
                invocation.return_value(GLib.Variant("(a(ia{sv}))", (result,)))
                return
            if method_name == "GetProperty":
                item_id, name = parameters.unpack()
                props = self._menu_properties_for_item(int(item_id))
                value = props.get(str(name), GLib.Variant("s", ""))
                invocation.return_value(GLib.Variant("(v)", (value,)))
                return
            if method_name == "Event":
                item_id, event_id, _data, _timestamp = parameters.unpack()
                if str(event_id) == "clicked":
                    self._handle_menu_click(int(item_id))
                invocation.return_value(None)
                return
            if method_name == "EventGroup":
                events = parameters.unpack()[0]
                for event in events or []:
                    try:
                        item_id, event_id = int(event[0]), str(event[1])
                        if event_id == "clicked":
                            self._handle_menu_click(item_id)
                    except Exception:  # noqa: BLE001
                        continue
                invocation.return_value(GLib.Variant("(ai)", ([],)))
                return
            if method_name == "AboutToShow":
                invocation.return_value(GLib.Variant("(b)", (False,)))
                return
            if method_name == "AboutToShowGroup":
                invocation.return_value(GLib.Variant("(aiai)", ([], [])))
                return
            invocation.return_value(None)
        except Exception as exc:  # noqa: BLE001 - menu must not crash tray
            log.debug("DBusMenu method %s failed: %r", method_name, exc)
            try:
                invocation.return_value(None)
            except Exception:
                pass

    def _on_menu_get_property(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        interface_name: str,
        property_name: str,
    ) -> Optional[GLib.Variant]:
        if interface_name != MENU_IFACE:
            return None
        if property_name == "Version":
            return GLib.Variant("u", 3)
        if property_name == "TextDirection":
            return GLib.Variant("s", "ltr")
        if property_name == "Status":
            return GLib.Variant("s", "normal")
        if property_name == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _handle_menu_click(self, item_id: int) -> None:
        callback: Optional[Callable[[], None]] = None
        if item_id == MENU_ITEM_OPEN:
            callback = self._on_activate
        elif item_id == MENU_ITEM_SAVE:
            callback = self._on_save
        elif item_id == MENU_ITEM_SAVE_30:
            callback = (
                (lambda: self._on_save_seconds(30))
                if self._on_save_seconds is not None
                else None
            )
        elif item_id == MENU_ITEM_SAVE_60:
            callback = (
                (lambda: self._on_save_seconds(60))
                if self._on_save_seconds is not None
                else None
            )
        elif item_id == MENU_ITEM_CAPTURE:
            callback = self._on_toggle_capture
        elif item_id == MENU_ITEM_OPEN_FOLDER:
            callback = self._on_open_folder
        elif item_id == MENU_ITEM_QUIT:
            callback = self._on_quit
        else:
            callback = None
        if callback is None:
            return
        try:
            callback()
        except Exception as exc:  # noqa: BLE001
            log.debug("Tray menu action failed: %s", exc)

    def _property_values(self) -> dict[str, GLib.Variant]:
        with self._lock:
            recording = self._recording
            title = self._title
            description = self._description
            last_clip = self._last_clip
            registered = self._registered
            stopping = self._stopping
        if last_clip:
            description = f"{description} · Last clip: {last_clip}"
        pixmaps = tray_pixmaps(recording)
        status = "Active" if (registered and not stopping) else "Passive"
        return {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "clippiz"),
            "Title": GLib.Variant("s", title),
            "Status": GLib.Variant("s", status),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", ""),
            "IconPixmap": GLib.Variant("a(iiay)", pixmaps),
            "OverlayIconName": GLib.Variant("s", ""),
            "OverlayIconPixmap": GLib.Variant("a(iiay)", []),
            "AttentionIconName": GLib.Variant("s", ""),
            "AttentionIconPixmap": GLib.Variant("a(iiay)", []),
            "AttentionMovieName": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], title, description)),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", MENU_OBJECT_PATH),
        }

    def _on_get_property(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        interface_name: str,
        property_name: str,
    ) -> Optional[GLib.Variant]:
        if interface_name != IFACE:
            return None
        values = self._property_values()
        return values.get(property_name)

    # --------------------------------------------------------------- updates
    def _schedule_update(self) -> None:
        with self._lock:
            if self._update_scheduled:
                return
            self._update_scheduled = True
        try:
            GLib.idle_add(self._emit_updates)
        except Exception:  # noqa: BLE001
            with self._lock:
                self._update_scheduled = False

    def _emit_updates(self) -> bool:
        with self._lock:
            self._update_scheduled = False
            conn = self._conn
            registered = self._registered
        if conn is None or not registered or self._stopping:
            return False
        try:
            values = self._property_values()
            changed = {
                "IconPixmap": values["IconPixmap"],
                "Title": values["Title"],
                "ToolTip": values["ToolTip"],
                "Status": values["Status"],
            }
            conn.emit_signal(
                None,
                OBJECT_PATH,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                GLib.Variant("(sa{sv}as)", (IFACE, changed, [])),
            )
            conn.emit_signal(None, OBJECT_PATH, IFACE, "NewIcon", None)
            conn.emit_signal(None, OBJECT_PATH, IFACE, "NewTitle", None)
            conn.emit_signal(None, OBJECT_PATH, IFACE, "NewToolTip", None)
            conn.emit_signal(
                None,
                OBJECT_PATH,
                IFACE,
                "NewStatus",
                GLib.Variant("(s)", (values["Status"].get_string(),)),
            )
            with self._lock:
                self._menu_revision += 1
                revision = self._menu_revision
                state = self._state
            conn.emit_signal(
                None,
                MENU_OBJECT_PATH,
                MENU_IFACE,
                "LayoutUpdated",
                GLib.Variant("(ui)", (revision, 0)),
            )
            capture_label = (
                "Stop Capture"
                if state in ("running", "starting")
                else "Start Capture"
            )
            conn.emit_signal(
                None,
                MENU_OBJECT_PATH,
                MENU_IFACE,
                "ItemsPropertiesUpdated",
                GLib.Variant(
                    "(a(ia{sv})a(ias))",
                    (
                        [
                            (
                                MENU_ITEM_SAVE,
                                {"enabled": GLib.Variant("b", state == "running")},
                            ),
                            (
                                MENU_ITEM_SAVE_LAST,
                                {"enabled": GLib.Variant("b", state == "running")},
                            ),
                            (
                                MENU_ITEM_SAVE_30,
                                {"enabled": GLib.Variant("b", state == "running")},
                            ),
                            (
                                MENU_ITEM_SAVE_60,
                                {"enabled": GLib.Variant("b", state == "running")},
                            ),
                            (
                                MENU_ITEM_CAPTURE,
                                {"label": GLib.Variant("s", capture_label)},
                            ),
                        ],
                        [],
                    ),
                ),
            )
        except (GLib.Error, Exception) as exc:  # noqa: BLE001
            log.debug("Could not emit tray update: %s", exc)
        return False
