"""
Image Compressor
Merged from resize.py + resize2.py
"""

import os
import io
import base64
import threading
import zipfile
from datetime import datetime
from dataclasses import dataclass, field

from PIL import Image, ImageTk, ImageOps
from tkinter import messagebox, scrolledtext, filedialog
import tkinter as tk
from tkinter import ttk
import ttkbootstrap as tb
from ttkbootstrap.constants import *

# Optional sound support
try:
    import pygame
    pygame.mixer.init()
    HAS_PYGAME = True
except Exception:
    HAS_PYGAME = False

# ============================================================
#  CONSTANTS
# ============================================================

MAX_FILES = 100
TILL_MAX_BYTES = 950_000  # Strictly below both decimal and binary 1 MB limits.

DEFAULT_SIZE_RANGES = {
    "Till-safe (max 950 KB)": (0, TILL_MAX_BYTES),
    "Compact (max 750 KB)":   (0, 750_000),
    "Small (max 500 KB)":     (0, 500_000),
    "Tiny (max 300 KB)":      (0, 300_000),
}

PREVIEW_PANEL_WIDTH = 360
PREVIEW_BG = "#f5f5f5"
PREVIEW_TEXT_COLOR = "#333333"

STATUS_COLORS = {
    "pending": "#888888",
    "ok":      "#2ecc71",
    "fail":    "#e74c3c",
    "skip":    "#3498db",
}

# ============================================================
#  IKONY — generowane dynamicznie przez PIL (brak fake base64)
# ============================================================

from PIL import ImageDraw, ImageFont

ICON_COLORS = {
    "jpg":  "#e74c3c",   # czerwony
    "jpeg": "#e74c3c",
    "png":  "#3498db",   # niebieski
    "webp": "#2ecc71",   # zielony
    "gif":  "#9b59b6",   # fioletowy
    "bmp":  "#e67e22",   # pomarańczowy
}

ICONS_DICT: dict = {}

def _make_icon(label: str, color: str, size: tuple = (28, 22)) -> "ImageTk.PhotoImage":
    """Generuje miniaturkę ikony z podpisem (np. 'JPG') i zwraca PhotoImage."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Tło z zaokrąglonymi rogami (prostokąt)
    draw.rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=4, fill=color)

    # Tekst
    try:
        font = ImageFont.truetype("arialbd.ttf", 8)
    except Exception:
        font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = (size[0] - tw) // 2
    ty = (size[1] - th) // 2 - 1
    draw.text((tx, ty), label, fill="white", font=font)

    return ImageTk.PhotoImage(img)


def init_icons():
    """Inicjalizuje wszystkie ikony. Wywołaj PO stworzeniu okna Tk."""
    global ICONS_DICT
    ICONS_DICT = {}

    for ext, color in ICON_COLORS.items():
        try:
            ICONS_DICT[ext] = _make_icon(ext.upper(), color)
        except Exception as e:
            print(f"Icon generate error [{ext}]: {e}")
            ICONS_DICT[ext] = None


def icon_for_ext(path: str):
    """Zwraca ikonę dla danego rozszerzenia pliku."""
    ext = os.path.splitext(path)[1].lower().replace(".", "")
    return ICONS_DICT.get(ext) or ICONS_DICT.get("jpg")


# ============================================================
#  HELPERS
# ============================================================

thumbnail_cache: dict = {}


def get_thumbnail(path: str, max_size=(220, 220)):
    if path in thumbnail_cache:
        return thumbnail_cache[path]
    try:
        img = Image.open(path)
        img.load()
        img.thumbnail(max_size, Image.LANCZOS)
        shadow = Image.new("RGBA", (img.width + 12, img.height + 12), (0, 0, 0, 0))
        shadow_layer = Image.new("RGBA", (img.width + 8, img.height + 8), (0, 0, 0, 80))
        shadow.paste(shadow_layer, (4, 4))
        shadow.paste(img, (6, 6))
        tk_img = ImageTk.PhotoImage(shadow)
        thumbnail_cache[path] = tk_img
        return tk_img
    except Exception:
        return None


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.2f} MB"


def short_resolution(path: str) -> str:
    try:
        img = Image.open(path)
        return f"{img.width}x{img.height}"
    except Exception:
        return "?"


def file_type_from_ext(path: str) -> str:
    return os.path.splitext(path)[1].lower().replace(".", "").upper()


def icon_for_ext(path: str):
    ext = os.path.splitext(path)[1].lower().replace(".", "")
    return ICONS_DICT.get(ext) or ICONS_DICT.get("jpg")


# ============================================================
#  COMPRESSION DATA CLASS
# ============================================================

@dataclass
class CompressOptions:
    min_size: int
    max_size: int
    allow_png_to_jpeg: bool = False
    max_downscale_steps: int = 12
    downscale_ratio_step: float = 0.85
    jpeg_min_q: int = 10
    jpeg_max_q: int = 92
    png_optimize: bool = True
    preserve_exif: bool = True
    max_width: int | None = None
    max_height: int | None = None


# ============================================================
#  COMPRESSION ENGINE
# ============================================================

def save_jpeg_to_buf(img: Image.Image, quality: int, exif_bytes: bytes | None) -> bytes:
    out = io.BytesIO()
    params = dict(format="JPEG", quality=quality, optimize=True, subsampling="4:2:0")
    if exif_bytes:
        params["exif"] = exif_bytes
    img.convert("RGB").save(out, **params)
    return out.getvalue()


def save_png_to_buf(img: Image.Image, optimize: bool) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=optimize)
    return out.getvalue()


def binary_search_jpeg(img: Image.Image, min_size: int, max_size: int,
                       exif_bytes: bytes | None, q_low: int, q_high: int) -> bytes | None:
    best = None
    while q_low <= q_high:
        q_mid = (q_low + q_high) // 2
        data = save_jpeg_to_buf(img, q_mid, exif_bytes)
        size = len(data)
        if min_size <= size <= max_size:
            best = data
            q_low = q_mid + 1       # try higher quality (bigger but still valid)
        elif size < min_size:
            q_low = q_mid + 1
        else:
            q_high = q_mid - 1
    return best


def limit_resolution(img: Image.Image, max_w: int | None, max_h: int | None) -> Image.Image:
    if not max_w and not max_h:
        return img
    w, h = img.size
    scale = 1.0
    if max_w and w > max_w:
        scale = min(scale, max_w / w)
    if max_h and h > max_h:
        scale = min(scale, max_h / h)
    if scale < 1.0:
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    return img


def try_compress(img: Image.Image, opts: CompressOptions, filename: str):
    """
    Returns (data_bytes, out_name, ext_str) or (None, '', '').
    """
    name, ext = os.path.splitext(os.path.basename(filename))
    ext = ext.lower()

    exif_bytes = img.info.get("exif") if opts.preserve_exif and "exif" in img.info else None

    img = limit_resolution(img, opts.max_width, opts.max_height)
    w, h = img.size

    def shrink_and_search_jpeg():
        for step in range(opts.max_downscale_steps + 1):
            scale = opts.downscale_ratio_step ** step
            scaled = img if step == 0 else img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            data = binary_search_jpeg(scaled, opts.min_size, opts.max_size, exif_bytes,
                                      opts.jpeg_min_q, opts.jpeg_max_q)
            if data and opts.min_size <= len(data) <= opts.max_size:
                return data
        return None

    def shrink_and_search_png():
        for step in range(opts.max_downscale_steps + 1):
            scale = opts.downscale_ratio_step ** step
            scaled = img if step == 0 else img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            data = save_png_to_buf(scaled, opts.png_optimize)
            if opts.min_size <= len(data) <= opts.max_size:
                return data
        return None

    # JPEG / WEBP / BMP → compress as JPEG
    if ext in (".jpg", ".jpeg", ".webp", ".bmp"):
        data = shrink_and_search_jpeg()
        out_ext = ".jpg"
        return (data, f"{name}{out_ext}", out_ext) if data else (None, "", "")

    # PNG
    if ext == ".png":
        data = shrink_and_search_png()
        if data:
            return data, f"{name}.png", ".png"

        if opts.allow_png_to_jpeg:
            if img.mode in ("RGBA", "LA") or "transparency" in img.info:
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1])
                img_rgb = bg
            else:
                img_rgb = img.convert("RGB")
            data = None
            for step in range(opts.max_downscale_steps + 1):
                scale = opts.downscale_ratio_step ** step
                scaled = img_rgb if step == 0 else img_rgb.resize(
                    (max(1, int(img_rgb.width * scale)), max(1, int(img_rgb.height * scale))), Image.LANCZOS)
                d = binary_search_jpeg(scaled, opts.min_size, opts.max_size, None,
                                       opts.jpeg_min_q, opts.jpeg_max_q)
                if d and opts.min_size <= len(d) <= opts.max_size:
                    data = d
                    break
            if data:
                return data, f"{name}.jpg", ".jpg"

        return None, "", ""

    # GIF and other — treat as JPEG
    data = shrink_and_search_jpeg()
    return (data, f"{name}.jpg", ".jpg") if data else (None, "", "")


# ============================================================
#  FILE TABLE
# ============================================================

class FileTable(ttk.Frame):
    COLUMNS = ("name", "size", "type", "status", "resolution", "path")

    def __init__(self, master, on_select_callback=None):
        super().__init__(master)
        self.on_select_callback = on_select_callback
        self.sort_state: dict = {}
        self.image_refs: dict = {}
        self._build_ui()

    def _build_ui(self):
        vsb = ttk.Scrollbar(self, orient="vertical")
        vsb.pack(side="right", fill="y")

        self.tree = ttk.Treeview(
            self,
            columns=self.COLUMNS,
            show="headings",
            height=14,
            yscrollcommand=vsb.set,
        )
        vsb.config(command=self.tree.yview)
        self.tree.pack(fill="both", expand=True)

        headings = {
            "name": ("Name", 200),
            "size": ("Size", 90),
            "type": ("Type", 60),
            "status": ("Status", 80),
            "resolution": ("Resolution", 110),
            "path": ("Path", 360),
        }
        for col, (text, width) in headings.items():
            self.tree.heading(col, text=text, command=lambda c=col: self.sort_by(c))
            self.tree.column(col, width=width, anchor="w" if col in ("name", "path") else "center")

        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # Tag colours for status
        for status, color in STATUS_COLORS.items():
            self.tree.tag_configure(status, foreground=color)

    def add_file(self, path: str):
        if not os.path.isfile(path):
            return
        if path in self.tree.get_children():
            return  # already added

        size = os.path.getsize(path)
        ftype = file_type_from_ext(path)
        res = short_resolution(path)
        icon = icon_for_ext(path)
        self.image_refs[path] = icon

        kw = dict(
            iid=path,
            values=(os.path.basename(path), human_size(size), ftype, "pending", res, path),
            tags=("pending",),
        )
        if icon:
            kw["image"] = icon
        self.tree.insert("", "end", **kw)

    def clear(self):
        for row in self.tree.get_children():
            self.tree.delete(row)
        self.image_refs.clear()

    def update_status(self, path: str, status: str):
        if path not in self.tree.get_children():
            return
        vals = list(self.tree.item(path, "values"))
        vals[3] = status
        self.tree.item(path, values=vals, tags=(status,))

    def sort_by(self, column: str):
        rows = [(self.tree.set(k, column), k) for k in self.tree.get_children()]
        ascending = self.sort_state.get(column, True)
        self.sort_state[column] = not ascending

        if column == "size":
            def parse_size(s):
                try:
                    if "MB" in s: return float(s.replace("MB", "")) * 1024 * 1024
                    if "KB" in s: return float(s.replace("KB", "")) * 1024
                    return float(s.replace("B", ""))
                except: return 0
            rows.sort(key=lambda t: parse_size(t[0]), reverse=ascending)
        else:
            rows.sort(key=lambda t: t[0].lower(), reverse=ascending)

        for index, (_, row_id) in enumerate(rows):
            self.tree.move(row_id, "", index)

    def _on_select(self, _event):
        sel = self.tree.selection()
        if sel and self.on_select_callback:
            self.on_select_callback(sel[0])

    def get_all_paths(self):
        return list(self.tree.get_children())


# ============================================================
#  PREVIEW PANEL
# ============================================================

class PreviewPanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.visible = False
        self.current_path = None
        self._build_ui()

    def _build_ui(self):
        self.toggle_btn = ttk.Button(self, text="▶ Show preview", command=self.toggle)
        self.toggle_btn.pack(fill="x", pady=4)

        self.content = ttk.Frame(self)

        self.thumb_label = ttk.Label(self.content, background=PREVIEW_BG)
        self.thumb_label.pack(pady=10)

        self.info_name = ttk.Label(self.content, text="", foreground=PREVIEW_TEXT_COLOR)
        self.info_res  = ttk.Label(self.content, text="", foreground=PREVIEW_TEXT_COLOR)
        self.info_size = ttk.Label(self.content, text="", foreground=PREVIEW_TEXT_COLOR)
        self.info_type = ttk.Label(self.content, text="", foreground=PREVIEW_TEXT_COLOR)
        self.info_path = ttk.Label(self.content, text="", foreground=PREVIEW_TEXT_COLOR,
                                   wraplength=PREVIEW_PANEL_WIDTH - 20)
        for lbl in (self.info_name, self.info_res, self.info_size, self.info_type, self.info_path):
            lbl.pack(anchor="w", padx=10)

    def toggle(self):
        self.hide() if self.visible else self.show()

    def show(self):
        self.visible = True
        self.toggle_btn.configure(text="▼ Hide preview")
        self.content.pack(fill="both", expand=True)

    def hide(self):
        self.visible = False
        self.toggle_btn.configure(text="▶ Show preview")
        self.content.pack_forget()

    def update_preview(self, path: str):
        self.current_path = path
        thumb = get_thumbnail(path)
        if thumb:
            self.thumb_label.configure(image=thumb, text="")
            self.thumb_label.image = thumb
        else:
            self.thumb_label.configure(text="(No preview)", image="")
            self.thumb_label.image = None

        self.info_name.configure(text=f"Name: {os.path.basename(path)}")
        self.info_res .configure(text=f"Resolution: {short_resolution(path)}")
        self.info_size.configure(text=f"Size: {human_size(os.path.getsize(path))}")
        self.info_type.configure(text=f"Type: {file_type_from_ext(path)}")
        self.info_path.configure(text=f"Path: {path}")

        if not self.visible:
            self.show()


# ============================================================
#  WORKER THREAD
# ============================================================

class CompressorWorker(threading.Thread):
    def __init__(self, paths, opts: CompressOptions, on_status, on_progress, on_log, on_done):
        super().__init__(daemon=True)
        self.paths = paths
        self.opts = opts
        self.on_status = on_status
        self.on_progress = on_progress
        self.on_log = on_log
        self.on_done = on_done
        self.stop_flag = False

    def stop(self):
        self.stop_flag = True

    def run(self):
        try:
            total = len(self.paths)
            done = 0
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_zip = f"compressed_{ts}.zip"

            with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zipf:
                for path in self.paths:
                    if self.stop_flag:
                        self.on_log("⏹ Stopped by user.")
                        break

                    try:
                        orig_size = os.path.getsize(path)
                        bname = os.path.basename(path)

                        if self.opts.min_size <= orig_size <= self.opts.max_size:
                            zipf.write(path, arcname=bname)
                            self.on_log(f"SKIP [{bname}] already in range ({human_size(orig_size)})")
                            self.on_status(path, "skip")
                        else:
                            img = Image.open(path)
                            img = ImageOps.exif_transpose(img)
                            data, out_name, _ = try_compress(img, self.opts, path)

                            if data:
                                zipf.writestr(out_name, data)
                                self.on_log(f"OK   [{bname}] → {out_name} ({human_size(len(data))})")
                                self.on_status(path, "ok")
                            else:
                                self.on_log(f"FAIL [{bname}] could not fit into range.")
                                self.on_status(path, "fail")

                    except Exception as e:
                        self.on_log(f"ERR  [{os.path.basename(path)}] {e}")
                        self.on_status(path, "fail")

                    done += 1
                    self.on_progress(done, total)

            self.on_done(out_zip)

        except Exception as e:
            self.on_log(f"CRITICAL: {e}")
            self.on_done(None)


# ============================================================
#  MAIN APP
# ============================================================

class App(tb.Window):
    def __init__(self):
        super().__init__(title="Image Compressor", themename="cyborg")
        self.geometry("1200x820")
        self.minsize(1100, 750)

        init_icons()
        self.worker: CompressorWorker | None = None

        self._build_ui()

    # ----------------------------------------------------------
    def _build_ui(self):
        main = ttk.Frame(self, padding=10)
        main.pack(fill="both", expand=True)

        # ── Top bar ──────────────────────────────────────────
        top = ttk.Frame(main)
        top.pack(fill="x", pady=(0, 6))

        ttk.Button(top, text="➕ Select images", bootstyle=PRIMARY,
                   command=self.select_files).pack(side="left")
        ttk.Button(top, text="🗑 Clear list", bootstyle=SECONDARY,
                   command=self.clear_list).pack(side="left", padx=6)
        self.file_count_lbl = ttk.Label(top, text="No files loaded.")
        self.file_count_lbl.pack(side="left", padx=10)

        # ── Body (table + right sidebar) ─────────────────────
        body = ttk.Frame(main)
        body.pack(fill="both", expand=True)

        # Left: file table
        self.table = FileTable(body, on_select_callback=self.on_file_selected)
        self.table.pack(side="left", fill="both", expand=True)

        # Right: sidebar (settings + preview)
        sidebar = ttk.Frame(body, width=PREVIEW_PANEL_WIDTH)
        sidebar.pack(side="right", fill="y", padx=(8, 0))
        sidebar.pack_propagate(False)

        self._build_sidebar(sidebar)

        # ── Progress + status ─────────────────────────────────
        self.progress = ttk.Progressbar(main, maximum=100, bootstyle=SUCCESS)
        self.progress.pack(fill="x", pady=(8, 2))

        self.status_lbl = ttk.Label(main, text="Ready.")
        self.status_lbl.pack(anchor="w")

        # ── Log window ────────────────────────────────────────
        self.log = scrolledtext.ScrolledText(main, height=9, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=False, pady=(6, 4))

        # ── Bottom buttons ────────────────────────────────────
        bottom = ttk.Frame(main)
        bottom.pack(fill="x", pady=4)

        ttk.Button(bottom, text="▶ Start", bootstyle=SUCCESS,
                   command=self.start).pack(side="left", padx=4)
        ttk.Button(bottom, text="⏹ Stop", bootstyle=DANGER,
                   command=self.stop).pack(side="left")

# ── Footer ────────────────────────────────────────────
        footer = ttk.Label(
            main,
            text="Made by Pawel",
            foreground="#808080",
            font=("Arial", 8)
            )
        footer.pack(anchor="e", pady=(5, 0))

    # ----------------------------------------------------------
    def _build_sidebar(self, parent):
        # ── Till-safe output cap ──────────────────────────────
        size_frame = ttk.Labelframe(parent, text="Maximum output size", padding=8, bootstyle=INFO)
        size_frame.pack(fill="x", pady=(0, 8))

        self.size_var = tb.StringVar(value=list(DEFAULT_SIZE_RANGES.keys())[0])
        for label in DEFAULT_SIZE_RANGES:
            ttk.Radiobutton(size_frame, text=label,
                            variable=self.size_var, value=label).pack(anchor="w")

        # ── Options ───────────────────────────────────────────
        opt_frame = ttk.Labelframe(parent, text="Options", padding=8, bootstyle=INFO)
        opt_frame.pack(fill="x", pady=(0, 8))

        self.allow_png2jpeg = tb.BooleanVar(value=True)
        ttk.Checkbutton(opt_frame, text="Convert oversized PNG to JPEG (recommended)",
                        variable=self.allow_png2jpeg).pack(anchor="w")

        self.preserve_exif = tb.BooleanVar(value=False)
        ttk.Checkbutton(opt_frame, text="Preserve EXIF metadata (may increase size)",
                        variable=self.preserve_exif).pack(anchor="w")

        self.png_optimize = tb.BooleanVar(value=True)
        ttk.Checkbutton(opt_frame, text="Optimize PNG",
                        variable=self.png_optimize).pack(anchor="w")

        # ── Expert mode ───────────────────────────────────────
        expert = ttk.Labelframe(parent, text="Expert mode", padding=8, bootstyle=WARNING)
        expert.pack(fill="x", pady=(0, 8))

        self.max_w = tb.StringVar(value="1920")
        self.max_h = tb.StringVar(value="1080")
        self.qmin  = tb.StringVar(value="10")
        self.qmax  = tb.StringVar(value="92")
        self.steps = tb.StringVar(value="12")

        def _row(frame, label1, var1, label2, var2):
            r = ttk.Frame(frame)
            r.pack(fill="x", pady=2)
            ttk.Label(r, text=label1, width=12).pack(side="left")
            ttk.Entry(r, textvariable=var1, width=6).pack(side="left", padx=(0, 8))
            ttk.Label(r, text=label2, width=12).pack(side="left")
            ttk.Entry(r, textvariable=var2, width=6).pack(side="left")

        _row(expert, "Max width:", self.max_w,  "Max height:", self.max_h)
        _row(expert, "JPEG min Q:", self.qmin,  "JPEG max Q:", self.qmax)

        r3 = ttk.Frame(expert)
        r3.pack(fill="x", pady=2)
        ttk.Label(r3, text="Downscale steps:", width=16).pack(side="left")
        ttk.Entry(r3, textvariable=self.steps, width=5).pack(side="left")

        # ── Preview panel ─────────────────────────────────────
        self.preview = PreviewPanel(parent)
        self.preview.pack(fill="both", expand=True)

    # ----------------------------------------------------------
    def _parse_int(self, var: tb.StringVar, default: int) -> int:
        try:
            v = var.get().strip()
            return int(v) if v else default
        except ValueError:
            return default

    def _parse_int_or_none(self, var: tb.StringVar) -> int | None:
        try:
            v = var.get().strip()
            return int(v) if v else None
        except ValueError:
            return None

    # ----------------------------------------------------------
    def log_line(self, msg: str):
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def on_file_selected(self, path: str):
        self.preview.update_preview(path)

    # ----------------------------------------------------------
    def select_files(self):
        files = filedialog.askopenfilenames(
            title="Select images",
            filetypes=[
                ("Images", "*.jpg *.jpeg *.png *.webp *.bmp *.gif"),
                ("All files", "*.*"),
            ],
        )
        if not files:
            return

        added = 0
        for f in files:
            if len(self.table.get_all_paths()) >= MAX_FILES:
                self.log_line(f"⚠ Limit of {MAX_FILES} files reached — remaining files skipped.")
                break
            self.table.add_file(f)
            added += 1

        total = len(self.table.get_all_paths())
        self.file_count_lbl.configure(text=f"{total} file(s) loaded.")
        self.status_lbl.configure(text=f"Added {added} file(s). Total: {total}.")

    def clear_list(self):
        self.table.clear()
        thumbnail_cache.clear()
        self.file_count_lbl.configure(text="No files loaded.")
        self.status_lbl.configure(text="List cleared.")

    # ----------------------------------------------------------
    def start(self):
        paths = self.table.get_all_paths()
        if not paths:
            messagebox.showerror("Error", "No files selected.")
            return
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("Busy", "Compression already running.")
            return

        min_size, max_size = DEFAULT_SIZE_RANGES[self.size_var.get()]
        jpeg_min_q = self._parse_int(self.qmin, 10)
        jpeg_max_q = self._parse_int(self.qmax, 92)
        downscale_steps = self._parse_int(self.steps, 12)
        max_width = self._parse_int_or_none(self.max_w)
        max_height = self._parse_int_or_none(self.max_h)

        if not (1 <= jpeg_min_q <= jpeg_max_q <= 100):
            messagebox.showerror("Invalid JPEG quality", "Use values from 1 to 100, with minimum not greater than maximum.")
            return
        if downscale_steps < 0:
            messagebox.showerror("Invalid downscale steps", "Downscale steps cannot be negative.")
            return
        if (max_width is not None and max_width < 1) or (max_height is not None and max_height < 1):
            messagebox.showerror("Invalid resolution", "Maximum width and height must be positive numbers.")
            return

        opts = CompressOptions(
            min_size=int(min_size),
            max_size=int(max_size),
            allow_png_to_jpeg=self.allow_png2jpeg.get(),
            preserve_exif=self.preserve_exif.get(),
            png_optimize=self.png_optimize.get(),
            jpeg_min_q=jpeg_min_q,
            jpeg_max_q=jpeg_max_q,
            max_width=max_width,
            max_height=max_height,
            max_downscale_steps=downscale_steps,
        )

        self.progress["value"] = 0
        self.worker = CompressorWorker(
            paths, opts,
            on_status=lambda path, status: self.after(0, self.table.update_status, path, status),
            on_progress=lambda done, total: self.after(0, self.update_progress, done, total),
            on_log=lambda message: self.after(0, self.log_line, message),
            on_done=lambda zip_path: self.after(0, self.on_done, zip_path),
        )
        self.worker.start()
        self.status_lbl.configure(text="Working…")

    def stop(self):
        if self.worker:
            self.worker.stop()
            self.status_lbl.configure(text="Stopping…")

    def update_progress(self, done: int, total: int):
        self.progress["value"] = int(done * 100 / total)
        self.status_lbl.configure(text=f"Processing: {done}/{total}")

    def on_done(self, zip_path: str | None):
        if zip_path and os.path.exists(zip_path):
            # Optional sound
            if HAS_PYGAME and os.path.exists("done.mp3"):
                try:
                    pygame.mixer.music.load("done.mp3")
                    pygame.mixer.music.play()
                except Exception:
                    pass
            messagebox.showinfo("Done", f"Archive saved:\n{zip_path}")
            self.status_lbl.configure(text=f"Finished → {zip_path}")
        else:
            self.status_lbl.configure(text="Finished with errors.")


# ============================================================
#  ENTRY POINT
# ============================================================

if __name__ == "__main__":
    app = App()
    app.mainloop()
