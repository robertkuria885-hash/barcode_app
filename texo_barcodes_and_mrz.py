import os
import io
import base64
import re
import hmac
import hashlib
import uuid
import requests
import time
from collections import deque
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
import barcode
from barcode.writer import ImageWriter
from pdf417 import encode, render_image
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
import qrcode
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageEnhance, ImageFilter

try:
    import numpy as np
    import cv2
    cv2.setNumThreads(1)
except Exception:
    np = None
    cv2 = None

# Load environment variables
load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'your-super-secret-key-here')

if app.config['SECRET_KEY'] == 'your-super-secret-key-here' and os.getenv('FLASK_ENV') == 'production':
    raise RuntimeError("CRITICAL SECURITY ERROR: Default SECRET_KEY detected in production environment!")

# Use PostgreSQL in production if DATABASE_URL is set, otherwise fallback to local SQLite
basedir = os.path.abspath(os.path.dirname(__file__))
raw_db_url = os.getenv('DATABASE_URL', '').strip()
if raw_db_url:
    if raw_db_url.startswith("postgres://"):
        raw_db_url = raw_db_url.replace("postgres://", "postgresql://", 1)
    app.config['SQLALCHEMY_DATABASE_URI'] = raw_db_url
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {"pool_pre_ping": True}
else:
    app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{os.path.join(basedir, "texo_app.db")}?timeout=20'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# PRODUCTION SECURITY: Always enforce HTTPS secure persistent cookies on Render
IS_PRODUCTION = os.getenv('FLASK_ENV') == 'production' or bool(os.getenv('RENDER'))
app.config['SESSION_COOKIE_SECURE'] = IS_PRODUCTION
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
app.config['REMEMBER_COOKIE_DURATION'] = timedelta(days=30)
app.config['REMEMBER_COOKIE_SECURE'] = IS_PRODUCTION
app.config['REMEMBER_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'

db = SQLAlchemy(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["200 per day", "50 per hour"]
)

talisman = Talisman(app, content_security_policy={
    'default-src': ["'self'", "https://cdn.jsdelivr.net"],
    'script-src': ["'self'", "https://cdn.jsdelivr.net", "https://js.paystack.co", "'unsafe-inline'"],
    'style-src': ["'self'", "https://cdn.jsdelivr.net", "'unsafe-inline'"],
    'img-src': ["'self'", "data:", "blob:"],
    'connect-src': ["'self'", "https://api.paystack.co"],
    'frame-src': ["'self'", "https://checkout.paystack.com"]
})

# --- EXACT TRUST WALLET TRON ADDRESSES ---
WALLET_1 = "TKLndVfZEAKJxTwKc34cF7ZA5T6jg7Auf"
WALLET_2 = "TGh8z3hJRASL52pcDLw9YPmfmGNQdCkKWv"
WALLET_3 = "TUVEjB3qKhuEmVYJM3ouVjP6qsB6WMwL8P"
FINAL_MASTER_WALLET_4 = "TLxAgxKq4WkktpMTtyRqt65iMFKTIGfqT"

ROTATING_WALLETS = [WALLET_1, WALLET_2, WALLET_3]

# USDT TRC20 Contract Address on Tron Mainnet
USDT_TRC20_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"

# --- PAYSTACK LIVE CONFIGURATION ---
PAYSTACK_PUBLIC_KEY = os.getenv('PAYSTACK_PUBLIC_KEY', 'pk_live_53edf3c8260d346d8551d0a307f59d485ab1f961')
PAYSTACK_SECRET_KEY = os.getenv('PAYSTACK_SECRET_KEY', '').strip()
PAYSTACK_WEBHOOK_SECRET = os.getenv('PAYSTACK_WEBHOOK_SECRET', '').strip()
KES_PER_CREDIT = float(os.getenv('KES_PER_CREDIT', '100'))
KES_PER_PASSPORT_CREDIT = float(os.getenv('KES_PER_PASSPORT_CREDIT', '500'))
USDT_PER_PASSPORT_CREDIT = float(os.getenv('USDT_PER_PASSPORT_CREDIT', '5'))

STATE_IINS = {
    'AL': '636033', 'AK': '636059', 'AZ': '636026', 'AR': '636021',
    'CA': '636014', 'CO': '636020', 'CT': '636006', 'DE': '636011',
    'DC': '636043', 'FL': '636010', 'GA': '636055', 'HI': '636047',
    'ID': '636050', 'IL': '636035', 'IN': '636037', 'IA': '636018',
    'KS': '636022', 'KY': '636046', 'LA': '636007', 'ME': '636041',
    'MD': '636003', 'MA': '636002', 'MI': '636032', 'MN': '636038',
    'MS': '636051', 'MO': '636030', 'MT': '636008', 'NE': '636054',
    'NV': '636049', 'NH': '636039', 'NJ': '636036', 'NM': '636009',
    'NY': '636001', 'NC': '636004', 'ND': '636034', 'OH': '636023',
    'OK': '636058', 'OR': '636029', 'PA': '636025', 'RI': '636052',
    'SC': '636005', 'SD': '636042', 'TN': '636053', 'TX': '636015',
    'UT': '636040', 'VT': '636024', 'VA': '636000', 'WA': '636045',
    'WV': '636061', 'WI': '636031', 'WY': '636060', 'AS': '604427',
    'GU': '636019', 'MP': '604430', 'PR': '604431', 'VI': '636062',
    'US': '636027'
}

CANADA_PROVINCE_IINS = {
    'Ontario': '636012', 'Quebec': '604428', 'British Columbia': '636028',
    'Alberta': '604432', 'Manitoba': '604434', 'Saskatchewan': '604434',
    'Nova Scotia': '636013', 'New Brunswick': '636017', 'Newfoundland and Labrador': '636016',
    'Prince Edward Island': '604426', 'Northwest Territories': '604434',
    'Nunavut': '604433', 'Yukon': '604429'
}

# --- EXACT MEASURED PASSPORT TEMPLATE COORDINATES (Normalized 0.0 to 1.0 ratios) ---
PASSPORT_LAYOUTS = {
    'GBR': {
        'bg_file': 'uk_passport_bg.png',
        'photo': (0.149, 0.600, 0.220, 0.193),
        'ghost_photo': (0.643, 0.206, 0.163, 0.162, 118),
        'signature_box': (0.608, 0.778, 0.220, 0.032),
        'text_color': (20, 22, 26),
        'text_stroke': 0.25,
        'font_size_ratio': 0.0135,
        'mrz_font_ratio': 0.0205,
        'mrz_right_bound': 0.885,
        'row_right_bound': 0.885,
        'fields': {
            'doc_number':      (0.608, 0.578),
            'surname':         (0.382, 0.608),
            'given_names':     (0.382, 0.641),
            'dob':             (0.382, 0.695),
            'sex':             (0.382, 0.722),
            'place_of_birth':  (0.458, 0.722),
            'issue_date':      (0.382, 0.751),
            'authority':       (0.608, 0.751),
            'expiry':          (0.382, 0.781),
        },
        'mrz_line1': (0.125, 0.848),
        'mrz_line2': (0.125, 0.876),
    },
    'USA': {
        'bg_file': 'us_passport_bg.png',
        'photo': (0.068, 0.610, 0.240, 0.228),
        'ghost_photo': None,
        'signature_box': (0.335, 0.406, 0.320, 0.030),
        'text_color': (22, 24, 30),
        'text_stroke': 0.25,
        'font_size_ratio': 0.0130,
        'mrz_font_ratio': 0.0200,
        'mrz_right_bound': 0.865,
        'row_right_bound': 0.865,
        'fields': {
            'doc_number':      (0.648, 0.570),
            'surname':         (0.346, 0.606),
            'given_names':     (0.346, 0.641),
            'dob':             (0.346, 0.712),
            'sex':             (0.346, 0.748),
            'place_of_birth':  (0.514, 0.748),
            'issue_date':      (0.346, 0.785),
            'expiry':          (0.346, 0.821),
            'amendment':       (0.648, 0.821),
        },
        'mrz_line1': (0.072, 0.906),
        'mrz_line2': (0.072, 0.939),
    }
}

# --- IN-MEMORY TEMPLATE, FONT & CASCADE CACHE (ZERO DISK READS ON CLICK) ---
SUPPORTED_IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tiff', '.tif')
_TEMPLATE_RAM_CACHE = {}
_FONT_RAM_CACHE = {}
_FACE_CASCADE = None

def resolve_template_path(filename):
    """Finds the template image regardless of file extension (.png, .jpg, .jpeg, .webp, etc.)."""
    templates_dir = os.path.join(basedir, 'static', 'templates')
    exact_path = os.path.join(templates_dir, filename)
    if os.path.exists(exact_path):
        return exact_path

    base_name, _ = os.path.splitext(filename)
    for ext in SUPPORTED_IMAGE_EXTS:
        candidate = os.path.join(templates_dir, base_name + ext)
        if os.path.exists(candidate):
            return candidate
        upper_candidate = os.path.join(templates_dir, base_name + ext.upper())
        if os.path.exists(upper_candidate):
            return upper_candidate

    return exact_path

def enhance_passport_template_image(img):
    """Upscales low-resolution templates smoothly without oversharpening background grain."""
    if img.width < 1100:
        scale = 1100 / max(1, img.width)
        img = img.resize((1100, int(img.height * scale)), Image.Resampling.BILINEAR)
    r, g, b, a = img.split()
    rgb = Image.merge("RGB", (r, g, b))
    rgb = ImageEnhance.Contrast(rgb).enhance(1.06)
    rgb = ImageEnhance.Color(rgb).enhance(1.04)
    r2, g2, b2 = rgb.split()
    return Image.merge("RGBA", (r2, g2, b2, a))

def get_cached_template(template_code):
    """Returns a pre-scaled 1100px-wide RGBA template copy directly from RAM in <2ms."""
    if template_code in _TEMPLATE_RAM_CACHE:
        return _TEMPLATE_RAM_CACHE[template_code].copy()

    layout = PASSPORT_LAYOUTS.get(template_code)
    if not layout:
        return None

    bg_path = resolve_template_path(layout['bg_file'])
    if not os.path.exists(bg_path):
        raise FileNotFoundError(f"Template background missing in static/templates/ for: {layout['bg_file']}")

    with Image.open(bg_path) as raw_bg:
        base_img = ImageOps.exif_transpose(raw_bg).convert("RGBA")

    target_w = 1100
    if base_img.width < target_w:
        base_img = enhance_passport_template_image(base_img)
    elif base_img.width > target_w:
        ratio = target_w / base_img.width
        base_img = base_img.resize((target_w, int(base_img.height * ratio)), Image.Resampling.BILINEAR)

    _TEMPLATE_RAM_CACHE[template_code] = base_img
    return base_img.copy()

def get_cached_font(font_path, size):
    key = (font_path, size)
    if key in _FONT_RAM_CACHE:
        return _FONT_RAM_CACHE[key]
    try:
        if os.path.exists(font_path):
            f = ImageFont.truetype(font_path, size)
            _FONT_RAM_CACHE[key] = f
            return f
    except Exception:
        pass
    return ImageFont.load_default()

def get_face_cascade():
    global _FACE_CASCADE
    if _FACE_CASCADE is None and cv2 is not None:
        try:
            cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
            _FACE_CASCADE = cv2.CascadeClassifier(cascade_path)
        except Exception:
            _FACE_CASCADE = False
    return _FACE_CASCADE if _FACE_CASCADE else None

def crop_to_passport_portrait(photo_img):
    """Detects the face and crops to standard ICAO head-and-shoulders framing so selfies zoom cleanly like a passport photo."""
    rgba = photo_img.convert("RGBA")
    W, H = rgba.size
    face_cascade = get_face_cascade()
    if W < 40 or H < 40 or face_cascade is None or cv2 is None or np is None:
        return rgba

    try:
        rgb = np.array(rgba.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(int(W * 0.14), int(H * 0.14)))
        if len(faces) == 0:
            return rgba

        fx, fy, fw, fh = max(faces, key=lambda r: r[2] * r[3])
        cx = fx + fw * 0.5

        top = max(0, int(fy - fh * 0.85))
        bottom = min(H, int(fy + fh + fh * 0.95))
        crop_h = max(1, bottom - top)

        target_w = int(crop_h * 0.82)
        left = max(0, int(cx - target_w * 0.5))
        right = min(W, left + target_w)
        if right - left < target_w and left > 0:
            left = max(0, right - target_w)

        if (right - left) >= int(fw * 1.3) and (bottom - top) >= int(fh * 1.6):
            return rgba.crop((left, top, right, bottom))
    except Exception:
        pass
    return rgba

def refine_cutout_matte_and_tone(cutout_rgba):
    """Trims background edge halos by 1px, feathers alpha smoothly, and balances portrait contrast."""
    r, g, b, a = cutout_rgba.split()
    a_clean = a.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(radius=0.8))

    rgb = Image.merge("RGB", (r, g, b))
    rgb = ImageOps.autocontrast(rgb, cutoff=1)
    rgb = ImageEnhance.Contrast(rgb).enhance(1.05)
    r2, g2, b2 = rgb.split()
    return Image.merge("RGBA", (r2, g2, b2, a_clean))

def remove_photo_background(photo_img):
    """Ultra-fast portrait background removal (<25ms on Render vCPU, <6MB RAM) with crisp cutout quality."""
    rgba = crop_to_passport_portrait(photo_img.convert("RGBA"))

    # 1. Preserve existing transparency if already cut out
    if rgba.getchannel("A").getextrema()[0] < 240:
        return refine_cutout_matte_and_tone(rgba)

    # 2. Vectorized OpenCV LAB border flood-fill + central torso protection (~15ms, zero EM loop hang)
    if cv2 is not None and np is not None:
        try:
            sw = 180
            sh = max(32, int(sw * (rgba.height / max(1, rgba.width))))
            rgb_small = np.array(rgba.convert("RGB").resize((sw, sh), Image.Resampling.BILINEAR))
            lab = cv2.cvtColor(rgb_small, cv2.COLOR_RGB2LAB)

            # floodFill mask must be (sh + 2, sw + 2)
            ff_mask = np.zeros((sh + 2, sw + 2), np.uint8)

            # Protect central face & upper-shoulders oval so skin/clothing is never eaten
            cv2.ellipse(
                ff_mask[1:-1, 1:-1],
                (sw // 2, int(sh * 0.50)),
                (int(sw * 0.24), int(sh * 0.34)),
                0, 0, 360, 2, -1
            )
            cv2.ellipse(
                ff_mask[1:-1, 1:-1],
                (sw // 2, int(sh * 0.88)),
                (int(sw * 0.36), int(sh * 0.18)),
                0, 0, 360, 2, -1
            )

            lo_diff = (15, 15, 15)
            up_diff = (15, 15, 15)
            flags = 8 | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE | (1 << 8)

            seeds = [
                (0, 0), (sw - 1, 0), (sw // 4, 0), (sw // 2, 0), ((3 * sw) // 4, 0),
                (0, int(sh * 0.20)), (sw - 1, int(sh * 0.20)),
                (0, int(sh * 0.45)), (sw - 1, int(sh * 0.45)),
                (0, int(sh * 0.70)), (sw - 1, int(sh * 0.70)),
            ]
            work_lab = lab.copy()
            for sx, sy in seeds:
                if ff_mask[sy + 1, sx + 1] == 0:
                    cv2.floodFill(work_lab, ff_mask, (sx, sy), 0, lo_diff, up_diff, flags)

            bg_mask = (ff_mask[1:-1, 1:-1] == 1).astype(np.uint8) * 255
            fg_bin = cv2.bitwise_not(bg_mask)

            # Keep largest central connected foreground component
            num_labels, labels, _, _ = cv2.connectedComponentsWithStats(fg_bin, connectivity=8)
            if num_labels > 1:
                center_patch = labels[int(sh * 0.35):int(sh * 0.90), int(sw * 0.32):int(sw * 0.68)]
                vals, counts = np.unique(center_patch[center_patch > 0], return_counts=True)
                if len(vals) > 0:
                    best_lbl = vals[np.argmax(counts)]
                    fg_bin = np.where(labels == best_lbl, 255, 0).astype(np.uint8)

            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
            fg_bin = cv2.morphologyEx(fg_bin, cv2.MORPH_CLOSE, kernel, iterations=1)
            fg_bin = cv2.GaussianBlur(fg_bin, (5, 5), 1.1)

            fg_ratio = float(np.count_nonzero(fg_bin > 128)) / float(sw * sh)
            if 0.15 <= fg_ratio <= 0.90:
                mask_full = Image.fromarray(fg_bin, mode="L").resize(rgba.size, Image.Resampling.BILINEAR)
                r, g, b, _ = rgba.split()
                return refine_cutout_matte_and_tone(Image.merge("RGBA", (r, g, b, mask_full)))
        except Exception:
            pass

    # 3. Pure-Pillow fallback multi-zone YCbCr flood-fill + skin-tone protection
    work_max = 160
    scale = min(1.0, work_max / max(rgba.width, rgba.height))
    sw = max(1, int(rgba.width * scale))
    sh = max(1, int(rgba.height * scale))
    small = rgba.resize((sw, sh), Image.Resampling.BILINEAR)
    px = small.load()

    def to_ycbcr(r, g, b):
        y = 0.299 * r + 0.587 * g + 0.114 * b
        cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
        cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b
        return y, cb, cr

    def is_protected_center_skin(x, y, y_v, cb_v, cr_v):
        if int(sw * 0.24) <= x <= int(sw * 0.76) and int(sh * 0.14) <= y <= int(sh * 0.82):
            if 77.0 <= cb_v <= 127.0 and 134.0 <= cr_v <= 175.0 and y_v >= 45.0:
                return True
        return False

    top_refs = [to_ycbcr(*px[x, y][:3]) for y in range(min(4, sh)) for x in range(0, sw, 3)]
    left_refs = [to_ycbcr(*px[x, y][:3]) for x in range(min(5, sw)) for y in range(int(sh * 0.08), int(sh * 0.68), 3)]
    right_refs = [to_ycbcr(*px[sw - 1 - x, y][:3]) for x in range(min(5, sw)) for y in range(int(sh * 0.08), int(sh * 0.68), 3)]

    def mean_ycbcr(samples):
        if not samples:
            return (200.0, 128.0, 128.0)
        n = float(len(samples))
        return (
            sum(s[0] for s in samples) / n,
            sum(s[1] for s in samples) / n,
            sum(s[2] for s in samples) / n,
        )

    zone_refs = [mean_ycbcr(top_refs), mean_ycbcr(left_refs), mean_ycbcr(right_refs)]

    def min_zone_dist_sq(y, cb, cr):
        best = 1e12
        for zy, zcb, zcr in zone_refs:
            dy = (y - zy) * 0.65
            dcb = (cb - zcb) * 2.4
            dcr = (cr - zcr) * 2.4
            d = dy * dy + dcb * dcb + dcr * dcr
            if d < best:
                best = d
        return best

    hard_thresh = 2900.0
    step_thresh = 620.0

    visited = bytearray(sw * sh)
    mask_bytes = bytearray([255] * (sw * sh))
    queue = deque()

    def try_seed(x, y):
        idx = y * sw + x
        if not visited[idx]:
            visited[idx] = 1
            y_val, cb_val, cr_val = to_ycbcr(*px[x, y][:3])
            if not is_protected_center_skin(x, y, y_val, cb_val, cr_val):
                if min_zone_dist_sq(y_val, cb_val, cr_val) <= hard_thresh * 1.3:
                    mask_bytes[idx] = 0
                    queue.append((x, y, y_val, cb_val, cr_val))

    for x in range(sw):
        try_seed(x, 0)
        try_seed(x, min(sh - 1, int(sh * 0.12)))
    for y in range(int(sh * 0.80)):
        try_seed(0, y)
        try_seed(min(sw - 1, 2), y)
        try_seed(sw - 1, y)
        try_seed(max(0, sw - 3), y)

    while queue:
        cx, cy, cy_v, ccb_v, ccr_v = queue.popleft()
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < sw and 0 <= ny < sh:
                nidx = ny * sw + nx
                if not visited[nidx]:
                    visited[nidx] = 1
                    ny_v, ncb_v, ncr_v = to_ycbcr(*px[nx, ny][:3])
                    if is_protected_center_skin(nx, ny, ny_v, ncb_v, ncr_v):
                        continue
                    step_d = ((ny_v - cy_v) * 0.65) ** 2 + ((ncb_v - ccb_v) * 2.1) ** 2 + ((ncr_v - ccr_v) * 2.1) ** 2
                    if min_zone_dist_sq(ny_v, ncb_v, ncr_v) <= hard_thresh and step_d <= step_thresh:
                        mask_bytes[nidx] = 0
                        queue.append((nx, ny, ny_v, ncb_v, ncr_v))

    mask_small = Image.frombytes("L", (sw, sh), bytes(mask_bytes))
    mask_small = mask_small.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    mask_full = mask_small.resize(rgba.size, Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=1.3))
    r, g, b, _ = rgba.split()
    return refine_cutout_matte_and_tone(Image.merge("RGBA", (r, g, b, mask_full)))

def fit_portrait_no_crop(cutout_rgba, box_w, box_h):
    """Fits any uploaded portrait flush to left/right shoulders, bottom border, and inside top edge."""
    alpha = cutout_rgba.getchannel("A")
    tight_alpha = alpha.point(lambda a: 255 if a > 35 else 0)
    bbox = tight_alpha.getbbox()
    subject = cutout_rgba.crop(bbox) if bbox else cutout_rgba

    top_pad = max(1, int(round(box_h * 0.015)))
    avail_h = max(1, box_h - top_pad)
    avail_w = max(1, box_w)

    scale_x = avail_w / max(1, subject.width)
    scale_y = avail_h / max(1, subject.height)
    ratio = scale_x / max(1e-6, scale_y)

    if 0.86 <= ratio <= 1.16:
        new_w = avail_w
        new_h = avail_h
    else:
        scale = max(scale_x, scale_y)
        new_w = max(1, int(round(subject.width * scale)))
        new_h = max(1, int(round(subject.height * scale)))

    resized_subject = subject.resize((new_w, new_h), Image.Resampling.BILINEAR)

    canvas = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    paste_x = (box_w - new_w) // 2
    paste_y = top_pad
    canvas.paste(resized_subject, (paste_x, paste_y), resized_subject)
    return canvas

def draw_auto_signature(base_img, sig_box, full_name, ink_color=(24, 28, 38)):
    """Draws a realistic handwritten-style signature with crossing strokes and flourishes."""
    if not sig_box or not full_name:
        return
    W, H = base_img.size
    sx, sy, sw, sh = sig_box
    box_w = max(40, int(W * sw))
    box_h = max(16, int(H * sh))

    sig_layer = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(sig_layer)

    font_candidates = [
        os.path.join(basedir, 'static', 'fonts', 'signature.ttf'),
        '/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf',
        'C:/Windows/Fonts/seguiemj.ttf',
        'C:/Windows/Fonts/timesi.ttf',
        os.path.join(basedir, 'static', 'fonts', 'sans.ttf'),
    ]
    sig_font = None
    font_size = max(12, int(box_h * 0.68))
    for fp in font_candidates:
        if os.path.exists(fp):
            sig_font = get_cached_font(fp, font_size)
            break
    if sig_font is None:
        sig_font = ImageFont.load_default()

    parts = [p for p in full_name.strip().split() if p]
    if len(parts) >= 2:
        sig_text = f"{parts[0][0]}. {parts[-1].title()}"
    else:
        sig_text = full_name.title()

    while font_size > 9 and hasattr(sig_font, 'getbbox'):
        tw = sdraw.textlength(sig_text, font=sig_font) if hasattr(sdraw, 'textlength') else sig_font.getbbox(sig_text)[2]
        if tw <= box_w * 0.78:
            break
        font_size -= 1
        if hasattr(sig_font, 'path'):
            sig_font = get_cached_font(sig_font.path, font_size)
        else:
            break

    pen_w = max(1, int(box_h * 0.048))
    ink = (*ink_color, 225)

    # Opening entry loop & initial crossbar
    sdraw.line([
        (int(box_w * 0.02), int(box_h * 0.52)),
        (int(box_w * 0.08), int(box_h * 0.14)),
        (int(box_w * 0.14), int(box_h * 0.64)),
        (int(box_w * 0.04), int(box_h * 0.42)),
        (int(box_w * 0.24), int(box_h * 0.38)),
    ], fill=ink, width=pen_w)

    # Signature text
    sdraw.text((int(box_w * 0.07), int(box_h * 0.14)), sig_text, fill=ink, font=sig_font)

    # Diagonal crossing stroke + trailing loop + underline sweep
    sdraw.line([
        (int(box_w * 0.34), int(box_h * 0.14)),
        (int(box_w * 0.58), int(box_h * 0.80)),
        (int(box_w * 0.76), int(box_h * 0.26)),
        (int(box_w * 0.88), int(box_h * 0.58)),
        (int(box_w * 0.62), int(box_h * 0.82)),
        (int(box_w * 0.06), int(box_h * 0.86)),
    ], fill=(*ink_color, 195), width=pen_w)

    tilted = sig_layer.rotate(3.5, resample=Image.Resampling.BILINEAR, expand=False)
    base_img.paste(tilted, (int(W * sx), int(H * sy)), tilted)

# --- DATABASE MODELS ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    credits = db.Column(db.Integer, default=0)
    passport_credits = db.Column(db.Integer, default=0)
    is_admin = db.Column(db.Boolean, default=False)

class TransactionHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    receipt_number = db.Column(db.String(100), unique=True, nullable=False)
    user_id = db.Column(db.Integer, nullable=True)  # Nullable to capture pre-signup payments
    temp_session_id = db.Column(db.String(100), nullable=True)
    credit_type = db.Column(db.String(30), default='standard')  # 'standard' (MRZ/Barcode) or 'passport'
    amount = db.Column(db.Float, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

class ActiveCheckoutSession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, unique=True, nullable=True)
    temp_session_id = db.Column(db.String(100), unique=True, nullable=True)
    assigned_wallet = db.Column(db.String(100), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)

# --- AUTOMATIC TABLE CREATION & RAM PRE-WARMING ON STARTUP ---
with app.app_context():
    db.create_all()
    migrations = [
        'ALTER TABLE active_checkout_session ADD COLUMN IF NOT EXISTS temp_session_id VARCHAR(100);',
        'ALTER TABLE transaction_history ADD COLUMN IF NOT EXISTS temp_session_id VARCHAR(100);',
        'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS passport_credits INTEGER DEFAULT 0;',
        "ALTER TABLE transaction_history ADD COLUMN IF NOT EXISTS credit_type VARCHAR(30) DEFAULT 'standard';",
    ]
    for sql in migrations:
        try:
            db.session.execute(db.text(sql))
            db.session.commit()
        except Exception:
            db.session.rollback()

    admin_user = User.query.filter_by(username='admin').first()
    if admin_user:
        admin_user.password = generate_password_hash('JuneJune2020@', method='scrypt')
        admin_user.credits = 999
        admin_user.passport_credits = 999
        admin_user.is_admin = True
        db.session.commit()
    else:
        admin_user = User(
            username='admin', 
            password=generate_password_hash('JuneJune2020@', method='scrypt'), 
            credits=999,
            passport_credits=999,
            is_admin=True
        )
        db.session.add(admin_user)
        db.session.commit()

    # Pre-warm templates and cascade into RAM so clicking Generate does zero disk reads
    for code in PASSPORT_LAYOUTS:
        try:
            get_cached_template(code)
        except Exception:
            pass
    get_face_cascade()

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

# --- SANITIZATION HELPER ---
def sanitize_input(val):
    if not val:
        return ""
    return re.sub(r'[^a-zA-Z0-9\s\-\<\./,]', '', str(val))

def sanitize_username(val):
    if not val:
        return ""
    return re.sub(r'[^a-zA-Z0-9\._\-@]', '', str(val).strip()).lower()

def normalize_credit_type(raw_type):
    val = str(raw_type or '').strip().lower()
    if val in ('passport', 'passport_layout', 'layout'):
        return 'passport'
    return 'standard'

# --- HELPER: BASE58 TO HEX CONVERSION FOR STRICT WALLET VERIFICATION ---
def base58_to_hex(address):
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    if not address or not address.startswith('T'):
        return ""
    
    n = 0
    for char in address:
        if char not in alphabet:
            return ""
        n = n * 58 + alphabet.index(char)
    
    combined = n.to_bytes(25, 'big')
    raw_payload = combined[1:-4]
    return raw_payload.hex().lower()

# --- PAYSTACK SECURITY & M-PESA HELPERS ---
def normalize_kenyan_phone(raw_phone):
    if not raw_phone:
        return None
    cleaned = re.sub(r'[\s\-\(\)]', '', str(raw_phone).strip())
    if cleaned.startswith('+254'):
        normalized = cleaned
    elif cleaned.startswith('254'):
        normalized = '+' + cleaned
    elif cleaned.startswith('0') and len(cleaned) == 10:
        normalized = '+254' + cleaned[1:]
    elif (cleaned.startswith('7') or cleaned.startswith('1')) and len(cleaned) == 9:
        normalized = '+254' + cleaned
    else:
        return None

    if re.match(r'^\+254(7|1)\d{8}$', normalized):
        return normalized
    return None

def verify_paystack_webhook_signature(raw_body, headers):
    sig_header = headers.get('Paystack-Signature', '')
    if sig_header and PAYSTACK_WEBHOOK_SECRET:
        try:
            timestamp = None
            v1_signatures = []
            for part in sig_header.split(','):
                if '=' not in part:
                    continue
                k, v = part.split('=', 1)
                k = k.strip()
                v = v.strip()
                if k == 't' and v.isdigit():
                    timestamp = int(v)
                elif k == 'v1' and ':' in v:
                    _, hex_sig = v.split(':', 1)
                    v1_signatures.append(hex_sig.lower())

            if timestamp is not None and abs(int(time.time()) - timestamp) <= 300:
                signed_payload = f"{timestamp}.".encode('utf-8') + raw_body
                expected = hmac.new(
                    PAYSTACK_WEBHOOK_SECRET.encode('utf-8'),
                    signed_payload,
                    hashlib.sha512
                ).hexdigest().lower()
                for candidate in v1_signatures:
                    if hmac.compare_digest(expected, candidate):
                        return True
        except Exception:
            pass

    legacy_sig = headers.get('x-paystack-signature', '').strip().lower()
    if legacy_sig and PAYSTACK_SECRET_KEY:
        expected_legacy = hmac.new(
            PAYSTACK_SECRET_KEY.encode('utf-8'),
            raw_body,
            hashlib.sha512
        ).hexdigest().lower()
        if hmac.compare_digest(expected_legacy, legacy_sig):
            return True

    return False

def finalize_paystack_credit_grant(reference):
    if not PAYSTACK_SECRET_KEY:
        return False, "Paystack secret key is not configured on the server."

    if not re.match(r'^PSK-[a-f0-9]{32}$', str(reference)):
        return False, "Invalid payment reference format."

    existing_tx = TransactionHistory.query.filter_by(receipt_number=reference).first()
    if existing_tx:
        return True, "Already credited."

    try:
        verify_res = requests.get(
            f"https://api.paystack.co/transaction/verify/{reference}",
            headers={"Authorization": f"Bearer {PAYSTACK_SECRET_KEY}"},
            timeout=12
        )
        if verify_res.status_code != 200:
            return False, "Unable to verify transaction with Paystack."

        payload = verify_res.json()
        if not payload.get('status'):
            return False, "Paystack verification returned false status."

        tx_data = payload.get('data') or {}
        if tx_data.get('status') != 'success':
            return False, f"Payment status is {tx_data.get('status')}."

        if tx_data.get('currency') != 'KES':
            return False, "Invalid transaction currency."

        metadata = tx_data.get('metadata') or {}
        credit_type = normalize_credit_type(metadata.get('credit_type', 'standard'))
        unit_price_kes = KES_PER_PASSPORT_CREDIT if credit_type == 'passport' else KES_PER_CREDIT

        try:
            credits_to_add = int(metadata.get('credits', 0))
            expected_subunits = int(metadata.get('expected_amount_subunits', 0))
        except (ValueError, TypeError):
            return False, "Corrupted transaction metadata."

        if credits_to_add < 1 or credits_to_add > 1000:
            return False, "Invalid credit quantity."

        min_required_subunits = max(expected_subunits, int(round(credits_to_add * unit_price_kes * 100)))
        paid_subunits = int(tx_data.get('amount', 0))
        if paid_subunits < min_required_subunits:
            return False, "Paid amount is less than required credit cost."

        raw_user_id = metadata.get('user_id')
        user_id_val = int(raw_user_id) if raw_user_id not in (None, '', 'None') else None
        temp_id_val = str(metadata.get('temp_session_id')) if metadata.get('temp_session_id') else None

        if user_id_val is None and not temp_id_val:
            return False, "Missing recipient session metadata."

        if TransactionHistory.query.filter_by(receipt_number=reference).first():
            return True, "Already credited."

        new_tx = TransactionHistory(
            receipt_number=reference,
            user_id=user_id_val,
            temp_session_id=None if user_id_val else temp_id_val,
            credit_type=credit_type,
            amount=float(credits_to_add)
        )
        db.session.add(new_tx)

        if user_id_val is not None:
            if credit_type == 'passport':
                User.query.filter_by(id=user_id_val).update(
                    {"passport_credits": User.passport_credits + credits_to_add},
                    synchronize_session=False
                )
            else:
                User.query.filter_by(id=user_id_val).update(
                    {"credits": User.credits + credits_to_add},
                    synchronize_session=False
                )

        db.session.commit()
        label = "Passport Layout" if credit_type == 'passport' else "MRZ/Barcode"
        return True, f"Successfully credited {credits_to_add} {label} credit(s)."
    except Exception as err:
        db.session.rollback()
        if TransactionHistory.query.filter_by(receipt_number=reference).first():
            return True, "Already credited."
        return False, f"Credit fulfillment error: {str(err)}"

# --- AUTH ROUTES ---
@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute")
def login():
    if current_user.is_authenticated:
        return redirect(url_for('barcode_page'))

    if request.method == 'POST':
        username = sanitize_username(request.form.get('username'))
        password = request.form.get('password', '')
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            session.permanent = True
            login_user(user, remember=True)
            try:
                temp_id = session.get('visitor_session_id')
                if temp_id:
                    pending_txs = TransactionHistory.query.filter_by(temp_session_id=temp_id, user_id=None).all()
                    for tx in pending_txs:
                        tx.user_id = user.id
                        if normalize_credit_type(tx.credit_type) == 'passport':
                            user.passport_credits = (user.passport_credits or 0) + int(tx.amount)
                        else:
                            user.credits = (user.credits or 0) + int(tx.amount)
                    db.session.commit()
            except Exception:
                db.session.rollback()
            next_page = request.args.get('next')
            if next_page and next_page.startswith('/'):
                return redirect(next_page)
            return redirect(url_for('barcode_page'))
        flash('Invalid username or password', 'danger')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
@limiter.limit("5 per minute")
def register():
    if current_user.is_authenticated:
        return redirect(url_for('barcode_page'))

    if request.method == 'POST':
        username = sanitize_username(request.form.get('username'))
        password = request.form.get('password', '')
        if User.query.filter_by(username=username).first():
            flash('Username already exists', 'danger')
            return redirect(url_for('register'))
        
        try:
            hashed_password = generate_password_hash(password, method='scrypt')
            new_user = User(username=username, password=hashed_password, credits=0, passport_credits=0)
            db.session.add(new_user)
            db.session.commit()
            
            temp_id = session.get('visitor_session_id')
            if temp_id:
                pending_txs = TransactionHistory.query.filter_by(temp_session_id=temp_id, user_id=None).all()
                for tx in pending_txs:
                    tx.user_id = new_user.id
                    if normalize_credit_type(tx.credit_type) == 'passport':
                        new_user.passport_credits += int(tx.amount)
                    else:
                        new_user.credits += int(tx.amount)
                db.session.commit()
            
            session.permanent = True
            login_user(new_user, remember=True)
        except Exception:
            db.session.rollback()
            flash('Registration error occurred. Please try again.', 'danger')
            return redirect(url_for('register'))

        return redirect(url_for('barcode_page'))
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

# --- MAIN APP ROUTES ---
@app.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('barcode_page'))
    return redirect(url_for('login'))

@app.route('/barcode')
@login_required
def barcode_page():
    return render_template('barcode.html')

@app.route('/mrz')
@login_required
def mrz_page():
    return render_template('mrz.html')

@app.route('/checkout')
def checkout_page():
    now = datetime.utcnow()
    
    if not current_user.is_authenticated:
        if 'visitor_session_id' not in session or not session['visitor_session_id']:
            session['visitor_session_id'] = str(uuid.uuid4())
    
    identifier_filter = {'user_id': current_user.id} if current_user.is_authenticated else {'temp_session_id': session.get('visitor_session_id')}
    session_record = ActiveCheckoutSession.query.filter_by(**identifier_filter).first()
    
    if not session_record or session_record.expires_at < now:
        seed_val = current_user.id if current_user.is_authenticated else hash(str(session.get('visitor_session_id', 'default')))
        index = (abs(seed_val) + int(now.timestamp())) % len(ROTATING_WALLETS)
        assigned_wallet = ROTATING_WALLETS[index]
        expiry_time = now + timedelta(minutes=15)
        
        try:
            if session_record:
                session_record.assigned_wallet = assigned_wallet
                session_record.expires_at = expiry_time
            else:
                session_record = ActiveCheckoutSession(
                    user_id=current_user.id if current_user.is_authenticated else None,
                    temp_session_id=None if current_user.is_authenticated else session.get('visitor_session_id'),
                    assigned_wallet=assigned_wallet,
                    expires_at=expiry_time
                )
                db.session.add(session_record)
            db.session.commit()
        except Exception:
            db.session.rollback()
    else:
        assigned_wallet = session_record.assigned_wallet

    qr = qrcode.QRCode(box_size=10, border=2)
    qr.add_data(assigned_wallet)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    qr_base64 = base64.b64encode(buffered.getvalue()).decode('utf-8')

    remaining_seconds = int((session_record.expires_at - now).total_seconds())

    return render_template(
        'checkout.html', 
        assigned_wallet=assigned_wallet,
        final_master_wallet=FINAL_MASTER_WALLET_4,
        qr_base64=qr_base64,
        remaining_seconds=remaining_seconds,
        paystack_public_key=PAYSTACK_PUBLIC_KEY,
        kes_per_credit=KES_PER_CREDIT,
        kes_per_passport_credit=KES_PER_PASSPORT_CREDIT,
        usdt_per_passport_credit=USDT_PER_PASSPORT_CREDIT
    )

@app.route('/admin', methods=['GET', 'POST'])
@login_required
def admin_dashboard():
    if not current_user.is_admin:
        flash('Access unauthorized.', 'danger')
        return redirect(url_for('barcode_page'))

    if request.method == 'POST':
        action = request.form.get('action')
        target_user_id = request.form.get('user_id', type=int)
        target_user = db.session.get(User, target_user_id) if target_user_id else None

        if not target_user:
            flash('User not found.', 'danger')
            return redirect(url_for('admin_dashboard'))

        if action == 'update_credits':
            new_credits = request.form.get('credits', type=int)
            new_passport_credits = request.form.get('passport_credits', type=int)
            updated_parts = []
            if new_credits is not None and new_credits >= 0:
                target_user.credits = new_credits
                updated_parts.append(f"MRZ/Barcode credits to {new_credits}")
            if new_passport_credits is not None and new_passport_credits >= 0:
                target_user.passport_credits = new_passport_credits
                updated_parts.append(f"Passport Layout credits to {new_passport_credits}")
            if updated_parts:
                db.session.commit()
                flash(f"Updated {' and '.join(updated_parts)} for {target_user.username}.", 'success')

        elif action == 'update_passport_credits':
            new_passport_credits = request.form.get('passport_credits', type=int)
            if new_passport_credits is not None and new_passport_credits >= 0:
                target_user.passport_credits = new_passport_credits
                db.session.commit()
                flash(f'Updated Passport Layout credits for {target_user.username} to {new_passport_credits}.', 'success')

        elif action == 'reset_password':
            new_pwd = request.form.get('new_password', '').strip()
            if len(new_pwd) < 6:
                flash('New password must be at least 6 characters.', 'danger')
            else:
                target_user.password = generate_password_hash(new_pwd, method='scrypt')
                db.session.commit()
                flash(f'Password reset successfully for {target_user.username}.', 'success')

        return redirect(url_for('admin_dashboard'))

    users = User.query.order_by(User.id.desc()).all()
    user_map = {u.id: u.username for u in users}
    transactions = TransactionHistory.query.order_by(TransactionHistory.timestamp.desc()).all()

    return render_template(
        'admin.html',
        users=users,
        transactions=transactions,
        user_map=user_map
    )

# --- SECURE API ENDPOINTS ---
@app.route('/api/generate-barcode', methods=['POST'])
@login_required
@limiter.limit("10 per minute")
def api_generate_barcode():
    db_user = db.session.get(User, current_user.id)
    if not db_user.is_admin and db_user.credits < 1:
        return jsonify({'error': 'Insufficient credits! Please top up via USDT or M-Pesa.'}), 403
    try:
        form_data = request.form
        tab_type = sanitize_input(form_data.get('active_tab', 'us'))

        if tab_type == 'us':
            daq = sanitize_input(form_data.get('daq', ''))
            vehicle_class = sanitize_input(form_data.get('us_class', ''))
            
            raw_restrictions = sanitize_input(form_data.get('restrictions', '')).strip()
            restrictions = 'NONE' if not raw_restrictions or raw_restrictions.lower() == 'none' else raw_restrictions.upper()
            
            raw_endorsements = sanitize_input(form_data.get('endorsements', '')).strip()
            endorsements = 'NONE' if not raw_endorsements or raw_endorsements.lower() == 'none' else raw_endorsements.upper()
            
            exp_date = sanitize_input(form_data.get('exp_date', ''))
            
            raw_dcs = sanitize_input(form_data.get('dcs', '')).upper()
            raw_dac = sanitize_input(form_data.get('dac', '')).upper()
            if raw_dcs and raw_dac and raw_dcs in raw_dac:
                raw_dac = raw_dac.replace(raw_dcs, '').strip()
            
            dcs = raw_dcs[:20]
            dac = raw_dac[:15]
            dad = sanitize_input(form_data.get('dad', '')).upper()[:15]
            
            ddf_flag = 'T' if len(raw_dcs) > 20 else 'N'
            ddg_flag = 'T' if len(raw_dac) > 15 else 'N'
            ddh_flag = 'T' if len(sanitize_input(form_data.get('dad', '')).upper()) > 15 else 'N'
            
            dob = sanitize_input(form_data.get('dob', ''))
            issue_date = sanitize_input(form_data.get('issue_date', ''))
            height = "".join([c for c in sanitize_input(form_data.get('height', '')) if c.isdigit()])
            weight = "".join([c for c in sanitize_input(form_data.get('weight', '')) if c.isdigit()])
            eyes = sanitize_input(form_data.get('eyes', '')).upper()
            
            raw_hair = sanitize_input(form_data.get('hair', '')).strip().upper()
            hair = raw_hair if raw_hair and raw_hair != 'NONE' else ''
            
            address = sanitize_input(form_data.get('address', ''))
            city = sanitize_input(form_data.get('city', ''))
            
            state_code = sanitize_input(form_data.get('us_state', 'IL')).upper()
            iin = STATE_IINS.get(state_code, '636035')
            zip_code = sanitize_input(form_data.get('zip', ''))
            sex = sanitize_input(form_data.get('sex', ''))
            dcf = sanitize_input(form_data.get('dcf', 'USA-A89234110')).upper()
            dcg = "USA"

            dda_choice = sanitize_input(form_data.get('dda', '')).strip().upper()
            ddk_choice = sanitize_input(form_data.get('ddk', '')).strip().upper()

            columns_input = sanitize_input(form_data.get('pdf_columns', 'Auto'))
            columns = (int(columns_input) - 2) if columns_input.isdigit() and 3 <= int(columns_input) <= 30 else (int(columns_input) if columns_input.isdigit() and 1 <= int(columns_input) <= 30 else None)
            scale_factor = 3 if sanitize_input(form_data.get('export_resolution', '6X')) == '6X' else 2

            lines = [f"@\n\rANSI {iin}1002DL00410288DL"]
            if daq: lines.append(f"DAQ{daq}")
            if vehicle_class: lines.append(f"DCA{vehicle_class}")
            if restrictions: lines.append(f"DCB{restrictions}")
            if endorsements: lines.append(f"DCD{endorsements}")
            if exp_date: lines.append(f"DBA{exp_date}")
            if dcs: lines.append(f"DCS{dcs}")
            if dac: lines.append(f"DAC{dac}")
            if dad: lines.append(f"DAD{dad}")
            if ddf_flag: lines.append(f"DDF{ddf_flag}")
            if ddg_flag: lines.append(f"DDG{ddg_flag}")
            if ddh_flag: lines.append(f"DDH{ddh_flag}")
            if dob: lines.append(f"DBB{dob}")
            if issue_date: lines.append(f"DBD{issue_date}")
            if height: lines.append(f"DAU{height}")
            if weight: lines.append(f"DAW{weight}")
            if eyes: lines.append(f"DAY{eyes}")
            if hair: lines.append(f"DAZ{hair}")
            if address: lines.append(f"DAG{address}")
            if city: lines.append(f"DAI{city}")
            if state_code: lines.append(f"DAJ{state_code}")
            if zip_code: lines.append(f"DAK{zip_code}")
            if dcf: lines.append(f"DCF{dcf}")
            if dcg: lines.append(f"DCG{dcg}")
            if sex: lines.append(f"DBC{sex}")
            
            if dda_choice == 'YES':
                lines.append("DDAF")
            elif dda_choice == 'NO':
                lines.append("DDAN")

            if ddk_choice == 'YES':
                lines.append("DDK1")
            elif ddk_choice == 'NO':
                lines.append("DDK0")

            payload_str = "\n".join(lines) + "\n"
            payload = payload_str.encode('latin1')

            codes = encode(payload, columns=columns) if columns else encode(payload)
            image = render_image(codes, scale=scale_factor)
            rv = io.BytesIO()
            image.save(rv, format="PNG", compress_level=1)
            encoded_image = base64.b64encode(rv.getvalue()).decode('utf-8')
            message_payload = payload_str

        elif tab_type == 'canada':
            daq = sanitize_input(form_data.get('ca_daq', ''))
            vehicle_class = sanitize_input(form_data.get('ca_class', ''))
            
            raw_ca_restrictions = sanitize_input(form_data.get('ca_restrictions', '')).strip()
            restrictions = 'NONE' if not raw_ca_restrictions or raw_ca_restrictions.lower() == 'none' else raw_ca_restrictions.upper()
            
            raw_ca_endorsements = sanitize_input(form_data.get('ca_endorsements', '')).strip()
            endorsements = 'NONE' if not raw_ca_endorsements or raw_ca_endorsements.lower() == 'none' else raw_ca_endorsements.upper()
            
            exp_date = sanitize_input(form_data.get('ca_exp', ''))
            
            raw_dcs = sanitize_input(form_data.get('ca_dcs', '')).upper()
            raw_dac = sanitize_input(form_data.get('ca_dac', '')).upper()
            if raw_dcs and raw_dac and raw_dcs in raw_dac:
                raw_dac = raw_dac.replace(raw_dcs, '').strip()
            
            dcs = raw_dcs[:20]
            dac = raw_dac[:15]
            dad = sanitize_input(form_data.get('ca_dad', '')).upper()[:15]
            
            ddf_flag = 'T' if len(raw_dcs) > 20 else 'N'
            ddg_flag = 'T' if len(raw_dac) > 15 else 'N'
            ddh_flag = 'T' if len(sanitize_input(form_data.get('ca_dad', '')).upper()) > 15 else 'N'
            
            dob = sanitize_input(form_data.get('ca_dob', ''))
            issue_date = sanitize_input(form_data.get('ca_issue', ''))
            height = "".join([c for c in sanitize_input(form_data.get('ca_height', '')) if c.isdigit()])
            weight = "".join([c for c in sanitize_input(form_data.get('ca_weight', '')) if c.isdigit()])
            eyes = sanitize_input(form_data.get('ca_eyes', '')).upper()
            
            raw_ca_hair = sanitize_input(form_data.get('ca_hair', '')).strip().upper()
            hair = raw_ca_hair if raw_ca_hair and raw_ca_hair != 'NONE' else ''
            
            address = sanitize_input(form_data.get('ca_address', ''))
            city = sanitize_input(form_data.get('ca_city', ''))
            
            province_name = sanitize_input(form_data.get('ca_province', 'Ontario'))
            iin = CANADA_PROVINCE_IINS.get(province_name, '636012')
            state_code = sanitize_input(form_data.get('ca_state_code', 'ON')).upper()
            postal = sanitize_input(form_data.get('ca_postal', ''))
            sex = sanitize_input(form_data.get('ca_sex', ''))
            dcf = sanitize_input(form_data.get('ca_dcf', 'CAN-H12345678')).upper()
            dcg = "CAN"

            ca_ddk_choice = sanitize_input(form_data.get('ca_ddk', '')).strip().upper()

            columns_input = sanitize_input(form_data.get('ca_pdf_columns', 'Auto'))
            columns = (int(columns_input) - 2) if columns_input.isdigit() and 3 <= int(columns_input) <= 30 else (int(columns_input) if columns_input.isdigit() and 1 <= int(columns_input) <= 30 else None)
            scale_factor = 3 if sanitize_input(form_data.get('ca_export_resolution', '6X')) == '6X' else 2

            lines = [f"@\n\rANSI {iin}1002DL00410288DL"]
            if daq: lines.append(f"DAQ{daq}")
            if vehicle_class: lines.append(f"DCA{vehicle_class}")
            if restrictions: lines.append(f"DCB{restrictions}")
            if endorsements: lines.append(f"DCD{endorsements}")
            if exp_date: lines.append(f"DBA{exp_date}")
            if dcs: lines.append(f"DCS{dcs}")
            if dac: lines.append(f"DAC{dac}")
            if dad: lines.append(f"DAD{dad}")
            if ddf_flag: lines.append(f"DDF{ddf_flag}")
            if ddg_flag: lines.append(f"DDG{ddg_flag}")
            if ddh_flag: lines.append(f"DDH{ddh_flag}")
            if dob: lines.append(f"DBB{dob}")
            if issue_date: lines.append(f"DBD{issue_date}")
            if height: lines.append(f"DAU{height}")
            if weight: lines.append(f"DAW{weight}")
            if eyes: lines.append(f"DAY{eyes}")
            if hair: lines.append(f"DAZ{hair}")
            if address: lines.append(f"DAG{address}")
            if city: lines.append(f"DAI{city}")
            if state_code: lines.append(f"DAJ{state_code}")
            if postal: lines.append(f"DAK{postal}")
            if dcf: lines.append(f"DCF{dcf}")
            if dcg: lines.append(f"DCG{dcg}")
            if sex: lines.append(f"DBC{sex}")

            if ca_ddk_choice == 'YES':
                lines.append("DDK1")
            elif ca_ddk_choice == 'NO':
                lines.append("DDK0")

            payload_str = "\n".join(lines) + "\n"
            payload = payload_str.encode('latin1')

            codes = encode(payload, columns=columns) if columns else encode(payload)
            image = render_image(codes, scale=scale_factor)
            rv = io.BytesIO()
            image.save(rv, format="PNG", compress_level=1)
            encoded_image = base64.b64encode(rv.getvalue()).decode('utf-8')
            message_payload = payload_str

        else:
            code_data = sanitize_input(form_data.get('uk_licence', 'SMITJ90151AZ9EE'))
            Code39 = barcode.get_barcode_class('code39')
            rv = io.BytesIO()
            Code39(code_data, writer=ImageWriter()).write(rv)
            encoded_image = base64.b64encode(rv.getvalue()).decode('utf-8')
            message_payload = f"UK-DL-1D: {code_data} | Region: {sanitize_input(form_data.get('uk_region', 'DVLA'))}"

        if not db_user.is_admin:
            try:
                rows_updated = User.query.filter_by(id=db_user.id).filter(User.credits >= 1).update(
                    {"credits": User.credits - 1}, synchronize_session=False
                )
                db.session.commit()
                if rows_updated == 0:
                    db.session.rollback()
                    return jsonify({'error': 'Insufficient credits! Please top up via USDT or M-Pesa.'}), 403
                db.session.refresh(db_user)
            except Exception as db_err:
                db.session.rollback()
                return jsonify({'error': f'Database transaction error: {str(db_err)}'}), 500

        return jsonify({
            'success': True, 
            'message': message_payload,
            'image_base64': encoded_image,
            'remaining_credits': db_user.credits,
            'remaining_passport_credits': db_user.passport_credits or 0
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

def calculate_check_digit(data_str):
    weights = [7, 3, 1]
    total_sum = 0
    for i, char in enumerate(data_str):
        char_upper = char.upper()
        if char_upper.isdigit():
            val = int(char_upper)
        elif 'A' <= char_upper <= 'Z':
            val = ord(char_upper) - ord('A') + 10
        else:
            val = 0
        weight = weights[i % 3]
        total_sum += val * weight
    return str(total_sum % 10)

def format_visual_passport_date(date_str, style='GBR'):
    if not date_str:
        return ""
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        en_months = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
        fr_months = ["JAN", "FEV", "MAR", "AVR", "MAI", "JUIN", "JUIL", "AOUT", "SEP", "OCT", "NOV", "DEC"]
        m_idx = dt.month - 1
        if style == 'GBR':
            return f"{dt.day:02d} {en_months[m_idx]}/{fr_months[m_idx]} {dt.strftime('%y')}"
        else:
            return f"{dt.day:02d} {en_months[m_idx].title()} {dt.year}"
    except Exception:
        return date_str

def render_passport_document(template_code, photo_file, field_values, line1, line2):
    layout = PASSPORT_LAYOUTS.get(template_code)
    if not layout:
        return None

    base_img = get_cached_template(template_code)
    if base_img is None:
        return None
    W, H = base_img.size

    if photo_file and photo_file.filename:
        with Image.open(photo_file.stream) as raw_photo:
            user_photo = ImageOps.exif_transpose(raw_photo).convert("RGBA")
        # Downscale large phone photos to <=520px for fast <25ms background segmentation
        user_photo.thumbnail((520, 520), Image.Resampling.BILINEAR)
        # Remove any photo background so underlying holograms and security patterns show through
        user_photo = remove_photo_background(user_photo)

        px, py, pw, ph = layout['photo']
        box_w, box_h = max(1, int(W * pw)), max(1, int(H * ph))
        fitted_photo = fit_portrait_no_crop(user_photo, box_w, box_h)
        base_img.paste(fitted_photo, (int(W * px), int(H * py)), fitted_photo)

        if layout.get('ghost_photo'):
            gx, gy, gw, gh, alpha_val = layout['ghost_photo']
            g_w, g_h = max(1, int(W * gw)), max(1, int(H * gh))
            fitted_ghost = fit_portrait_no_crop(user_photo, g_w, g_h)
            gray_ghost = fitted_ghost.convert("L")
            orig_alpha = fitted_ghost.getchannel("A")
            scaled_alpha = orig_alpha.point(lambda a: int(a * (alpha_val / 255.0)))
            ghost = Image.merge("RGBA", (gray_ghost, gray_ghost, gray_ghost, scaled_alpha))
            base_img.paste(ghost, (int(W * gx), int(H * gy)), ghost)

    draw = ImageDraw.Draw(base_img)

    sans_path = os.path.join(basedir, 'static', 'fonts', 'sans.ttf')
    ocrb_path = os.path.join(basedir, 'static', 'fonts', 'OCRB.ttf')
    base_field_font_size = max(11, int(H * layout['font_size_ratio']))
    stroke_w = layout.get('text_stroke', 0)

    # Fit MRZ font strictly inside exact left and right passport edges so 44 chars never overflow
    mrz_left_x = int(W * layout['mrz_line1'][0])
    mrz_right_x = int(W * layout.get('mrz_right_bound', 0.88))
    mrz_max_width = max(50, mrz_right_x - mrz_left_x)
    mrz_font_size = max(10, int(H * layout['mrz_font_ratio']))
    mrz_font = get_cached_font(ocrb_path, mrz_font_size)

    while mrz_font_size > 8:
        w1 = draw.textlength(line1, font=mrz_font) if hasattr(draw, 'textlength') else mrz_font.getbbox(line1)[2]
        w2 = draw.textlength(line2, font=mrz_font) if hasattr(draw, 'textlength') else mrz_font.getbbox(line2)[2]
        if max(w1, w2) <= mrz_max_width:
            break
        mrz_font_size -= 1
        mrz_font = get_cached_font(ocrb_path, mrz_font_size)

    fields_coords = layout['fields']
    right_margin_x = int(W * layout.get('row_right_bound', 0.88))

    sorted_ys = sorted({round(fy, 4) for _, fy in fields_coords.values()})
    min_row_gap_px = H
    for idx in range(len(sorted_ys) - 1):
        gap = int(H * (sorted_ys[idx + 1] - sorted_ys[idx]))
        if gap > 4:
            min_row_gap_px = min(min_row_gap_px, gap)
    max_row_text_height = max(10, int(min_row_gap_px * 0.56))

    for key, (fx, fy) in fields_coords.items():
        val = " ".join(str(field_values.get(key, '')).split())
        if not val:
            continue

        start_x = int(W * fx)
        start_y = int(H * fy)

        next_x = right_margin_x
        for other_key, (ofx, ofy) in fields_coords.items():
            if other_key != key and abs(ofy - fy) < 0.02 and ofx > fx:
                candidate_x = int(W * ofx) - int(W * 0.018)
                if candidate_x < next_x:
                    next_x = candidate_x

        max_field_width = max(20, next_x - start_x)
        cur_font_size = min(base_field_font_size, max_row_text_height)
        cur_font = get_cached_font(sans_path, cur_font_size)

        while cur_font_size > 8:
            text_w = draw.textlength(val, font=cur_font) if hasattr(draw, 'textlength') else cur_font.getbbox(val)[2]
            if text_w <= max_field_width:
                break
            cur_font_size -= 1
            cur_font = get_cached_font(sans_path, cur_font_size)

        while len(val) > 1:
            text_w = draw.textlength(val, font=cur_font) if hasattr(draw, 'textlength') else cur_font.getbbox(val)[2]
            if text_w <= max_field_width:
                break
            val = val[:-1]

        draw.text(
            (start_x, start_y),
            val,
            fill=layout['text_color'],
            font=cur_font,
            stroke_width=stroke_w,
            stroke_fill=layout['text_color']
        )

    holder_full_name = f"{field_values.get('given_names', '')} {field_values.get('surname', '')}".strip()
    draw_auto_signature(base_img, layout.get('signature_box'), holder_full_name, ink_color=layout['text_color'])

    mx1, my1 = layout['mrz_line1']
    mx2, my2 = layout['mrz_line2']
    draw.text((int(W * mx1), int(H * my1)), line1, fill=(18, 20, 24), font=mrz_font, stroke_width=0.25, stroke_fill=(18, 20, 24))
    draw.text((int(W * mx2), int(H * my2)), line2, fill=(18, 20, 24), font=mrz_font, stroke_width=0.25, stroke_fill=(18, 20, 24))

    # Fast PNG compression (compress_level=1) matches data:image/png;base64 in mrz.html
    out_buf = io.BytesIO()
    base_img.convert("RGB").save(out_buf, format="PNG", compress_level=1)
    return base64.b64encode(out_buf.getvalue()).decode('utf-8')

@app.route('/api/generate-mrz', methods=['POST'])
@login_required
@limiter.limit("10 per minute")
def api_generate_mrz():
    db_user = db.session.get(User, current_user.id)
    raw_template_choice = sanitize_input(request.form.get('template_choice', 'NONE')).upper()
    is_passport_layout = raw_template_choice in PASSPORT_LAYOUTS

    if not db_user.is_admin:
        if is_passport_layout:
            if (db_user.passport_credits or 0) < 1:
                return jsonify({'error': f'Insufficient credits! Please top up Passport Layout credits (KES {int(KES_PER_PASSPORT_CREDIT)}) via USDT or M-Pesa.'}), 403
        else:
            if (db_user.credits or 0) < 1:
                return jsonify({'error': 'Insufficient credits! Please top up via USDT or M-Pesa.'}), 403
    try:
        form_data = request.form
        doc_type = sanitize_input(form_data.get('document_type', 'P')).upper()[:1] or 'P'
        issuing_country = sanitize_input(form_data.get('issuing_country', 'GBR')).upper()[:3] or 'GBR'
        surname = sanitize_input(form_data.get('surname', '')).upper()
        given_names = sanitize_input(form_data.get('given_names', '')).upper()
        doc_number = sanitize_input(form_data.get('doc_number', '')).upper()
        nationality = sanitize_input(form_data.get('nationality', issuing_country)).upper()[:3]
        dob = sanitize_input(form_data.get('dob', ''))
        issue_date = sanitize_input(form_data.get('issue_date', ''))
        expiry = sanitize_input(form_data.get('expiry', ''))
        sex = sanitize_input(form_data.get('sex', 'M')).strip().upper()[:1] or 'M'
        personal_no = sanitize_input(form_data.get('personal_no', '')).upper()
        place_of_birth = sanitize_input(form_data.get('place_of_birth', '')).upper()
        template_choice = sanitize_input(form_data.get('template_choice', issuing_country)).upper()
        if template_choice == 'GBR':
            authority = 'HMPO'
        else:
            authority = sanitize_input(form_data.get('authority', 'United States Department of State'))
        client_render = form_data.get('client_render') == '1'

        def format_mrz_date(date_str):
            if not date_str: return "000000"
            parts = date_str.split('-')
            if len(parts) == 3:
                return parts[0][2:] + parts[1] + parts[2]
            return "000000"

        b_date = format_mrz_date(dob)
        e_date = format_mrz_date(expiry)

        clean_surname = surname.replace(' ', '<')
        clean_given = given_names.replace(' ', '<')
        name_field = f"{clean_surname}<<{clean_given}"
        line1 = f"{doc_type}<{issuing_country}{name_field}"
        line1 = line1.ljust(44, '<')[:44]

        doc_num_field = doc_number.ljust(9, '<')[:9]
        doc_num_cd = calculate_check_digit(doc_num_field)

        dob_field = b_date.ljust(6, '<')[:6]
        dob_cd = calculate_check_digit(dob_field)

        exp_field = e_date.ljust(6, '<')[:6]
        exp_cd = calculate_check_digit(exp_field)

        pers_field = personal_no.ljust(14, '<')[:14]
        pers_cd = calculate_check_digit(pers_field)

        composite_data = f"{doc_num_field}{doc_num_cd}{dob_field}{dob_cd}{exp_field}{exp_cd}{pers_field}{pers_cd}"
        composite_cd = calculate_check_digit(composite_data)

        line2_core = f"{doc_num_field}{doc_num_cd}{nationality}{dob_field}{dob_cd}{sex}{exp_field}{exp_cd}{pers_field}{pers_cd}{composite_cd}"
        line2 = line2_core.ljust(44, '<')[:44]

        mrz_result = f"{line1}\n{line2}"

        rendered_image_b64 = None
        if not client_render and template_choice in PASSPORT_LAYOUTS:
            visual_fields = {
                'doc_type': doc_type,
                'issuing_country': issuing_country,
                'doc_number': doc_number,
                'surname': surname,
                'given_names': given_names,
                'nationality': 'BRITISH CITIZEN' if template_choice == 'GBR' else 'UNITED STATES OF AMERICA',
                'dob': format_visual_passport_date(dob, template_choice),
                'sex': sex,
                'place_of_birth': place_of_birth,
                'issue_date': format_visual_passport_date(issue_date, template_choice),
                'authority': authority,
                'expiry': format_visual_passport_date(expiry, template_choice),
                'amendment': 'SEE PAGE 27' if template_choice == 'USA' else '',
            }
            photo_file = request.files.get('photo')
            rendered_image_b64 = render_passport_document(
                template_choice, photo_file, visual_fields, line1, line2
            )

        if not db_user.is_admin:
            try:
                if is_passport_layout:
                    rows_updated = User.query.filter_by(id=db_user.id).filter(User.passport_credits >= 1).update(
                        {"passport_credits": User.passport_credits - 1}, synchronize_session=False
                    )
                    db.session.commit()
                    if rows_updated == 0:
                        db.session.rollback()
                        return jsonify({'error': f'Insufficient credits! Please top up Passport Layout credits (KES {int(KES_PER_PASSPORT_CREDIT)}) via USDT or M-Pesa.'}), 403
                else:
                    rows_updated = User.query.filter_by(id=db_user.id).filter(User.credits >= 1).update(
                        {"credits": User.credits - 1}, synchronize_session=False
                    )
                    db.session.commit()
                    if rows_updated == 0:
                        db.session.rollback()
                        return jsonify({'error': 'Insufficient credits! Please top up via USDT or M-Pesa.'}), 403
                db.session.refresh(db_user)
            except Exception as db_err:
                db.session.rollback()
                return jsonify({'error': f'Database transaction error: {str(db_err)}'}), 500

        return jsonify({
            'success': True,
            'message': mrz_result,
            'line1': line1,
            'line2': line2,
            'image_base64': rendered_image_b64,
            'remaining_credits': db_user.credits,
            'remaining_passport_credits': db_user.passport_credits or 0
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@app.route('/api/verify-usdt-topup', methods=['POST'])
@limiter.limit("10 per minute")
def verify_usdt_topup():
    data = request.get_json() or {}
    txid = sanitize_input(data.get('txid', '')).strip()
    credit_type = normalize_credit_type(data.get('credit_type', 'standard'))
    try:
        credits_to_add = int(data.get('credits', 1))
    except (ValueError, TypeError):
        credits_to_add = 1
    
    if not txid:
        return jsonify({'error': 'Transaction hash (TXID) is required'}), 400

    required_usdt = float(credits_to_add) * (USDT_PER_PASSPORT_CREDIT if credit_type == 'passport' else 1.0)

    try:
        existing_tx = TransactionHistory.query.filter_by(receipt_number=txid).first()
        if existing_tx:
            return jsonify({'error': 'This transaction hash has already been redeemed!'}), 400

        tx_url = f"https://api.trongrid.io/v1/transactions/{txid}"
        headers = {}
        tron_api_key = os.getenv('TRON_PRO_API_KEY')
        if tron_api_key:
            headers['TRON-PRO-API-KEY'] = tron_api_key

        tx_res = None
        for attempt in range(3):
            try:
                tx_res = requests.get(tx_url, headers=headers, timeout=10)
                if tx_res.status_code == 200:
                    break
            except requests.RequestException:
                pass
            time.sleep(1.5)

        if not tx_res or tx_res.status_code != 200:
            return jsonify({'error': 'Transaction could not be found on the Tron network yet. Please wait a moment and try again.'}), 400

        tx_json = tx_res.json()
        data_list = tx_json.get('data', [])
        if not data_list:
            return jsonify({'error': 'Invalid TXID or transaction has not propagated yet.'}), 400

        tx_info = data_list[0]
        
        if tx_info.get('ret', [{}])[0].get('contractRet') != 'SUCCESS':
            return jsonify({'error': 'Transaction failed or is unconfirmed on the blockchain.'}), 400

        identifier_filter = {'user_id': current_user.id} if current_user.is_authenticated else {'temp_session_id': session.get('visitor_session_id')}
        active_session = ActiveCheckoutSession.query.filter_by(**identifier_filter).first()
        target_wallet = active_session.assigned_wallet if active_session else ROTATING_WALLETS[0]

        raw_data = tx_info.get('raw_data', {})
        contract = raw_data.get('contract', [{}])[0]
        contract_type = contract.get('type')

        is_valid_transfer = False
        if contract_type == 'TriggerSmartContract':
            value_dict = contract.get('parameter', {}).get('value', {})
            contract_addr_hex = value_dict.get('contract_address', '')
            usdt_contract_hex = base58_to_hex(USDT_TRC20_CONTRACT).lower()
            data_payload = value_dict.get('data', '')
            
            if contract_addr_hex.lower() == usdt_contract_hex and data_payload.startswith('a9059cbb') and len(data_payload) >= 136:
                recipient_hex_padded = data_payload[8:72]
                recipient_hex = recipient_hex_padded[-40:].lower()
                target_wallet_hex = base58_to_hex(target_wallet).lower()
                
                amount_hex = data_payload[72:136]
                transferred_amount_units = int(amount_hex, 16)
                transferred_usdt = transferred_amount_units / (10 ** 6)
                
                if target_wallet_hex and recipient_hex == target_wallet_hex and transferred_usdt >= required_usdt:
                    is_valid_transfer = True

        if not is_valid_transfer:
            return jsonify({'error': 'Transaction does not match a valid target USDT transfer amount for this session.'}), 400

        try:
            user_id_val = current_user.id if current_user.is_authenticated else None
            temp_id_val = None if current_user.is_authenticated else session.get('visitor_session_id')

            new_tx = TransactionHistory(
                receipt_number=txid,
                user_id=user_id_val,
                temp_session_id=temp_id_val,
                credit_type=credit_type,
                amount=float(credits_to_add)
            )
            db.session.add(new_tx)

            if current_user.is_authenticated:
                db_user = db.session.get(User, current_user.id)
                if credit_type == 'passport':
                    db_user.passport_credits = (db_user.passport_credits or 0) + credits_to_add
                else:
                    db_user.credits = (db_user.credits or 0) + credits_to_add

            db.session.commit()
        except Exception as commit_err:
            db.session.rollback()
            return jsonify({'error': f'Failed to record transaction: {str(commit_err)}'}), 500

        current_credits = current_user.credits if current_user.is_authenticated else (credits_to_add if credit_type == 'standard' else 0)
        current_passport_credits = (current_user.passport_credits or 0) if current_user.is_authenticated else (credits_to_add if credit_type == 'passport' else 0)
        label = "Passport Layout" if credit_type == 'passport' else "MRZ/Barcode"

        return jsonify({
            'success': True,
            'message': f'Successfully verified! {credits_to_add} {label} credit(s) added.',
            'credit_type': credit_type,
            'new_credits': current_credits,
            'new_passport_credits': current_passport_credits
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': f'Verification error: {str(e)}'}), 500

# --- PAYSTACK M-PESA STK PUSH ENDPOINTS ---
@app.route('/api/paystack/stk-push', methods=['POST'])
@limiter.limit("5 per minute")
def api_paystack_stk_push():
    if not PAYSTACK_SECRET_KEY:
        return jsonify({'error': 'M-Pesa payment gateway is not configured on the server yet.'}), 503

    data = request.get_json() or {}
    phone_normalized = normalize_kenyan_phone(data.get('phone'))
    if not phone_normalized:
        return jsonify({'error': 'Please enter a valid Kenyan M-Pesa number (e.g., 0712345678 or +254712345678).'}), 400

    credit_type = normalize_credit_type(data.get('credit_type', 'standard'))
    unit_price_kes = KES_PER_PASSPORT_CREDIT if credit_type == 'passport' else KES_PER_CREDIT

    try:
        credits_to_add = int(data.get('credits', 1))
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid credit amount.'}), 400

    if credits_to_add < 1 or credits_to_add > 1000:
        return jsonify({'error': 'Credits must be between 1 and 1000.'}), 400

    if not current_user.is_authenticated:
        if 'visitor_session_id' not in session or not session['visitor_session_id']:
            session['visitor_session_id'] = str(uuid.uuid4())

    user_id_val = current_user.id if current_user.is_authenticated else None
    temp_id_val = None if current_user.is_authenticated else session.get('visitor_session_id')

    raw_email = str(data.get('email', '')).strip()
    if re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', raw_email) and not raw_email.lower().endswith('.local'):
        customer_email = raw_email
    elif current_user.is_authenticated and '@' in current_user.username and '.' in current_user.username and not current_user.username.lower().endswith('.local'):
        customer_email = current_user.username
    else:
        slug = f"user{user_id_val}" if user_id_val else f"guest{str(temp_id_val)[:8]}"
        customer_email = f"{slug}@texoapp.com"

    kes_amount = round(credits_to_add * unit_price_kes, 2)
    if kes_amount > 150000:
        return jsonify({'error': 'Amount exceeds M-Pesa single transaction limit of KES 150,000.'}), 400

    amount_subunits = int(round(kes_amount * 100))
    reference = f"PSK-{uuid.uuid4().hex}"

    payload = {
        "email": customer_email,
        "amount": amount_subunits,
        "currency": "KES",
        "reference": reference,
        "mobile_money": {
            "phone": phone_normalized,
            "provider": "mpesa"
        },
        "metadata": {
            "user_id": user_id_val,
            "temp_session_id": temp_id_val,
            "credit_type": credit_type,
            "credits": credits_to_add,
            "expected_amount_subunits": amount_subunits,
            "phone": phone_normalized
        }
    }

    try:
        ps_res = requests.post(
            "https://api.paystack.co/charge",
            headers={
                "Authorization": f"Bearer {PAYSTACK_SECRET_KEY}",
                "Content-Type": "application/json"
            },
            json=payload,
            timeout=15
        )
        ps_json = ps_res.json()

        if ps_res.status_code not in (200, 201) or not ps_json.get('status'):
            err_msg = ps_json.get('message', 'Failed to send M-Pesa STK push prompt.')
            return jsonify({'error': err_msg}), 400

        charge_data = ps_json.get('data') or {}
        return jsonify({
            'success': True,
            'reference': reference,
            'status': charge_data.get('status', 'pay_offline'),
            'display_text': charge_data.get('display_text', 'STK Push sent! Enter your M-Pesa PIN on your phone to complete payment.'),
            'kes_amount': kes_amount,
            'credits': credits_to_add,
            'credit_type': credit_type
        })
    except requests.RequestException:
        return jsonify({'error': 'Network error connecting to Paystack. Please try again.'}), 502

@app.route('/api/paystack/status/<reference>', methods=['GET'])
@limiter.limit("30 per minute")
def api_paystack_status(reference):
    if not re.match(r'^PSK-[a-f0-9]{32}$', str(reference)):
        return jsonify({'error': 'Invalid reference.'}), 400

    existing_tx = TransactionHistory.query.filter_by(receipt_number=reference).first()
    if existing_tx:
        tx_type = normalize_credit_type(existing_tx.credit_type)
        new_credits = current_user.credits if current_user.is_authenticated else (int(existing_tx.amount) if tx_type == 'standard' else 0)
        new_passport_credits = (current_user.passport_credits or 0) if current_user.is_authenticated else (int(existing_tx.amount) if tx_type == 'passport' else 0)
        label = "Passport Layout" if tx_type == 'passport' else "MRZ/Barcode"
        return jsonify({
            'paid': True,
            'status': 'success',
            'credit_type': tx_type,
            'message': f'Payment confirmed! {int(existing_tx.amount)} {label} credit(s) added.',
            'new_credits': new_credits,
            'new_passport_credits': new_passport_credits
        })

    credited, msg = finalize_paystack_credit_grant(reference)
    if credited:
        tx_now = TransactionHistory.query.filter_by(receipt_number=reference).first()
        tx_type = normalize_credit_type(tx_now.credit_type) if tx_now else 'standard'
        new_credits = current_user.credits if current_user.is_authenticated else (int(tx_now.amount) if (tx_now and tx_type == 'standard') else 0)
        new_passport_credits = (current_user.passport_credits or 0) if current_user.is_authenticated else (int(tx_now.amount) if (tx_now and tx_type == 'passport') else 0)
        return jsonify({
            'paid': True,
            'status': 'success',
            'credit_type': tx_type,
            'message': msg,
            'new_credits': new_credits,
            'new_passport_credits': new_passport_credits
        })

    return jsonify({
        'paid': False,
        'status': 'pending',
        'message': 'Waiting for M-Pesa PIN confirmation...'
    })

@app.route('/api/paystack/webhook', methods=['POST'])
@limiter.exempt
def api_paystack_webhook():
    raw_body = request.get_data()
    if not verify_paystack_webhook_signature(raw_body, request.headers):
        return jsonify({'error': 'Invalid webhook signature'}), 401

    try:
        event = request.get_json(silent=True) or {}
    except Exception:
        return jsonify({'error': 'Malformed JSON'}), 400

    if event.get('event') == 'charge.success':
        data = event.get('data') or {}
        reference = data.get('reference', '')
        if str(reference).startswith('PSK-'):
            finalize_paystack_credit_grant(reference)

    return jsonify({'status': 'ok'}), 200

# --- CRON-JOB KEEP-ALIVE ENDPOINT ---
@app.route('/ping', methods=['GET', 'HEAD'])
@limiter.exempt
@talisman(force_https=False)
def ping():
    return "OK", 200

if __name__ == '__main__':
    if os.getenv('FLASK_ENV') == 'production':
        raise RuntimeError("Production environment detected: Do not run via app.run(). Use a WSGI server like Gunicorn instead (e.g., gunicorn -w 4 -b 0.0.0.0:5000 app:app).")
    app.run(debug=True, port=5000)
