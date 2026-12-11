"""Read XInput2 touch events for one Tk canvas on X11 or Xwayland."""

import ctypes as C
from tkinter import READABLE


TOUCH_EVENTS = {18: "begin", 19: "update", 20: "end"}
GENERIC_EVENT = 35
DISPLAY = C.c_void_p
WINDOW = C.c_ulong
INT = C.c_int
ERROR_HANDLER = C.CFUNCTYPE(INT, DISPLAY, C.c_void_p)


class Mask(C.Structure):
    _fields_ = [("device", INT), ("length", INT), ("bits", C.POINTER(C.c_ubyte))]


class Cookie(C.Structure):
    _fields_ = [("type", INT), ("serial", C.c_ulong), ("send_event", INT), ("display", DISPLAY),
                ("extension", INT), ("event_type", INT), ("cookie", C.c_uint), ("data", C.c_void_p)]


class Event(C.Union):
    _fields_ = [("cookie", Cookie), ("padding", C.c_long * 24)]


class TouchData(C.Structure):
    # XIDeviceEvent prefix through the window-relative coordinates.
    _fields_ = [("type", INT), ("serial", C.c_ulong), ("send_event", INT), ("display", DISPLAY),
                ("extension", INT), ("event_type", INT), ("timestamp", C.c_ulong), ("device", INT),
                ("source", INT), ("contact", INT), ("root", WINDOW), ("event", WINDOW), ("child", WINDOW),
                ("root_x", C.c_double), ("root_y", C.c_double), ("x", C.c_double), ("y", C.c_double)]


def function(library, name, result, *arguments):
    method = getattr(library, name)
    method.restype = result
    method.argtypes = arguments
    return method


class TouchInput:
    def __init__(self, widget, callback):
        x11, xi = C.CDLL("libX11.so.6"), C.CDLL("libXi.so.6")
        self.widget, self.callback = widget, callback
        self.xclose = function(x11, "XCloseDisplay", INT, DISPLAY)
        self.pending = function(x11, "XPending", INT, DISPLAY)
        self.next_event = function(x11, "XNextEvent", INT, DISPLAY, C.POINTER(Event))
        self.event_data = function(x11, "XGetEventData", INT, DISPLAY, C.POINTER(Cookie))
        self.free_data = function(x11, "XFreeEventData", None, DISPLAY, C.POINTER(Cookie))
        self.display = function(x11, "XOpenDisplay", DISPLAY, C.c_char_p)(widget.winfo_screen().encode())
        if not self.display:
            raise OSError("Could not connect to the X display")
        try:
            self.select(widget, x11, xi)
        except (OSError, AttributeError):
            self.xclose(self.display)
            raise

    def select(self, widget, x11, xi):
        int_ptr = C.POINTER(INT)
        opcode, event_base, error_base = INT(), INT(), INT()
        query = function(x11, "XQueryExtension", INT, DISPLAY, C.c_char_p, int_ptr, int_ptr, int_ptr)
        if not query(self.display, b"XInputExtension", C.byref(opcode), C.byref(event_base), C.byref(error_base)):
            raise OSError("XInput is unavailable")
        self.opcode = opcode.value
        major, minor = INT(2), INT(2)
        version = function(xi, "XIQueryVersion", INT, DISPLAY, int_ptr, int_ptr)
        if version(self.display, C.byref(major), C.byref(minor)) or (major.value, minor.value) < (2, 2):
            raise OSError("XInput 2.2 touch support is unavailable")
        bits = (C.c_ubyte * 3)()
        for event_type in TOUCH_EVENTS:
            bits[event_type // 8] |= 1 << (event_type % 8)
        mask = Mask(1, len(bits), bits)  # XIAllMasterDevices
        select = function(xi, "XISelectEvents", INT, DISPLAY, WINDOW, C.POINTER(Mask), INT)
        sync = function(x11, "XSync", INT, DISPLAY, INT)
        set_error_handler = function(x11, "XSetErrorHandler", C.c_void_p, C.c_void_p)
        window = widget.winfo_id()
        failed = False

        @ERROR_HANDLER
        def handle_error(display, event):
            nonlocal failed
            if display == self.display:
                failed = True
                return 0
            return ERROR_HANDLER(previous_handler)(display, event)

        # XInput can reject a window asynchronously. Contain errors from the
        # dedicated connection and restore Tk's handler before returning.
        previous_handler = set_error_handler(C.cast(handle_error, C.c_void_p))
        try:
            status = select(self.display, window, C.byref(mask), 1)
            sync(self.display, 0)
        finally:
            set_error_handler(previous_handler)
        if status or failed:
            raise OSError("Could not select touchscreen events")
        self.fd = function(x11, "XConnectionNumber", INT, DISPLAY)(self.display)
        widget.tk.createfilehandler(self.fd, READABLE, self.drain)

    def drain(self, _fd, _mask):
        event = Event()
        while self.pending(self.display):
            self.next_event(self.display, C.byref(event))
            cookie = event.cookie
            if (cookie.type != GENERIC_EVENT or cookie.extension != self.opcode
                    or cookie.event_type not in TOUCH_EVENTS or not self.event_data(self.display, C.byref(cookie))):
                continue
            try:
                data = C.cast(cookie.data, C.POINTER(TouchData)).contents
                self.callback(TOUCH_EVENTS[cookie.event_type], (data.source, data.contact), data.x, data.y)
            finally:
                self.free_data(self.display, C.byref(cookie))

    def close(self):
        self.widget.tk.deletefilehandler(self.fd)
        self.xclose(self.display)
