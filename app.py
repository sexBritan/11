"""
InvisibleOverlay — невидимое окно поверх всех окон.
- Создание / убийство окна из GUI или из трея
- Режим редактирования: окно видно, его можно таскать и растягивать мышью
- Режим "скрыт": окно прозрачное (0..100%), опционально кликабельно "сквозь"
- Сворачивание в трей, настройки сохраняются в %APPDATA%/InvisibleOverlay
"""
import ctypes
from ctypes import wintypes
import json
import os
import tkinter as tk
from tkinter import ttk, messagebox

import pystray
from PIL import Image, ImageDraw

APP_NAME = "InvisibleOverlay"
CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CFG_FILE = os.path.join(CFG_DIR, "settings.json")

DEFAULTS = {
    "x": 200, "y": 200, "w": 400, "h": 300,
    "opacity": 0,            # прозрачность в скрытом режиме, %
    "topmost": True,         # поверх всех окон
    "clickthrough": False,   # клики проходят сквозь окно (в скрытом режиме)
    "start_hidden": False,   # запускать сразу в трей
    "compat": True,          # режим платформы: окно видно другим программам/персонажам
    "title": "Platform",     # заголовок окна (по нему персонаж может находить платформу)
}

EDIT_BORDER = "#00b4ff"
EDIT_BG = "#1b1f2a"
MIN_SIZE = 40
GRIP = 9

# ---------- WinAPI ----------
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080  # не показывать в Alt+Tab


def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_hwnd(widget):
    wid = widget.winfo_id()
    return ctypes.windll.user32.GetParent(wid) or wid


def set_exstyle(widget, clickthrough, compat):
    """compat=True: окно обычное (не tool-window), его видят другие программы."""
    try:
        widget.update_idletasks()
        hwnd = get_hwnd(widget)
        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_LAYERED
        if compat:
            style &= ~WS_EX_TOOLWINDOW
        else:
            style |= WS_EX_TOOLWINDOW
        if clickthrough:
            style |= WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        # SWP_NOMOVE|NOSIZE|NOZORDER|NOACTIVATE|FRAMECHANGED
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    except Exception:
        pass


def diagnose(title):
    """Как окно выглядит для других программ (через EnumWindows)."""
    user32 = ctypes.windll.user32
    dwm = ctypes.windll.dwmapi
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetLayeredWindowAttributes.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_ubyte),
        ctypes.POINTER(wintypes.DWORD)]
    found = []
    proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if buf.value == title:
            found.append(hwnd)
        return True

    user32.EnumWindows(proc_t(cb), 0)
    if not found:
        return "Окно НЕ найдено через EnumWindows (по заголовку «%s»).\nСоздай окно и повтори." % title
    out = []
    for hwnd in found:
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        cls = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls, 128)
        key, alpha, flags = wintypes.DWORD(), ctypes.c_ubyte(255), wintypes.DWORD()
        user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags))
        cloaked = ctypes.c_int(0)
        try:
            dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        except Exception:
            pass
        out.append(f"HWND {hwnd}  класс: {cls.value}\n"
                   f"Прямоугольник: ({r.left}, {r.top}) – ({r.right}, {r.bottom})\n"
                   f"Видимое: {bool(user32.IsWindowVisible(hwnd))}, свёрнуто: {bool(user32.IsIconic(hwnd))}, "
                   f"cloaked: {cloaked.value}\n"
                   f"Alpha: {alpha.value}/255\n"
                   f"TOOLWINDOW: {bool(ex & WS_EX_TOOLWINDOW)}, "
                   f"TRANSPARENT (сквозные клики): {bool(ex & WS_EX_TRANSPARENT)}, "
                   f"TOPMOST: {bool(ex & 0x8)}")
        warns = []
        if ex & WS_EX_TOOLWINDOW:
            warns.append("• TOOLWINDOW: многие персонажи такие окна игнорируют — включи «Режим платформы».")
        if alpha.value == 0:
            warns.append("• Alpha = 0: окно считается пустым — включи «Режим платформы» (alpha ≥ 2%).")
        if ex & WS_EX_TRANSPARENT:
            warns.append("• Включены сквозные клики: часть персонажей игнорирует такие окна — попробуй выключить.")
        out.append("\n".join(warns) if warns else "Для других программ окно выглядит как обычное — проблем не вижу.")
    return "\n\n".join(out)


# ---------- Overlay ----------
class Overlay:
    def __init__(self, app):
        self.app = app
        self.edit = True
        self.win = tk.Toplevel(app.root)
        self.win.overrideredirect(True)
        self.frame = tk.Frame(self.win, bd=0)
        self.frame.pack(fill="both", expand=True, padx=2, pady=2)
        self.label = tk.Label(self.frame, font=("Segoe UI", 11), justify="center")
        self.label.pack(expand=True)

        for w in (self.win, self.frame, self.label):
            w.bind("<Motion>", self.on_motion)
            w.bind("<ButtonPress-1>", self.on_press)
            w.bind("<B1-Motion>", self.on_drag)
            w.bind("<ButtonRelease-1>", self.on_release)

        self.drag = None
        self.apply()
        self.set_edit(True)
        self.keep_on_top()

    # --- внешний вид ---
    def paint(self):
        if self.edit:
            self.win.configure(bg=EDIT_BORDER)
            self.frame.configure(bg=EDIT_BG)
            self.label.configure(bg=EDIT_BG, fg="white")
            self.update_label()
        else:
            for w in (self.win, self.frame, self.label):
                w.configure(bg="black")
            self.label.configure(text="")

    def update_label(self):
        if self.edit:
            self.label.configure(
                text=f"{self.win.winfo_width()} × {self.win.winfo_height()}\n"
                     f"({self.win.winfo_x()}, {self.win.winfo_y()})\n\n"
                     "Тяни — двигать, края/углы — размер")

    def apply(self):
        c = self.app.get_cfg()
        compat = bool(c["compat"])
        self.win.title(c["title"] or "Platform")
        self.win.geometry(f"{c['w']}x{c['h']}+{c['x']}+{c['y']}")
        self.win.attributes("-topmost", bool(c["topmost"]))
        if self.edit:
            self.win.attributes("-alpha", 0.75)
            set_exstyle(self.win, False, compat)
        else:
            a = max(0.0, min(1.0, c["opacity"] / 100))
            if compat:
                a = max(a, 0.02)  # не ровно 0, иначе другие программы считают окно пустым
            self.win.attributes("-alpha", a)
            set_exstyle(self.win, bool(c["clickthrough"]), compat)
        self.update_label()

    def set_edit(self, value):
        self.edit = value
        self.paint()
        self.apply()
        self.win.config(cursor="fleur" if value else "arrow")

    def keep_on_top(self):
        if self.win is None:
            return
        try:
            if self.app.get_cfg()["topmost"]:
                self.win.attributes("-topmost", True)
                self.win.lift()
            self.win.after(1000, self.keep_on_top)
        except tk.TclError:
            pass

    def destroy(self):
        w, self.win = self.win, None
        try:
            w.destroy()
        except tk.TclError:
            pass

    # --- мышь: перемещение и ресайз ---
    def zone(self, ev):
        px = ev.x_root - self.win.winfo_rootx()
        py = ev.y_root - self.win.winfo_rooty()
        w, h = self.win.winfo_width(), self.win.winfo_height()
        z = ""
        if py < GRIP: z += "n"
        elif py > h - GRIP: z += "s"
        if px < GRIP: z += "w"
        elif px > w - GRIP: z += "e"
        return z

    CURSORS = {
        "n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
        "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
        "nw": "size_nw_se", "se": "size_nw_se",
        "ne": "size_ne_sw", "sw": "size_ne_sw",
        "": "fleur",
    }

    def on_motion(self, ev):
        if self.edit:
            self.win.config(cursor=self.CURSORS.get(self.zone(ev), "fleur"))

    def on_press(self, ev):
        if not self.edit:
            return
        self.drag = {
            "z": self.zone(ev), "mx": ev.x_root, "my": ev.y_root,
            "x": self.win.winfo_x(), "y": self.win.winfo_y(),
            "w": self.win.winfo_width(), "h": self.win.winfo_height(),
        }

    def on_drag(self, ev):
        d = self.drag
        if not self.edit or not d:
            return
        dx, dy = ev.x_root - d["mx"], ev.y_root - d["my"]
        x, y, w, h = d["x"], d["y"], d["w"], d["h"]
        z = d["z"]
        if not z:
            x, y = x + dx, y + dy
        else:
            if "e" in z: w = max(MIN_SIZE, d["w"] + dx)
            if "s" in z: h = max(MIN_SIZE, d["h"] + dy)
            if "w" in z:
                w = max(MIN_SIZE, d["w"] - dx)
                x = d["x"] + d["w"] - w
            if "n" in z:
                h = max(MIN_SIZE, d["h"] - dy)
                y = d["y"] + d["h"] - h
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self.update_label()
        self.app.sync_from_overlay(x, y, w, h)

    def on_release(self, ev):
        self.drag = None


# ---------- Приложение ----------
class App:
    def __init__(self):
        set_dpi_aware()
        self.cfg = self.load()
        self.root = tk.Tk()
        self.root.title("Invisible Overlay")
        self.root.resizable(False, False)
        self.overlay = None
        self.syncing = False
        self.icon = None

        self.vars = {
            "x": tk.IntVar(value=self.cfg["x"]),
            "y": tk.IntVar(value=self.cfg["y"]),
            "w": tk.IntVar(value=self.cfg["w"]),
            "h": tk.IntVar(value=self.cfg["h"]),
            "opacity": tk.IntVar(value=self.cfg["opacity"]),
            "topmost": tk.BooleanVar(value=self.cfg["topmost"]),
            "clickthrough": tk.BooleanVar(value=self.cfg["clickthrough"]),
            "start_hidden": tk.BooleanVar(value=self.cfg["start_hidden"]),
            "compat": tk.BooleanVar(value=self.cfg["compat"]),
            "title": tk.StringVar(value=self.cfg["title"]),
        }
        self.build_ui()
        for v in self.vars.values():
            v.trace_add("write", self.on_change)

        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.root.bind("<Unmap>", self.on_unmap)
        self.start_tray()
        self.refresh()
        if self.cfg["start_hidden"]:
            self.root.after(100, self.hide_to_tray)

    # --- настройки ---
    def load(self):
        cfg = dict(DEFAULTS)
        try:
            with open(CFG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
        return cfg

    def get_cfg(self):
        for k, v in self.vars.items():
            try:
                self.cfg[k] = v.get()
            except tk.TclError:
                pass  # пока вводится значение — оставляем прежнее
        self.cfg["w"] = max(MIN_SIZE, int(self.cfg["w"]))
        self.cfg["h"] = max(MIN_SIZE, int(self.cfg["h"]))
        self.cfg["opacity"] = max(0, min(100, int(self.cfg["opacity"])))
        return self.cfg

    def save(self):
        try:
            os.makedirs(CFG_DIR, exist_ok=True)
            with open(CFG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.get_cfg(), f, indent=2)
        except Exception:
            pass

    def on_change(self, *_):
        if self.syncing:
            return
        self.get_cfg()
        self.opacity_lbl.config(text=f"{self.cfg['opacity']}%")
        self.save()
        if self.overlay:
            self.overlay.apply()

    def sync_from_overlay(self, x, y, w, h):
        self.syncing = True
        for k, val in (("x", x), ("y", y), ("w", w), ("h", h)):
            self.vars[k].set(val)
        self.syncing = False
        self.get_cfg()
        self.save()

    # --- GUI ---
    def build_ui(self):
        pad = {"padx": 8, "pady": 4}
        f = ttk.Frame(self.root, padding=12)
        f.pack()

        geo = ttk.LabelFrame(f, text="Положение и размер (px)", padding=8)
        geo.grid(row=0, column=0, columnspan=2, sticky="ew", **pad)
        for i, (key, text) in enumerate((("x", "X"), ("y", "Y"), ("w", "Ширина"), ("h", "Высота"))):
            r, c = divmod(i, 2)
            ttk.Label(geo, text=text).grid(row=r, column=c * 2, sticky="e", padx=4, pady=3)
            ttk.Spinbox(geo, from_=-10000, to=20000, width=8,
                        textvariable=self.vars[key]).grid(row=r, column=c * 2 + 1, padx=4, pady=3)

        vis = ttk.LabelFrame(f, text="Поведение", padding=8)
        vis.grid(row=1, column=0, columnspan=2, sticky="ew", **pad)
        ttk.Label(vis, text="Прозрачность (в скрытом режиме)").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Scale(vis, from_=0, to=100, orient="horizontal", length=220,
                  command=lambda v: self.vars["opacity"].set(int(float(v))),
                  value=self.vars["opacity"].get()).grid(row=1, column=0, sticky="w")
        self.opacity_lbl = ttk.Label(vis, text=f"{self.vars['opacity'].get()}%", width=5)
        self.opacity_lbl.grid(row=1, column=1)
        ttk.Checkbutton(vis, text="Поверх всех окон",
                        variable=self.vars["topmost"]).grid(row=2, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(vis, text="Клики проходят сквозь окно (в скрытом режиме)",
                        variable=self.vars["clickthrough"]).grid(row=3, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(vis, text="Запускать свёрнутым в трей",
                        variable=self.vars["start_hidden"]).grid(row=4, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(vis, text="Режим платформы (видно персонажам/другим программам)",
                        variable=self.vars["compat"]).grid(row=5, column=0, columnspan=2, sticky="w", pady=2)
        tf = ttk.Frame(vis)
        tf.grid(row=6, column=0, columnspan=2, sticky="ew", pady=2)
        ttk.Label(tf, text="Заголовок окна:").pack(side="left")
        ttk.Entry(tf, textvariable=self.vars["title"], width=24).pack(side="left", padx=6)

        self.btn_create = ttk.Button(f, text="Создать окно", command=self.toggle_window)
        self.btn_create.grid(row=2, column=0, sticky="ew", **pad)
        self.btn_edit = ttk.Button(f, text="Режим: скрыть", command=self.toggle_edit)
        self.btn_edit.grid(row=2, column=1, sticky="ew", **pad)
        ttk.Button(f, text="Диагностика", command=self.run_diagnose).grid(row=3, column=0, sticky="ew", **pad)
        ttk.Button(f, text="В трей", command=self.hide_to_tray).grid(row=3, column=1, sticky="ew", **pad)
        ttk.Button(f, text="Выход", command=self.quit).grid(row=4, column=0, columnspan=2, sticky="ew", **pad)

        self.status = ttk.Label(f, text="", foreground="#666")
        self.status.grid(row=5, column=0, columnspan=2, **pad)

    def refresh(self):
        alive = self.overlay is not None
        self.btn_create.config(text="Убить окно" if alive else "Создать окно")
        self.btn_edit.config(state="normal" if alive else "disabled",
                             text="Режим: скрыть" if (alive and self.overlay.edit) else "Режим: редактировать")
        self.status.config(text="Окно активно" + (" (редактирование)" if alive and self.overlay.edit else
                                                  " (скрыто)" if alive else "") if alive else "Окна нет")
        if self.icon:
            self.icon.update_menu()

    # --- действия ---
    def toggle_window(self):
        if self.overlay:
            self.overlay.destroy()
            self.overlay = None
        else:
            self.get_cfg()
            self.overlay = Overlay(self)
        self.refresh()

    def run_diagnose(self):
        title = self.get_cfg()["title"] or "Platform"
        try:
            text = diagnose(title)
        except Exception as e:
            text = f"Ошибка диагностики: {e}"
        messagebox.showinfo("Диагностика окна", text, parent=self.root)

    def toggle_edit(self):
        if self.overlay:
            self.overlay.set_edit(not self.overlay.edit)
            self.refresh()

    # --- трей ---
    def make_icon(self):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((6, 6, 58, 58), 10, outline=(0, 180, 255, 255), width=5, fill=(27, 31, 42, 255))
        d.rectangle((38, 38, 52, 52), fill=(0, 180, 255, 255))
        return img

    def start_tray(self):
        ui = lambda fn: (lambda icon, item: self.root.after(0, fn))
        menu = pystray.Menu(
            pystray.MenuItem("Настройки", ui(self.show_window), default=True),
            pystray.MenuItem(lambda item: "Убить окно" if self.overlay else "Создать окно", ui(self.toggle_window)),
            pystray.MenuItem("Переключить режим (редактир./скрыт)", ui(self.toggle_edit),
                             enabled=lambda item: self.overlay is not None),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Выход", ui(self.quit)),
        )
        self.icon = pystray.Icon(APP_NAME, self.make_icon(), "Invisible Overlay", menu)
        self.icon.run_detached()

    def hide_to_tray(self):
        self.root.withdraw()

    def show_window(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()

    def on_unmap(self, ev):
        if ev.widget is self.root and self.root.state() == "iconic":
            self.root.after(0, self.hide_to_tray)

    def quit(self):
        self.save()
        if self.overlay:
            self.overlay.destroy()
            self.overlay = None
        if self.icon:
            self.icon.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
