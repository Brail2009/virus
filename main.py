"""
Минимальный учебный установщик-шутка.
Кладём рядом со скриптом (или упаковываем в .exe через --add-data):
  - файл обоев  (имя задаётся в WALLPAPER_FILE)
  - файл-«загрузку» (имя задаётся в PAYLOAD_FILE)
После анимации:
  - создаются папки на рабочем столе
  - PAYLOAD_FILE реально копируется (см. DOWNLOAD_TO_DESKTOP)
  - обои меняются на WALLPAPER_FILE
MODE = "cleanup" — удаляет папки, скачанный файл и возвращает обои.
Работает на Windows и macOS. Запускать только в изолированной ВМ.
"""

import os
import sys
import shutil
import ctypes
import tempfile
import threading
import subprocess
import tkinter as tk
from pathlib import Path

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

IS_WINDOWS = (os.name == "nt")
IS_MAC = (sys.platform == "darwin")
if IS_WINDOWS:
    import winreg


# ============ НАСТРОЙКИ (меняй здесь) ============
MODE              = "install"                      # "install" | "cleanup"
FOLDER_COUNT      = 1
FOLDER_PREFIX     = "ПРЕДЫСТОРИЯ ОТПРАВИТЬ СРОЧНО!!!"
BUTTON_TEXT       = "Загрузить на рабочий стол"

WALLPAPER_FILE    = "wallpaper.jpg"
PAYLOAD_FILE      = "payload.txt"

# куда кладём «скачанный» файл:
#   True  — на Рабочий стол
#   False — в системную папку «Загрузки»
DOWNLOAD_TO_DESKTOP = True

# если нужно в конкретную папку — приоритет над флагом выше; "" = не задано
DOWNLOAD_DIR_OVERRIDE = ""
# =================================================


# ---------- поиск ресурсов (важно для .exe) ----------
def get_resource_path(filename: str) -> Path:
    """Путь к ресурсу: рядом со скриптом (dev) или во временной папке (PyInstaller --onefile)."""
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS)
    else:
        base = Path(__file__).resolve().parent
    return base / filename


BACKUP_FILE = Path.home() / ".wallpaper_backup.txt"


# ---------- утилиты путей ----------
def _known_folder(csidl: int):
    if IS_WINDOWS:
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        if buf.value:
            return Path(buf.value)
    return None


def get_desktop_path() -> Path:
    p = _known_folder(0)        # CSIDL_DESKTOP
    if p:
        return p
    for name in ("Desktop", "Рабочий стол"):
        q = Path.home() / name
        if q.exists():
            return q
    return Path.home() / "Desktop"


def get_downloads_path() -> Path:
    if DOWNLOAD_DIR_OVERRIDE:
        p = Path(DOWNLOAD_DIR_OVERRIDE)
        p.mkdir(parents=True, exist_ok=True)
        return p
    if DOWNLOAD_TO_DESKTOP:
        return get_desktop_path()
    p = _known_folder(0x0018)   # CSIDL_DOWNLOADS
    if p:
        return p
    p = Path.home() / "Downloads"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------- macOS / AppleScript ----------
def _esc_applescript(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _osascript_run(script: str) -> bool:
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return True
        print(f"[osascript] rc={r.returncode} err={r.stderr.strip()}")
    except Exception as e:
        print(f"[osascript] {e}")
    return False


def _osascript_capture(script: str) -> str:
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return r.stdout.strip()
        print(f"[osascript] rc={r.returncode} err={r.stderr.strip()}")
    except Exception as e:
        print(f"[osascript] {e}")
    return ""


# ---------- обои: чтение текущих ----------
def get_current_wallpaper() -> str:
    if IS_WINDOWS:
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.user32.SystemParametersInfoW(0x0073, 260, buf, 0)
        return buf.value
    if IS_MAC:
        return _osascript_capture(
            'tell application "System Events" to get picture of desktop 1')
    return ""


# ---------- обои: Windows ----------
def _set_wallpaper_style(fill: bool = True) -> None:
    if not IS_WINDOWS:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Control Panel\Desktop", 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ,
                              "10" if fill else "0")
            winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, "0")
    except Exception as e:
        print(f"[wallpaper style] {e}")


def prepare_wallpaper(src: Path) -> Path:
    """Windows: конвертим в BMP. macOS: без изменений (JPEG/PNG нативно)."""
    if not IS_WINDOWS:
        return src
    if not HAS_PIL:
        print("[wallpaper] Pillow не установлен — пробуем исходный файл.")
        return src
    try:
        appdata = Path(os.getenv("LOCALAPPDATA", str(Path.home())))
        appdata.mkdir(parents=True, exist_ok=True)
        out = appdata / f"_wallpaper_{src.stem}.bmp"
        Image.open(src).convert("RGB").save(out, "BMP")
        return out
    except Exception as e:
        print(f"[prepare_wallpaper] {e}")
        return src


# ---------- обои: установка ----------
def set_wallpaper(path: Path) -> bool:
    if not path.is_file():
        print(f"[wallpaper] файл не найден: {path}")
        return False

    # --- Windows ---
    if IS_WINDOWS:
        abs_path = str(path.resolve())
        _set_wallpaper_style(fill=True)
        SPI_SETDESKWALLPAPER = 20
        SPIF_UPDATEINIFILE   = 0x01
        SPIF_SENDCHANGE      = 0x02
        r = ctypes.windll.user32.SystemParametersInfoW(
            SPI_SETDESKWALLPAPER, 0, ctypes.c_wchar_p(abs_path),
            SPIF_UPDATEINIFILE | SPIF_SENDCHANGE,
        )
        if r:
            print(f"[wallpaper] OK (Windows): {abs_path}")
            return True
        try:
            print(f"[wallpaper] SPI вернула 0: {ctypes.WinError()}")
        except Exception:
            print("[wallpaper] SPI вернула 0 (без текста)")
        if HAS_PIL and path.suffix.lower() != ".bmp":
            try:
                tmp = Path(tempfile.gettempdir()) / "_wallpaper_tmp.bmp"
                Image.open(path).convert("RGB").save(tmp, "BMP")
                r2 = ctypes.windll.user32.SystemParametersInfoW(
                    SPI_SETDESKWALLPAPER, 0, ctypes.c_wchar_p(str(tmp)),
                    SPIF_UPDATEINIFILE | SPIF_SENDCHANGE,
                )
                if r2:
                    print(f"[wallpaper] OK (Windows, BMP fallback): {tmp}")
                    return True
            except Exception as e:
                print(f"[wallpaper] BMP fallback: {e}")
        return False

    # --- macOS ---
    if IS_MAC:
        abs_path = _esc_applescript(str(path.resolve()))
        ok = _osascript_run(
            'tell application "System Events" '
            f'to tell every desktop to set picture to "{abs_path}"'
        )
        if ok:
            print(f"[wallpaper] OK (macOS, System Events): {path}")
            return True
        ok = _osascript_run(
            'tell application "Finder" '
            f'to set desktop picture to POSIX file "{abs_path}"'
        )
        if ok:
            print(f"[wallpaper] OK (macOS, Finder): {path}")
            return True
        print("[wallpaper] macOS: оба способа вернули ошибку.")
        return False

    return False


# ---------- сценарии ----------
def do_install() -> dict:
    result = {"folders": 0, "downloaded": None, "wallpaper": None}

    # 1) папки
    desktop = get_desktop_path()
    for i in range(1, FOLDER_COUNT + 1):
        try:
            (desktop / f"{FOLDER_PREFIX} {i}").mkdir(exist_ok=True)
            result["folders"] += 1
        except OSError:
            pass

    # 2) «скачиваем» файл
    src_payload = get_resource_path(PAYLOAD_FILE)
    if src_payload.is_file():
        try:
            dest = get_downloads_path() / PAYLOAD_FILE
            shutil.copy2(src_payload, dest)
            result["downloaded"] = dest
        except Exception as e:
            print(f"[download] {e}")
    else:
        print(f"[download] файл не найден: {src_payload}")

    # 3) обои
    if IS_WINDOWS or IS_MAC:
        src_wp = get_resource_path(WALLPAPER_FILE)
        if src_wp.is_file():
            if not BACKUP_FILE.exists():
                BACKUP_FILE.write_text(get_current_wallpaper() or "",
                                       encoding="utf-8")
            try:
                prepared = prepare_wallpaper(src_wp)
                if set_wallpaper(prepared):
                    result["wallpaper"] = prepared
            except Exception as e:
                print(f"[wallpaper] {e}")
        else:
            print(f"[wallpaper] файл не найден: {src_wp}")

    return result


def do_cleanup() -> dict:
    result = {"folders": 0, "downloaded_removed": False,
              "wallpaper_restored": False}

    desktop = get_desktop_path()
    for p in desktop.glob(f"{FOLDER_PREFIX}*"):
        if p.is_dir():
            try:
                p.rmdir()
                result["folders"] += 1
            except OSError:
                pass

    dl = get_downloads_path() / PAYLOAD_FILE
    if dl.is_file():
        try:
            dl.unlink()
            result["downloaded_removed"] = True
        except OSError:
            pass

    if BACKUP_FILE.exists() and (IS_WINDOWS or IS_MAC):
        old = BACKUP_FILE.read_text(encoding="utf-8").strip()
        if old and Path(old).exists():
            try:
                if set_wallpaper(Path(old)):
                    result["wallpaper_restored"] = True
            except Exception as e:
                print(f"[wallpaper restore] {e}")
        BACKUP_FILE.unlink(missing_ok=True)

    return result


# ---------- GUI ----------
class InstallerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("")
        root.geometry("580x300")
        root.resizable(False, False)

        self._busy = False
        self._file_items = []
        self._base_coords = {}

        self.canvas = tk.Canvas(root, width=556, height=200, bg="white",
                                highlightthickness=1,
                                highlightbackground="#ccc")
        self.canvas.pack(padx=12, pady=(12, 6))

        self.btn = tk.Button(
            root, text=BUTTON_TEXT, command=self._on_click,
            font=("Segoe UI", 12, "bold"), bg="#f0c060",
            activebackground="#e0b050", relief="raised", bd=2,
        )
        self.btn.pack(fill="x", padx=12, pady=(0, 12))

        self._build_scene()

    def _build_scene(self):
        c = self.canvas
        self._file_items = []

        x0, y0, x1, y1 = 40, 40, 100, 120
        self._file_items.append(
            c.create_rectangle(x0, y0, x1, y1, fill="#ffffff",
                               outline="#888", width=2))
        fold = 20
        self._file_items.append(
            c.create_polygon(x1 - fold, y0, x1, y0, x1, y0 + fold,
                             fill="#d0d0d0", outline="#888"))
        self._file_items.append(
            c.create_text((x0 + x1) / 2, (y0 + y1) / 2 + 10, text="TXT",
                          font=("Segoe UI", 11, "bold"), fill="#333"))
        self._file_items.append(
            c.create_text((x0 + x1) / 2, y1 + 18, text="предыстория.txt",
                          font=("Segoe UI", 9), fill="#000"))

        fx0, fy0, fx1, fy1 = 380, 60, 480, 140
        tab_h = 16
        c.create_rectangle(fx0, fy0, fx1, fy1, fill="#f0c060",
                           outline="#a08030", width=2)
        c.create_polygon(fx0, fy0, fx0 + 40, fy0, fx0 + 50, fy0 - tab_h,
                         fx0 + 10, fy0 - tab_h, fill="#f0c060",
                         outline="#a08030")
        c.create_text((fx0 + fx1) / 2, fy1 + 18, text="Рабочий стол",
                      font=("Segoe UI", 9), fill="#000")

        self._base_coords = {i: list(c.coords(i)) for i in self._file_items}

    def _on_click(self):
        if self._busy:
            return
        self._busy = True
        self.btn.config(state="disabled")
        self._animate()

    def _animate(self):
        start_x, start_y = 40, 40
        end_x, end_y = 380, 60
        steps = 40
        interval = 25

        def step(i):
            t = i / steps
            t2 = t * t * (3 - 2 * t)
            dx = (end_x - start_x) * t2
            dy = (end_y - start_y) * t2
            for item, base in self._base_coords.items():
                nc = [base[j] + (dx if j % 2 == 0 else dy)
                      for j in range(len(base))]
                self.canvas.coords(item, *nc)
            if i < steps:
                self.canvas.after(interval, lambda: step(i + 1))
            else:
                self._after_drop()

        step(0)

    def _after_drop(self):
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        try:
            if MODE == "install":
                r = do_install()
                print(f"[install] папок={r['folders']} "
                      f"файл={r['downloaded']} обои={r['wallpaper']}")
            else:
                r = do_cleanup()
                print(f"[cleanup] папок={r['folders']} "
                      f"файл_удалён={r['downloaded_removed']} "
                      f"обои_восстановлены={r['wallpaper_restored']}")
        except Exception as e:
            print(f"[worker] {e}")
        finally:
            self.root.after(0, self._reset)

    def _reset(self):
        for item, base in self._base_coords.items():
            self.canvas.coords(item, *base)
        self._busy = False
        self.btn.config(state="normal")


if __name__ == "__main__":
    root = tk.Tk()
    InstallerApp(root)
    root.mainloop()