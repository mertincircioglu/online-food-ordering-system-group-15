import io
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode, urlparse

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps, UnidentifiedImageError
from psycopg2 import errors as pg_errors
from starlette.middleware.sessions import SessionMiddleware

from auth import (
    flash,
    get_current_user,
    hash_password,
    invalidate_current_user,
    password_signature,
    pop_flashes,
    verify_password,
)
from db import clear_sql_log, execute_query, fetch_all, fetch_one, get_db, get_sql_log, start_sql_log

logger = logging.getLogger("biteflow")

ENABLE_DOCS = os.getenv("ENABLE_DOCS", "false").lower() == "true"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
_DEFAULT_SECRET_KEY = "biteflow-cmpe341-group15-secret-key-2026"
_SECRET_KEY = os.getenv("SECRET_KEY", _DEFAULT_SECRET_KEY)
if _SECRET_KEY == _DEFAULT_SECRET_KEY:
    logger.warning("BiteFlow is using the default SECRET_KEY fallback; set a random SECRET_KEY in production.")

app = FastAPI(
    title="BiteFlow - Online Food Ordering System (Group 15)",
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url="/redoc" if ENABLE_DOCS else None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
)

# Thread-safe, owner-bound bounded cache carrying executed POST SQL across 303 redirects
_redirect_sql_cache: dict[str, tuple[float, Optional[int], str, str, list]] = {}
_sql_cache_lock = threading.Lock()
_SQL_CACHE_TTL_SECONDS = 120
_SQL_CACHE_MAX_ENTRIES = 200
_MAX_REQUEST_BODY_BYTES = 6 * 1024 * 1024
_SENSITIVE_SQL_PATHS = {"/login", "/register", "/profile/password"}

_CSP_HEADER = (
    "default-src 'self'; "
    "img-src 'self' data: https://*.tile.openstreetmap.org https://server.arcgisonline.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "script-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "object-src 'none'"
)


def _prune_sql_cache_locked():
    now = time.time()
    expired = [k for k, (ts, _, _, _, _) in list(_redirect_sql_cache.items()) if now - ts > _SQL_CACHE_TTL_SECONDS]
    for k in expired:
        _redirect_sql_cache.pop(k, None)
    while len(_redirect_sql_cache) > _SQL_CACHE_MAX_ENTRIES:
        oldest_key = next(iter(_redirect_sql_cache))
        _redirect_sql_cache.pop(oldest_key, None)


def _is_same_origin_post(request: Request) -> bool:
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site != "same-origin":
        return False

    origin = (request.headers.get("origin") or "").strip()
    referer = (request.headers.get("referer") or "").strip()
    expected_host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
        or ""
    ).split(",")[0].strip().lower()

    source_url = origin or referer
    if source_url:
        parsed_host = (urlparse(source_url).netloc or "").strip().lower()
        return bool(parsed_host and expected_host and parsed_host == expected_host)

    # Reject browser-cookie-bearing POST requests missing all origin/fetch metadata
    if "session" in request.cookies and not sec_fetch_site:
        return False
    return True


@app.middleware("http")
async def sql_logging_and_security_middleware(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        cl_raw = request.headers.get("content-length")
        if cl_raw:
            try:
                if int(cl_raw) > _MAX_REQUEST_BODY_BYTES:
                    return HTMLResponse("Payload too large.", status_code=413)
            except ValueError:
                return HTMLResponse("Invalid Content-Length header.", status_code=400)
        if not _is_same_origin_post(request):
            return HTMLResponse("Cross-site request blocked.", status_code=403)

    suppress_sql = request.url.path in _SENSITIVE_SQL_PATHS
    queries = [] if suppress_sql else start_sql_log()
    try:
        response = await call_next(request)
        if not suppress_sql and request.method == "POST" and response.status_code in (301, 302, 303, 307) and queries:
            token = secrets.token_urlsafe(12)
            owner_id = request.session.get("member_id")
            with _sql_cache_lock:
                _prune_sql_cache_locked()
                _redirect_sql_cache[token] = (time.time(), owner_id, request.method, request.url.path, list(queries))
            request.session["_last_sql_token"] = token
    finally:
        clear_sql_log()

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(self), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = _CSP_HEADER
    if COOKIE_SECURE:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# Registered AFTER @app.middleware("http") so SessionMiddleware runs outermost and request.session is active inside it.
app.add_middleware(
    SessionMiddleware,
    secret_key=_SECRET_KEY,
    same_site="lax",
    https_only=COOKIE_SECURE,
    max_age=60 * 60 * 12,
)


# Thread-safe, bounded in-memory rate limiter (brute-force protection)
LOGIN_WINDOW_SECONDS = 300
AUTH_WINDOW_SECONDS = 600
MAX_LOGIN_ATTEMPTS = 10
MAX_RATE_KEYS = 5000
_rate_buckets: dict[str, list[float]] = defaultdict(list)
_rate_lock = threading.Lock()
_DUMMY_BCRYPT_HASH = hash_password("biteflow-timing-equalizer-2026")


def _client_ip(request: Request) -> str:
    client_host = request.client.host if request.client else "unknown"
    try:
        ip_obj = ipaddress.ip_address(client_host)
        is_trusted_proxy = ip_obj.is_private or ip_obj.is_loopback
    except ValueError:
        is_trusted_proxy = False

    if is_trusted_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            parts = [p.strip() for p in forwarded.split(",") if p.strip()]
            if parts:
                return parts[-1]
    return client_host


def _prune_rate_locked(now: float, window_seconds: int):
    for key in list(_rate_buckets.keys()):
        recent = [ts for ts in _rate_buckets[key] if now - ts < window_seconds]
        if recent:
            _rate_buckets[key] = recent
        else:
            _rate_buckets.pop(key, None)
    while len(_rate_buckets) > MAX_RATE_KEYS:
        oldest = next(iter(_rate_buckets))
        _rate_buckets.pop(oldest, None)


def _is_rate_limited(bucket_key: str, window_seconds: int = LOGIN_WINDOW_SECONDS, limit: int = MAX_LOGIN_ATTEMPTS) -> bool:
    now = time.time()
    with _rate_lock:
        recent = [ts for ts in _rate_buckets.get(bucket_key, []) if now - ts < window_seconds]
        if recent:
            _rate_buckets[bucket_key] = recent
        else:
            _rate_buckets.pop(bucket_key, None)
        return len(recent) >= limit


def _record_rate_hit(bucket_key: str, window_seconds: int = LOGIN_WINDOW_SECONDS):
    now = time.time()
    with _rate_lock:
        if len(_rate_buckets) >= MAX_RATE_KEYS:
            _prune_rate_locked(now, window_seconds)
        recent = [ts for ts in _rate_buckets.get(bucket_key, []) if now - ts < window_seconds]
        recent.append(now)
        _rate_buckets[bucket_key] = recent


def _clear_rate_bucket(bucket_key: str):
    with _rate_lock:
        _rate_buckets.pop(bucket_key, None)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(Path(__file__).resolve().parent / "static" / "favicon.ico", media_type="image/x-icon")

UPLOAD_DIR = Path("static/uploads/restaurants")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
MAX_BANNER_BYTES = 5 * 1024 * 1024

DEFAULT_RESTAURANT_IMAGES = {
    "Anatolia Grill House": "/static/images/restaurants/anatolia-grill.jpg?v=2",
    "Napoli Woodfire Pizzeria": "/static/images/restaurants/napoli-woodfire.jpg?v=2",
    "Smash & Craft Burgers": "/static/images/restaurants/smash-craft.jpg?v=2",
    "Sakura Sushi Bar": "/static/images/restaurants/sakura-sushi.jpg?v=2",
    "Green Bowl Kitchen": "/static/images/restaurants/green-bowl.jpg?v=2",
    "Bosphorus Seafood & Meze": "/static/images/restaurants/bosphorus-seafood.jpg?v=2",
    "Spice Route Indian Kitchen": "/static/images/restaurants/spice-route-indian.jpg?v=2",
    "Artisan Pide & Lahmacun Firini": "/static/images/restaurants/artisan-pide.jpg?v=2",
}

DEFAULT_RESTAURANT_IMAGES_BY_ID = {
    1: "/static/images/restaurants/anatolia-grill.jpg?v=2",
    2: "/static/images/restaurants/napoli-woodfire.jpg?v=2",
    3: "/static/images/restaurants/smash-craft.jpg?v=2",
    4: "/static/images/restaurants/sakura-sushi.jpg?v=2",
    5: "/static/images/restaurants/green-bowl.jpg?v=2",
    6: "/static/images/restaurants/bosphorus-seafood.jpg?v=2",
    7: "/static/images/restaurants/spice-route-indian.jpg?v=2",
    8: "/static/images/restaurants/artisan-pide.jpg?v=2",
}


def _detect_image_ext(data: bytes) -> Optional[str]:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def get_restaurant_banner_url(restaurant_id: int, restaurant_name: str = "") -> Optional[str]:
    for ext in (".jpg", ".png", ".webp"):
        p = UPLOAD_DIR / f"restaurant_{restaurant_id}{ext}"
        if p.is_file():
            return f"/static/uploads/restaurants/{p.name}?v={int(p.stat().st_mtime)}"
    if (UPLOAD_DIR / f".no_photo_{restaurant_id}").exists():
        return None
    return DEFAULT_RESTAURANT_IMAGES.get(restaurant_name) or DEFAULT_RESTAURANT_IMAGES_BY_ID.get(restaurant_id)


def _clear_uploaded_banner_files(restaurant_id: int) -> None:
    for ext in (".jpg", ".png", ".webp"):
        p = UPLOAD_DIR / f"restaurant_{restaurant_id}{ext}"
        if p.exists():
            p.unlink()


Image.MAX_IMAGE_PIXELS = 25_000_000
_MAX_IMAGE_DIMENSION = 6000


async def save_restaurant_banner(restaurant_id: int, upload) -> Optional[str]:
    if not upload or not getattr(upload, "filename", None) or not hasattr(upload, "read"):
        return None
    chunks = []
    total = 0
    while True:
        chunk = await upload.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_BANNER_BYTES:
            return "Cover image must be 5 MB or smaller."
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        return None
    ext = _detect_image_ext(data)
    if not ext:
        return "Cover image must be a valid JPG, PNG, or WEBP file."

    try:
        with Image.open(io.BytesIO(data)) as img:
            w, h = img.size
            if w <= 0 or h <= 0 or w > _MAX_IMAGE_DIMENSION or h > _MAX_IMAGE_DIMENSION:
                return "Cover image dimensions exceed allowed limits (max 6000x6000)."
            img = ImageOps.exif_transpose(img)
            out_buf = io.BytesIO()
            if ext == ".jpg":
                img.convert("RGB").save(out_buf, format="JPEG", quality=86, optimize=True, progressive=True)
            elif ext == ".png":
                mode = "RGBA" if "A" in img.getbands() else "RGB"
                img.convert(mode).save(out_buf, format="PNG", optimize=True)
            else:
                mode = "RGBA" if "A" in img.getbands() else "RGB"
                img.convert(mode).save(out_buf, format="WEBP", quality=86)
            clean_bytes = out_buf.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        return "Cover image could not be decoded as a valid JPG, PNG, or WEBP image."

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    _clear_uploaded_banner_files(restaurant_id)
    tombstone = UPLOAD_DIR / f".no_photo_{restaurant_id}"
    if tombstone.exists():
        tombstone.unlink()
    target = UPLOAD_DIR / f"restaurant_{restaurant_id}{ext}"
    target.write_bytes(clean_bytes)
    return None


def remove_restaurant_banner(restaurant_id: int) -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    _clear_uploaded_banner_files(restaurant_id)
    (UPLOAD_DIR / f".no_photo_{restaurant_id}").write_text("removed", encoding="utf-8")


def cleanup_restaurant_banner(restaurant_id: int) -> None:
    _clear_uploaded_banner_files(restaurant_id)
    tombstone = UPLOAD_DIR / f".no_photo_{restaurant_id}"
    if tombstone.exists():
        tombstone.unlink()

DELIVERY_TYPES = ["Platform_carrier", "Restaurant_carrier", "Pick_up"]
PAYMENT_METHODS = ["Online", "Card at the door", "Cash at the door"]
CANCELLED_STATUSES = (
    "Cancelled by customer",
    "Cancelled by restaurant",
    "Cancelled because of carrier problems",
)
ORDER_STATUSES = [
    "Order Confirmed",
    "Preparing",
    "On the way",
    "Delivered",
    *CANCELLED_STATUSES,
]
MANAGER_ORDER_STATUSES = [
    "Order Confirmed",
    "Preparing",
    "On the way",
    "Delivered",
    "Cancelled by restaurant",
    "Cancelled because of carrier problems",
]
PRODUCT_CATEGORIES = ["Main Course", "Drinks", "Sweets", "Other"]
DAYS_OF_WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
GENDERS = ["Male", "Female", "Other", "Prefer not to say"]

ANKARA_TZ = timezone(timedelta(hours=3))
SORT_OPTIONS = {
    "rating": ("Highest Rated", "avg_rating DESC, r.name ASC"),
    "min_order": ("Lowest Min. Order", "r.min_order_amount ASC, avg_rating DESC, r.name ASC"),
    "dishes": ("Most Dishes", "product_count DESC, avg_rating DESC, r.name ASC"),
    "name": ("Name (A–Z)", "r.name ASC"),
}


def _compute_open_status_with_overnight(today_open, today_close, prev_open, prev_close, now_t):
    # Overnight carry-over from yesterday (e.g., Monday 18:00-02:00 checked Tuesday at 01:00)
    if prev_open is not None and prev_close is not None and prev_open > prev_close and now_t < prev_close:
        return True, f"Open · Until {prev_close.strftime('%H:%M')}"

    if today_open is None or today_close is None:
        return False, "Closed Today"
    if today_open == today_close:
        return True, "Open · 24 Hours"
    if today_open < today_close:
        is_open = today_open <= now_t < today_close
    else:
        is_open = now_t >= today_open

    if is_open:
        return True, f"Open · Until {today_close.strftime('%H:%M')}"
    return False, f"Closed · Opens {today_open.strftime('%H:%M')}"


def _get_restaurant_open_status(restaurant_id: int):
    now_tr = datetime.now(ANKARA_TZ)
    today_day = now_tr.strftime("%A")
    prev_day = (now_tr - timedelta(days=1)).strftime("%A")
    rows = fetch_all(
        "SELECT day, opening_time, closing_time FROM restaurant_working_hours WHERE restaurant_id = %s AND day IN (%s, %s) AND is_active = TRUE",
        (restaurant_id, today_day, prev_day),
    )
    by_day = {r["day"]: r for r in rows}
    today_wh = by_day.get(today_day)
    prev_wh = by_day.get(prev_day)
    return _compute_open_status_with_overnight(
        today_wh["opening_time"] if today_wh else None,
        today_wh["closing_time"] if today_wh else None,
        prev_wh["opening_time"] if prev_wh else None,
        prev_wh["closing_time"] if prev_wh else None,
        now_tr.time(),
    )

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^[0-9]{10,15}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def is_valid_email(value: str) -> bool:
    return bool(EMAIL_RE.fullmatch(value.strip()))


def is_valid_phone(value: str) -> bool:
    return bool(PHONE_RE.fullmatch(value.strip()))


def is_valid_time(value: str) -> bool:
    return bool(TIME_RE.fullmatch(value.strip()))


MAX_MONEY_AMOUNT = Decimal("9999999.99")


def safe_decimal(value, default=None):
    try:
        d = Decimal(str(value).strip())
        if not d.is_finite():
            return default
        return d
    except (InvalidOperation, ValueError, TypeError):
        return default


def parse_discount_fields(discount_available, discount_percentage: str, price: Decimal, auto_enable_on_value: bool = False):
    pct_raw = (discount_percentage or "").strip()
    disc_flag = bool(discount_available)
    if not disc_flag and auto_enable_on_value and pct_raw:
        disc_flag = True
    if not disc_flag:
        return False, None, None
    if not pct_raw:
        return False, None, "Please enter a discount percentage (1 to 90), or uncheck Enable Discount."
    disc_pct = safe_decimal(pct_raw)
    if disc_pct is None or disc_pct <= 0 or disc_pct > 90:
        return False, None, "Discount percentage must be greater than 0 and at most 90."
    if effective_price(price, True, disc_pct) <= Decimal("0.00"):
        return False, None, "Final discounted price must be at least 0.01 TL."
    return True, disc_pct, None


def render(request: Request, template_name: str, context: dict = None, status_code: int = 200):
    user = get_current_user(request)
    flashes = pop_flashes(request)

    last_action_sql = None
    token = request.session.pop("_last_sql_token", None)
    if token:
        with _sql_cache_lock:
            cached = _redirect_sql_cache.pop(token, None)
        if cached:
            _, owner_id, method, path, post_queries = cached
            if owner_id == request.session.get("member_id"):
                last_action_sql = {
                    "method": method,
                    "path": path,
                    "queries": post_queries,
                    "total_ms": round(sum(q["duration_ms"] for q in post_queries), 2),
                }

    page_sql_queries = list(get_sql_log())
    sql_total_ms = round(sum(q["duration_ms"] for q in page_sql_queries), 2)

    ctx = {
        "request": request,
        "user": user,
        "flashes": flashes,
        "page_sql_queries": page_sql_queries,
        "last_action_sql": last_action_sql,
        "sql_total_ms": sql_total_ms,
    }
    if context:
        ctx.update(context)
    return templates.TemplateResponse(request, template_name, ctx, status_code=status_code)


def require_login(request: Request):
    user = get_current_user(request)
    if not user:
        flash(request, "Please sign in to continue.", "warning")
        return None, RedirectResponse("/login", status_code=303)
    return user, None


def require_customer(request: Request):
    user, redirect = require_login(request)
    if redirect:
        return None, redirect
    if user["role"] != "customer":
        return None, render(
            request,
            "forbidden.html",
            {"required_role": "Customer"},
            status_code=403,
        )
    return user, None


def require_manager(request: Request):
    user, redirect = require_login(request)
    if redirect:
        return None, redirect
    if user["role"] != "manager":
        return None, render(
            request,
            "forbidden.html",
            {"required_role": "Restaurant Manager"},
            status_code=403,
        )
    return user, None


def require_admin(request: Request):
    user, redirect = require_login(request)
    if redirect:
        return None, redirect
    if user["role"] != "admin":
        return None, render(
            request,
            "forbidden.html",
            {"required_role": "Administrator"},
            status_code=403,
        )
    return user, None


def effective_price(price: Decimal, discount_available: bool, discount_percentage: Optional[Decimal]) -> Decimal:
    if discount_available and discount_percentage:
        discounted = price * (Decimal("100") - discount_percentage) / Decimal("100")
        return discounted.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def estimate_delivery_minutes(lat1, lon1, lat2, lon2, delivery_type: str) -> int:
    if delivery_type == "Pick_up" or lat2 is None or lon2 is None:
        return 15
    r_km = 6371.0
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp = math.radians(float(lat2) - float(lat1))
    dl = math.radians(float(lon2) - float(lon1))
    a = min(1.0, max(0.0, math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2))
    dist_km = 2 * r_km * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    # 15 min prep + ~3 min per km
    return max(15, min(75, int(round(15 + dist_km * 3))))


# ---------------------------------------------------------------------------
# Health Check & Geocoding Proxy (Nominatim OSM, Cached & Rate-Limited)
# ---------------------------------------------------------------------------
_geo_cache: dict[str, tuple[float, object]] = {}
_geo_cache_lock = threading.Lock()
_GEO_CACHE_TTL_SECONDS = 3600
_GEO_CACHE_MAX_ENTRIES = 500
_GEO_RATE_WINDOW = 60
_GEO_RATE_LIMIT = 30
_NOMINATIM_HEADERS = {
    "User-Agent": "BiteFlow-CMPE341/1.0 (+https://biteflow.online)",
    "Accept-Language": "tr,en",
}


_TR_SORT_MAP = str.maketrans("ÇĞIİÖŞÜçğıöşü", "cgiiosucgiosu")


def _geo_cache_get(key: str, ttl: int = _GEO_CACHE_TTL_SECONDS):
    now = time.time()
    with _geo_cache_lock:
        entry = _geo_cache.get(key)
        if not entry:
            return None
        ts, payload = entry
        if now - ts > ttl:
            _geo_cache.pop(key, None)
            return None
        return payload


def _geo_cache_set(key: str, payload, ttl: int = _GEO_CACHE_TTL_SECONDS) -> None:
    now = time.time()
    with _geo_cache_lock:
        expired = [k for k, (ts, _) in list(_geo_cache.items()) if now - ts > ttl]
        for k in expired:
            _geo_cache.pop(k, None)
        while len(_geo_cache) >= _GEO_CACHE_MAX_ENTRIES:
            oldest = next(iter(_geo_cache))
            _geo_cache.pop(oldest, None)
        _geo_cache[key] = (now, payload)


def _strip_tr_province_suffix(value: str) -> str:
    text = (value or "").strip()
    for suffix in (" Province", " İli", " Ili"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text


def _normalize_nominatim_address(item: dict) -> dict:
    addr = item.get("address") or {}
    province = _strip_tr_province_suffix(
        addr.get("province") or addr.get("state") or addr.get("city") or ""
    )
    district = (
        addr.get("town")
        or addr.get("county")
        or addr.get("city_district")
        or addr.get("district")
        or ""
    ).strip()
    subdistrict = (
        addr.get("suburb")
        or addr.get("borough")
        or addr.get("quarter")
        or addr.get("district")
        or ""
    ).strip()
    neighborhood = (
        addr.get("neighbourhood")
        or addr.get("quarter")
        or addr.get("village")
        or addr.get("suburb")
        or ""
    ).strip()
    street = (
        addr.get("road")
        or addr.get("pedestrian")
        or addr.get("residential")
        or addr.get("footway")
        or ""
    ).strip()
    house_no = (addr.get("house_number") or "").strip()
    if street and house_no:
        street = f"{street} No:{house_no}"
    return {
        "display_name": (item.get("display_name") or "").strip(),
        "province": province,
        "district": district,
        "subdistrict": subdistrict,
        "neighborhood": neighborhood,
        "street": street,
        "lat": str(item.get("lat") or ""),
        "lon": str(item.get("lon") or ""),
    }


def _fetch_nominatim_json(url: str):
    req = urllib.request.Request(url, headers=_NOMINATIM_HEADERS)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


@app.get("/api/geo/search")
def geo_search(request: Request, q: str = "", province: str = "", district: str = ""):
    q_clean = q.strip()
    if len(q_clean) < 2:
        return JSONResponse([])
    ip = _client_ip(request)
    bucket = f"geo:{ip}"
    if _is_rate_limited(bucket, _GEO_RATE_WINDOW, _GEO_RATE_LIMIT):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    _record_rate_hit(bucket, _GEO_RATE_WINDOW)

    parts = [q_clean]
    if district.strip():
        parts.append(district.strip())
    if province.strip():
        parts.append(province.strip())
    full_q = ", ".join(parts)
    cache_key = f"search:{full_q.lower()}"
    cached = _geo_cache_get(cache_key)
    if cached is not None:
        return JSONResponse(cached)

    qs = urlencode(
        {
            "q": full_q,
            "countrycodes": "tr",
            "addressdetails": 1,
            "limit": 6,
            "format": "jsonv2",
        }
    )
    url = f"https://nominatim.openstreetmap.org/search?{qs}"
    try:
        raw_items = _fetch_nominatim_json(url)
        results = [_normalize_nominatim_address(item) for item in (raw_items if isinstance(raw_items, list) else [])]
        _geo_cache_set(cache_key, results)
        return JSONResponse(results)
    except Exception as exc:
        logger.warning("Nominatim search failed: %s", exc)
        return JSONResponse([])


@app.get("/api/geo/reverse")
def geo_reverse(request: Request, lat: str = "", lon: str = ""):
    lat_val = safe_decimal(lat)
    lon_val = safe_decimal(lon)
    if (
        lat_val is None
        or lon_val is None
        or lat_val < Decimal("-90")
        or lat_val > Decimal("90")
        or lon_val < Decimal("-180")
        or lon_val > Decimal("180")
    ):
        return JSONResponse({"error": "invalid_coordinates"}, status_code=400)

    ip = _client_ip(request)
    bucket = f"geo:{ip}"
    if _is_rate_limited(bucket, _GEO_RATE_WINDOW, _GEO_RATE_LIMIT):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    _record_rate_hit(bucket, _GEO_RATE_WINDOW)

    lat_str = f"{lat_val:.6f}"
    lon_str = f"{lon_val:.6f}"
    cache_key = f"rev:{lat_val:.5f},{lon_val:.5f}"
    cached = _geo_cache_get(cache_key)
    if cached is not None:
        return JSONResponse(cached)

    qs = urlencode(
        {
            "format": "jsonv2",
            "lat": lat_str,
            "lon": lon_str,
            "addressdetails": 1,
            "zoom": 18,
        }
    )
    url = f"https://nominatim.openstreetmap.org/reverse?{qs}"
    try:
        item = _fetch_nominatim_json(url)
        if not isinstance(item, dict) or item.get("error"):
            return JSONResponse({"lat": lat_str, "lon": lon_str, "error": "lookup_unavailable"})
        norm = _normalize_nominatim_address(item)
        norm["lat"] = lat_str
        norm["lon"] = lon_str
        _geo_cache_set(cache_key, norm)
        return JSONResponse(norm)
    except Exception as exc:
        logger.warning("Nominatim reverse failed: %s", exc)
        return JSONResponse({"lat": lat_str, "lon": lon_str, "error": "lookup_unavailable"})


@app.get("/api/geo/neighborhoods")
def geo_neighborhoods(request: Request, district_id: int = 0):
    if district_id < 1 or district_id > 99999:
        return JSONResponse({"error": "invalid_district_id"}, status_code=400)

    ip = _client_ip(request)
    bucket = f"geo:{ip}"
    if _is_rate_limited(bucket, _GEO_RATE_WINDOW, _GEO_RATE_LIMIT):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    _record_rate_hit(bucket, _GEO_RATE_WINDOW)

    cache_key = f"nb:{district_id}"
    cached = _geo_cache_get(cache_key, ttl=86400)
    if cached is not None:
        return JSONResponse(cached)

    url = f"https://turkiyeapi.dev/api/v1/districts/{district_id}"
    try:
        req = urllib.request.Request(url, headers=_NOMINATIM_HEADERS)
        with urllib.request.urlopen(req, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        ddata = payload.get("data") or {}
        raw_items = (ddata.get("neighborhoods") or []) + (ddata.get("villages") or [])
        names_set = {
            str(item.get("name") or "").strip()
            for item in raw_items
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        }
        sorted_names = sorted(names_set, key=lambda s: s.translate(_TR_SORT_MAP).lower())
        _geo_cache_set(cache_key, sorted_names, ttl=86400)
        return JSONResponse(sorted_names)
    except Exception as exc:
        logger.warning("Neighborhoods lookup failed for district_id=%s: %s", district_id, exc)
        return JSONResponse([])


@app.get("/health")
def health():
    row = fetch_one("SELECT 1 AS ok")
    return JSONResponse({"status": "ok", "db": bool(row)})


# ---------------------------------------------------------------------------
# Authentication (Login, Register, Logout)
# ---------------------------------------------------------------------------
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if get_current_user(request):
        return RedirectResponse("/", status_code=303)
    return render(
        request,
        "login.html",
        {
            "reference_sql": [
                {
                    "op": "SELECT",
                    "sql": (
                        "SELECT m.member_id, m.email, m.first_name, m.last_name, m.password_hash, m.is_banned, m.is_active,\n"
                        "       CASE\n"
                        "           WHEN a.admin_id IS NOT NULL THEN 'admin'\n"
                        "           WHEN rm.manager_id IS NOT NULL THEN 'manager'\n"
                        "           WHEN c.customer_id IS NOT NULL THEN 'customer'\n"
                        "           ELSE 'member'\n"
                        "       END AS role\n"
                        "FROM member m\n"
                        "LEFT JOIN admin a               ON m.member_id = a.member_id\n"
                        "LEFT JOIN restaurant_manager rm ON m.member_id = rm.member_id\n"
                        "LEFT JOIN customer c            ON m.member_id = c.member_id\n"
                        "WHERE LOWER(m.email) = $1; -- Executed on POST /login"
                    ),
                    "params": "",
                    "duration_ms": 0.0,
                    "rowcount": 0,
                }
            ]
        },
    )


@app.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
):
    ip = _client_ip(request)
    norm_email = email.strip().lower()
    ip_bucket = f"login:ip:{ip}"
    email_bucket = f"login:email:{norm_email}"
    if _is_rate_limited(ip_bucket, LOGIN_WINDOW_SECONDS) or (
        norm_email and _is_rate_limited(email_bucket, LOGIN_WINDOW_SECONDS)
    ):
        flash(request, "Too many failed login attempts. Please wait 5 minutes and try again.", "error")
        return RedirectResponse("/login", status_code=303)

    member = fetch_one(
        """
        SELECT m.member_id, m.email, m.first_name, m.last_name, m.password_hash, m.is_banned, m.is_active,
               CASE
                   WHEN a.admin_id IS NOT NULL THEN 'admin'
                   WHEN rm.manager_id IS NOT NULL THEN 'manager'
                   WHEN c.customer_id IS NOT NULL THEN 'customer'
                   ELSE 'member'
               END AS role
        FROM member m
        LEFT JOIN admin a               ON m.member_id = a.member_id
        LEFT JOIN restaurant_manager rm ON m.member_id = rm.member_id
        LEFT JOIN customer c            ON m.member_id = c.member_id
        WHERE LOWER(m.email) = %s
        """,
        (norm_email,),
    )
    if not member:
        verify_password(password, _DUMMY_BCRYPT_HASH)
        _record_rate_hit(ip_bucket, LOGIN_WINDOW_SECONDS)
        if norm_email:
            _record_rate_hit(email_bucket, LOGIN_WINDOW_SECONDS)
        flash(request, "Invalid email or password.", "error")
        return RedirectResponse("/login", status_code=303)

    if not verify_password(password, member["password_hash"]):
        _record_rate_hit(ip_bucket, LOGIN_WINDOW_SECONDS)
        if norm_email:
            _record_rate_hit(email_bucket, LOGIN_WINDOW_SECONDS)
        flash(request, "Invalid email or password.", "error")
        return RedirectResponse("/login", status_code=303)

    if member["is_banned"]:
        flash(request, "This account has been banned by an administrator.", "error")
        return RedirectResponse("/login", status_code=303)

    if not member["is_active"]:
        flash(request, "This account has been deactivated by an administrator.", "error")
        return RedirectResponse("/login", status_code=303)

    _clear_rate_bucket(ip_bucket)
    if norm_email:
        _clear_rate_bucket(email_bucket)
    request.session.clear()
    request.session["member_id"] = member["member_id"]
    request.session["pwd_sig"] = password_signature(member["password_hash"])
    invalidate_current_user(request)
    flash(request, f"Welcome back, {member['first_name']} {member['last_name']}!", "success")
    if member["role"] == "admin":
        return RedirectResponse("/admin", status_code=303)
    if member["role"] == "manager":
        return RedirectResponse("/manager", status_code=303)
    return RedirectResponse("/", status_code=303)


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    if get_current_user(request):
        return RedirectResponse("/", status_code=303)
    return render(
        request,
        "register.html",
        {
            "reference_sql": [
                {
                    "op": "INSERT",
                    "sql": (
                        "INSERT INTO member (email, first_name, middle_name, last_name, password_hash, phone_number)\n"
                        "VALUES ($1, $2, $3, $4, $5, $6) RETURNING member_id;\n"
                        "INSERT INTO customer (member_id, gender) VALUES ($1, $2) RETURNING customer_id;\n"
                        "INSERT INTO address (address_title, province, district, subdistrict, neighborhood, street, latitude, longitude)\n"
                        "VALUES ('Home', $1, $2, $3, $4, $5, $6, $7) RETURNING address_id;\n"
                        "INSERT INTO customer_address (customer_id, address_id) VALUES ($1, $2); -- Executed on POST /register"
                    ),
                    "params": "",
                    "duration_ms": 0.0,
                    "rowcount": 0,
                }
            ]
        },
    )


@app.post("/register")
def register_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    first_name: str = Form(...),
    middle_name: str = Form(""),
    last_name: str = Form(...),
    phone_number: str = Form(...),
    gender: str = Form(...),
    province: str = Form("Ankara"),
    district: str = Form(...),
    subdistrict: str = Form(...),
    neighborhood: str = Form(...),
    street: str = Form(...),
    latitude: str = Form("39.900000"),
    longitude: str = Form("32.850000"),
):
    ip = _client_ip(request)
    reg_bucket = f"register:ip:{ip}"
    if _is_rate_limited(reg_bucket, AUTH_WINDOW_SECONDS):
        flash(request, "Too many registration attempts. Please wait 10 minutes and try again.", "error")
        return RedirectResponse("/register", status_code=303)
    _record_rate_hit(reg_bucket, AUTH_WINDOW_SECONDS)

    email_clean = email.strip().lower()
    phone_clean = phone_number.strip()
    fname = first_name.strip()
    lname = last_name.strip()
    prov, dist, sub, neigh, st = province.strip(), district.strip(), subdistrict.strip(), neighborhood.strip(), street.strip()

    if not fname or not lname:
        flash(request, "First name and last name are required.", "error")
        return RedirectResponse("/register", status_code=303)
    if not is_valid_email(email_clean):
        flash(request, "Please enter a valid email address (e.g. name@example.com).", "error")
        return RedirectResponse("/register", status_code=303)
    if not is_valid_phone(phone_clean):
        flash(request, "Phone number must contain digits only (10 to 15 digits, e.g. 05321234567).", "error")
        return RedirectResponse("/register", status_code=303)
    if gender not in GENDERS:
        flash(request, "Please select a valid gender option.", "error")
        return RedirectResponse("/register", status_code=303)
    if not all([prov, dist, sub, neigh, st]):
        flash(request, "All address fields are required.", "error")
        return RedirectResponse("/register", status_code=303)
    if len(password) < 6 or len(password.encode("utf-8")) > 72:
        flash(request, "Password must be between 6 and 72 bytes long.", "error")
        return RedirectResponse("/register", status_code=303)

    lat_val = safe_decimal(latitude)
    lon_val = safe_decimal(longitude)
    if (
        lat_val is None
        or lon_val is None
        or lat_val < Decimal("-90")
        or lat_val > Decimal("90")
        or lon_val < Decimal("-180")
        or lon_val > Decimal("180")
    ):
        flash(request, "Latitude must be between -90 and 90 and longitude between -180 and 180.", "error")
        return RedirectResponse("/register", status_code=303)

    pw_hash = hash_password(password)
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO member (email, first_name, middle_name, last_name, password_hash, phone_number)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING member_id
                    """,
                    (
                        email_clean,
                        fname,
                        middle_name.strip() or None,
                        lname,
                        pw_hash,
                        phone_clean,
                    ),
                )
                member_id = cur.fetchone()["member_id"]

                cur.execute(
                    "INSERT INTO customer (member_id, gender) VALUES (%s, %s) RETURNING customer_id",
                    (member_id, gender),
                )
                customer_id = cur.fetchone()["customer_id"]

                cur.execute(
                    """
                    INSERT INTO address (address_title, province, district, subdistrict, neighborhood, street, latitude, longitude)
                    VALUES ('Home', %s, %s, %s, %s, %s, %s, %s)
                    RETURNING address_id
                    """,
                    (prov, dist, sub, neigh, st, lat_val, lon_val),
                )
                address_id = cur.fetchone()["address_id"]

                cur.execute(
                    "INSERT INTO customer_address (customer_id, address_id) VALUES (%s, %s)",
                    (customer_id, address_id),
                )
    except pg_errors.UniqueViolation:
        flash(request, "An account with this email already exists.", "error")
        return RedirectResponse("/register", status_code=303)
    except (pg_errors.CheckViolation, pg_errors.StringDataRightTruncation):
        flash(request, "Please check input lengths and formatting and try again.", "error")
        return RedirectResponse("/register", status_code=303)

    request.session.clear()
    request.session["member_id"] = member_id
    request.session["pwd_sig"] = password_signature(pw_hash)
    invalidate_current_user(request)
    flash(request, "Customer account created! Welcome to BiteFlow.", "success")
    return RedirectResponse("/", status_code=303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    invalidate_current_user(request)
    flash(request, "You have been signed out.", "info")
    return RedirectResponse("/login", status_code=303)


# ---------------------------------------------------------------------------
# Public Storefront & Restaurant Details
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    q: Optional[str] = None,
    cuisine: Optional[str] = None,
    delivery_type: Optional[str] = None,
    sort: Optional[str] = None,
    open_now: Optional[str] = None,
    min_rating: Optional[str] = None,
    max_min_order: Optional[str] = None,
):
    delivery_type = delivery_type if delivery_type in DELIVERY_TYPES else None
    selected_sort = sort if sort in SORT_OPTIONS else "rating"
    open_now_only = (open_now == "1")
    rating_options = [("4.5", "4.5+ ★"), ("4.0", "4.0+ ★"), ("3.5", "3.5+ ★"), ("3.0", "3.0+ ★")]
    min_order_options = [("100", "≤ 100 TL"), ("150", "≤ 150 TL"), ("200", "≤ 200 TL"), ("250", "≤ 250 TL")]

    min_rating_val = safe_decimal(min_rating) if min_rating else None
    if min_rating_val is None or min_rating_val <= Decimal("0") or min_rating_val > Decimal("5"):
        min_rating_val = None
        selected_min_rating = ""
    elif (min_rating_val * 10) == int(min_rating_val * 10):
        selected_min_rating = f"{min_rating_val:.1f}"
    else:
        selected_min_rating = str(min_rating_val)

    max_min_order_val = safe_decimal(max_min_order) if max_min_order else None
    if max_min_order_val is None or max_min_order_val <= Decimal("0") or max_min_order_val > MAX_MONEY_AMOUNT:
        max_min_order_val = None
        selected_max_min_order = ""
    elif max_min_order_val == max_min_order_val.to_integral_value():
        selected_max_min_order = str(int(max_min_order_val))
    else:
        selected_max_min_order = str(max_min_order_val)

    now_tr = datetime.now(ANKARA_TZ)
    today_day = now_tr.strftime("%A")
    prev_day = (now_tr - timedelta(days=1)).strftime("%A")
    now_t = now_tr.time()

    cuisines = fetch_all(
        """
        SELECT DISTINCT rc.cuisine_type
        FROM restaurant_cuisine rc
        INNER JOIN restaurant r ON rc.restaurant_id = r.restaurant_id
        WHERE rc.is_active = TRUE AND r.is_active = TRUE
        ORDER BY rc.cuisine_type
        """
    )
    query = """
        SELECT
            r.restaurant_id,
            r.name,
            r.phone_number,
            r.email,
            r.min_order_amount,
            a.province,
            a.district,
            a.neighborhood,
            COALESCE(rev_stats.avg_rating, 0.0)   AS avg_rating,
            COALESCE(rev_stats.review_count, 0)   AS review_count,
            COALESCE(prod_stats.product_count, 0) AS product_count,
            COALESCE(cuis.cuisine_list, '')       AS cuisine_list,
            COALESCE(deliv.delivery_list, '')     AS delivery_list,
            wh_today.opening_time                 AS today_open,
            wh_today.closing_time                 AS today_close,
            wh_prev.opening_time                  AS prev_open,
            wh_prev.closing_time                  AS prev_close
        FROM restaurant r
        INNER JOIN address a ON r.address_id = a.address_id
        LEFT JOIN restaurant_working_hours wh_today
               ON r.restaurant_id = wh_today.restaurant_id AND wh_today.day = %s AND wh_today.is_active = TRUE
        LEFT JOIN restaurant_working_hours wh_prev
               ON r.restaurant_id = wh_prev.restaurant_id AND wh_prev.day = %s AND wh_prev.is_active = TRUE
        LEFT JOIN (
            SELECT restaurant_id, ROUND(AVG(rating), 1) AS avg_rating, COUNT(*) AS review_count
            FROM restaurant_review
            WHERE is_active = TRUE
            GROUP BY restaurant_id
        ) rev_stats ON r.restaurant_id = rev_stats.restaurant_id
        LEFT JOIN (
            SELECT restaurant_id, COUNT(*) AS product_count
            FROM product
            WHERE is_available = TRUE AND is_active = TRUE
            GROUP BY restaurant_id
        ) prod_stats ON r.restaurant_id = prod_stats.restaurant_id
        LEFT JOIN (
            SELECT restaurant_id, STRING_AGG(cuisine_type, ', ' ORDER BY cuisine_type) AS cuisine_list
            FROM restaurant_cuisine
            WHERE is_active = TRUE
            GROUP BY restaurant_id
        ) cuis ON r.restaurant_id = cuis.restaurant_id
        LEFT JOIN (
            SELECT restaurant_id, STRING_AGG(delivery_type, ', ' ORDER BY delivery_type) AS delivery_list
            FROM restaurant_delivery_type
            WHERE is_active = TRUE
            GROUP BY restaurant_id
        ) deliv ON r.restaurant_id = deliv.restaurant_id
        WHERE r.is_active = TRUE
    """
    params = [today_day, prev_day]
    if cuisine:
        query += """
            AND EXISTS (
                SELECT 1 FROM restaurant_cuisine rc
                WHERE rc.restaurant_id = r.restaurant_id AND rc.cuisine_type = %s AND rc.is_active = TRUE
            )
        """
        params.append(cuisine)
    if delivery_type:
        query += """
            AND EXISTS (
                SELECT 1 FROM restaurant_delivery_type rd
                WHERE rd.restaurant_id = r.restaurant_id AND rd.delivery_type = %s AND rd.is_active = TRUE
            )
        """
        params.append(delivery_type)
    if min_rating_val is not None:
        query += " AND COALESCE(rev_stats.avg_rating, 0.0) >= %s "
        params.append(min_rating_val)
    if max_min_order_val is not None:
        query += " AND r.min_order_amount <= %s "
        params.append(max_min_order_val)
    q_clean = (q or "").strip()
    if q_clean:
        like = f"%{q_clean.lower()}%"
        query += """
            AND (
                LOWER(r.name) LIKE %s
                OR LOWER(a.province) LIKE %s
                OR LOWER(a.district) LIKE %s
                OR LOWER(a.subdistrict) LIKE %s
                OR LOWER(a.neighborhood) LIKE %s
                OR LOWER(COALESCE(cuis.cuisine_list, '')) LIKE %s
                OR EXISTS (
                    SELECT 1 FROM product p
                    WHERE p.restaurant_id = r.restaurant_id
                      AND p.is_available = TRUE
                      AND p.is_active = TRUE
                      AND LOWER(p.product_name) LIKE %s
                )
            )
        """
        params.extend([like] * 7)

    query += f" ORDER BY {SORT_OPTIONS[selected_sort][1]}"
    restaurants = fetch_all(query, params)
    for r in restaurants:
        r["banner_url"] = get_restaurant_banner_url(r["restaurant_id"], r["name"])
        is_open, hours_label = _compute_open_status_with_overnight(
            r.get("today_open"),
            r.get("today_close"),
            r.get("prev_open"),
            r.get("prev_close"),
            now_t,
        )
        r["is_open"] = is_open
        r["hours_label"] = hours_label
    if open_now_only:
        restaurants = [r for r in restaurants if r["is_open"]]

    stats = fetch_one(
        """
        SELECT
            (SELECT COUNT(*) FROM restaurant WHERE is_active = TRUE) AS restaurant_count,
            (SELECT COUNT(*) FROM product p INNER JOIN restaurant r ON p.restaurant_id = r.restaurant_id WHERE p.is_available = TRUE AND p.is_active = TRUE AND r.is_active = TRUE) AS product_count,
            (SELECT COUNT(*) FROM orders WHERE is_active = TRUE) AS order_count
        """
    )
    return render(
        request,
        "home.html",
        {
            "restaurants": restaurants,
            "cuisines": [c["cuisine_type"] for c in cuisines],
            "delivery_types": DELIVERY_TYPES,
            "selected_cuisine": cuisine or "",
            "selected_delivery_type": delivery_type or "",
            "search_query": q_clean,
            "selected_sort": selected_sort,
            "sort_options": [(k, label) for k, (label, _) in SORT_OPTIONS.items()],
            "open_now_only": open_now_only,
            "selected_min_rating": selected_min_rating,
            "selected_max_min_order": selected_max_min_order,
            "rating_options": rating_options,
            "min_order_options": min_order_options,
            "stats": stats,
        },
    )


@app.get("/restaurants/{restaurant_id}", response_class=HTMLResponse)
def restaurant_detail(
    request: Request,
    restaurant_id: int,
    category: Optional[str] = None,
    discount: Optional[str] = None,
):
    user = get_current_user(request)
    restaurant = fetch_one(
        """
        SELECT
            r.*,
            a.province, a.district, a.subdistrict, a.neighborhood, a.street,
            a.building_no, a.floor, a.latitude, a.longitude,
            COALESCE(ROUND(AVG(rev.rating), 1), 0.0) AS avg_rating,
            COUNT(rev.restaurant_review_id)          AS review_count
        FROM restaurant r
        INNER JOIN address a ON r.address_id = a.address_id
        LEFT JOIN restaurant_review rev ON r.restaurant_id = rev.restaurant_id AND rev.is_active = TRUE
        WHERE r.restaurant_id = %s AND r.is_active = TRUE
        GROUP BY r.restaurant_id, a.address_id
        """,
        (restaurant_id,),
    )
    if not restaurant:
        flash(request, "Restaurant not found.", "error")
        return RedirectResponse("/", status_code=303)
    restaurant["banner_url"] = get_restaurant_banner_url(restaurant["restaurant_id"], restaurant["name"])

    cuisines = fetch_all(
        "SELECT cuisine_type FROM restaurant_cuisine WHERE restaurant_id = %s AND is_active = TRUE ORDER BY cuisine_type",
        (restaurant_id,),
    )
    delivery_types = fetch_all(
        "SELECT delivery_type FROM restaurant_delivery_type WHERE restaurant_id = %s AND is_active = TRUE ORDER BY delivery_type",
        (restaurant_id,),
    )
    working_hours = fetch_all(
        """
        SELECT day, opening_time, closing_time
        FROM restaurant_working_hours
        WHERE restaurant_id = %s AND is_active = TRUE
        ORDER BY ARRAY_POSITION(ARRAY['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'], day)
        """,
        (restaurant_id,),
    )
    now_tr = datetime.now(ANKARA_TZ)
    today_day = now_tr.strftime("%A")
    prev_day = (now_tr - timedelta(days=1)).strftime("%A")
    hours_by_day = {wh["day"]: wh for wh in working_hours}
    today_wh = hours_by_day.get(today_day)
    prev_wh = hours_by_day.get(prev_day)
    is_open, hours_label = _compute_open_status_with_overnight(
        today_wh["opening_time"] if today_wh else None,
        today_wh["closing_time"] if today_wh else None,
        prev_wh["opening_time"] if prev_wh else None,
        prev_wh["closing_time"] if prev_wh else None,
        now_tr.time(),
    )
    restaurant["is_open"] = is_open
    restaurant["hours_label"] = hours_label

    prod_sql = "SELECT * FROM product WHERE restaurant_id = %s AND is_active = TRUE"
    prod_params = [restaurant_id]
    if category:
        prod_sql += " AND category = %s"
        prod_params.append(category)
    if discount == "1":
        prod_sql += " AND discount_available = TRUE"
    prod_sql += " ORDER BY category, product_name"
    products = fetch_all(prod_sql, prod_params)
    for p in products:
        p["final_price"] = effective_price(p["price"], p["discount_available"], p["discount_percentage"])

    reviews = fetch_all(
        """
        SELECT rev.*, m.first_name, m.last_name
        FROM restaurant_review rev
        INNER JOIN customer c ON rev.customer_id = c.customer_id
        INNER JOIN member m   ON c.member_id     = m.member_id
        WHERE rev.restaurant_id = %s AND rev.is_active = TRUE
        ORDER BY rev.date DESC
        """,
        (restaurant_id,),
    )

    saved_addresses = []
    if user and user["customer_id"]:
        saved_addresses = fetch_all(
            """
            SELECT a.*
            FROM address a
            INNER JOIN customer_address ca ON a.address_id = ca.address_id
            WHERE ca.customer_id = %s AND ca.is_active = TRUE
            ORDER BY a.address_id ASC
            """,
            (user["customer_id"],),
        )

    return render(
        request,
        "restaurant.html",
        {
            "restaurant": restaurant,
            "cuisines": [c["cuisine_type"] for c in cuisines],
            "delivery_types": [d["delivery_type"] for d in delivery_types],
            "working_hours": working_hours,
            "hours_by_day": hours_by_day,
            "days_of_week": DAYS_OF_WEEK,
            "products": products,
            "categories": PRODUCT_CATEGORIES,
            "selected_category": category or "",
            "discount_only": discount == "1",
            "reviews": reviews,
            "saved_addresses": saved_addresses,
            "payment_methods": PAYMENT_METHODS,
        },
    )


# ---------------------------------------------------------------------------
# Customer Ordering (INSERT) & Order Lifecycle (UPDATE / DELETE)
# ---------------------------------------------------------------------------
@app.post("/restaurants/{restaurant_id}/order")
async def place_order(request: Request, restaurant_id: int):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    form = await request.form()
    delivery_type = str(form.get("delivery_type", "Platform_carrier")).strip()
    payment_method = str(form.get("payment_method", "Online")).strip()
    raw_addr_id = str(form.get("delivery_address_id", "")).strip()

    if payment_method not in PAYMENT_METHODS:
        flash(request, "Please select a valid payment method.", "error")
        return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)

    valid_dt = fetch_one(
        "SELECT 1 FROM restaurant_delivery_type WHERE restaurant_id = %s AND delivery_type = %s AND is_active = TRUE",
        (restaurant_id, delivery_type),
    )
    if not valid_dt:
        flash(request, "Selected delivery type is not offered by this restaurant.", "error")
        return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)

    restaurant = fetch_one(
        """
        SELECT r.*, a.latitude, a.longitude
        FROM restaurant r
        INNER JOIN address a ON r.address_id = a.address_id
        WHERE r.restaurant_id = %s AND r.is_active = TRUE
        """,
        (restaurant_id,),
    )
    if not restaurant:
        flash(request, "Restaurant not found or currently inactive.", "error")
        return RedirectResponse("/", status_code=303)
    restaurant["banner_url"] = get_restaurant_banner_url(restaurant["restaurant_id"], restaurant["name"])

    is_open, hours_label = _get_restaurant_open_status(restaurant_id)
    if not is_open:
        flash(
            request,
            f"{restaurant['name']} is currently closed ({hours_label}). Orders can only be placed during working hours.",
            "error",
        )
        return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)

    delivery_address_id = None
    dest_lat, dest_lon = None, None
    if delivery_type != "Pick_up":
        if not raw_addr_id.isdigit():
            flash(request, "Please select a saved delivery address (or add one in Profile).", "warning")
            return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)
        addr = fetch_one(
            """
            SELECT a.address_id, a.latitude, a.longitude
            FROM address a
            INNER JOIN customer_address ca ON a.address_id = ca.address_id
            WHERE ca.customer_id = %s AND a.address_id = %s AND ca.is_active = TRUE
            """,
            (user["customer_id"], int(raw_addr_id)),
        )
        if not addr:
            flash(request, "Selected delivery address was not found in your saved addresses.", "error")
            return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)
        delivery_address_id = addr["address_id"]
        dest_lat, dest_lon = addr["latitude"], addr["longitude"]

    qty_by_pid: dict[int, int] = {}
    for key, val in form.items():
        if key.startswith("qty_"):
            try:
                pid = int(key.replace("qty_", ""))
                qty = int(val)
                if qty > 0:
                    qty_by_pid[pid] = min(20, qty_by_pid.get(pid, 0) + qty)
            except ValueError:
                continue

    if not qty_by_pid:
        flash(request, "Please select at least one product before placing an order.", "warning")
        return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)

    pids = list(qty_by_pid.keys())
    db_products = fetch_all(
        """
        SELECT product_id, product_name, price, discount_available, discount_percentage
        FROM product
        WHERE restaurant_id = %s AND is_available = TRUE AND is_active = TRUE AND product_id = ANY(%s)
        """,
        (restaurant_id, pids),
    )
    prod_map = {
        row["product_id"]: (
            row["product_name"],
            effective_price(row["price"], row["discount_available"], row["discount_percentage"]),
        )
        for row in db_products
    }

    missing_pids = [pid for pid in pids if pid not in prod_map]
    if missing_pids:
        flash(request, "One or more selected products are no longer available. Please refresh your order.", "error")
        return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)

    line_items = []
    total_price = Decimal("0.00")
    for pid, qty in qty_by_pid.items():
        _, uprice = prod_map[pid]
        if uprice <= Decimal("0.00"):
            flash(request, "Invalid product price detected. Please contact support.", "error")
            return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)
        total_price += uprice * qty
        line_items.append((pid, uprice, qty))

    if total_price < restaurant["min_order_amount"]:
        flash(
            request,
            f"Minimum order amount for {restaurant['name']} is {restaurant['min_order_amount']:.2f} TL.",
            "warning",
        )
        return RedirectResponse(f"/restaurants/{restaurant_id}", status_code=303)

    est_minutes = estimate_delivery_minutes(
        restaurant["latitude"], restaurant["longitude"], dest_lat, dest_lon, delivery_type
    )

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO orders (
                    restaurant_id, customer_id, delivery_address_id,
                    delivery_type, payment_method, order_status,
                    estimated_delivery_time, total_price
                )
                VALUES (%s, %s, %s, %s, %s, 'Order Confirmed', %s, %s)
                RETURNING order_id
                """,
                (
                    restaurant_id,
                    user["customer_id"],
                    delivery_address_id,
                    delivery_type,
                    payment_method,
                    est_minutes,
                    total_price,
                ),
            )
            order_id = cur.fetchone()["order_id"]

            for pid, uprice, qty in line_items:
                cur.execute(
                    """
                    INSERT INTO order_items (order_id, product_id, unit_price, quantity)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (order_id, pid, uprice, qty),
                )

    flash(
        request,
        f"Order #{order_id} placed ({total_price:.2f} TL, est. {est_minutes} min)!",
        "success",
    )
    return RedirectResponse("/my-orders", status_code=303)


@app.get("/my-orders", response_class=HTMLResponse)
def my_orders(request: Request):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    orders = fetch_all(
        """
        SELECT
            o.*,
            r.name AS restaurant_name,
            CASE
                WHEN o.delivery_type = 'Pick_up' THEN 'Self Pick-up at Restaurant'
                ELSE COALESCE(
                    a.address_title || ' — ' || a.district || ', ' || a.neighborhood || ', ' || a.street,
                    a.district || ', ' || a.neighborhood || ', ' || a.street,
                    'Address removed'
                )
            END AS delivery_location,
            STRING_AGG(p.product_name || ' × ' || oi.quantity, ', ' ORDER BY p.product_name) AS items_summary,
            rev.restaurant_review_id,
            rev.rating  AS review_rating,
            rev.comment AS review_comment,
            (
                o.order_status IN ('Preparing', 'On the way')
                AND EXTRACT(EPOCH FROM (NOW() - o.order_date)) >= 3600
            ) AS can_late_cancel
        FROM orders o
        INNER JOIN restaurant r      ON o.restaurant_id       = r.restaurant_id
        LEFT  JOIN address a         ON o.delivery_address_id = a.address_id
        LEFT  JOIN order_items oi    ON o.order_id            = oi.order_id
        LEFT  JOIN product p         ON oi.product_id         = p.product_id
        LEFT  JOIN restaurant_review rev ON o.order_id        = rev.order_id AND rev.is_active = TRUE
        WHERE o.customer_id = %s AND o.is_active = TRUE
        GROUP BY o.order_id, r.name, a.address_id, rev.restaurant_review_id
        ORDER BY o.order_date DESC
        """,
        (user["customer_id"],),
    )
    saved_addresses = fetch_all(
        """
        SELECT a.*
        FROM address a
        INNER JOIN customer_address ca ON a.address_id = ca.address_id
        WHERE ca.customer_id = %s AND ca.is_active = TRUE
        ORDER BY a.address_id ASC
        """,
        (user["customer_id"],),
    )
    return render(
        request,
        "my_orders.html",
        {
            "orders": orders,
            "saved_addresses": saved_addresses,
            "payment_methods": PAYMENT_METHODS,
        },
    )


@app.post("/my-orders/{order_id}/update")
def update_my_order(
    request: Request,
    order_id: int,
    payment_method: str = Form(...),
    delivery_address_id: str = Form(""),
):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    payment_clean = payment_method.strip()
    if payment_clean not in PAYMENT_METHODS:
        flash(request, "Please select a valid payment method.", "error")
        return RedirectResponse("/my-orders", status_code=303)

    order_row = fetch_one(
        """
        SELECT o.order_id, o.delivery_type, o.delivery_address_id, o.estimated_delivery_time,
               ra.latitude AS rest_lat, ra.longitude AS rest_lon
        FROM orders o
        INNER JOIN restaurant r ON o.restaurant_id = r.restaurant_id
        INNER JOIN address ra ON r.address_id = ra.address_id
        WHERE o.order_id = %s AND o.customer_id = %s AND o.order_status = 'Order Confirmed' AND o.is_active = TRUE
        """,
        (order_id, user["customer_id"]),
    )
    if not order_row:
        flash(request, "Only orders in 'Order Confirmed' status can be edited.", "warning")
        return RedirectResponse("/my-orders", status_code=303)

    new_addr_id = order_row["delivery_address_id"]
    new_eta = order_row["estimated_delivery_time"]
    if order_row["delivery_type"] == "Pick_up":
        new_addr_id = None
    elif delivery_address_id.strip():
        if not delivery_address_id.strip().isdigit():
            flash(request, "Invalid delivery address selected.", "error")
            return RedirectResponse("/my-orders", status_code=303)
        addr = fetch_one(
            """
            SELECT a.address_id, a.latitude, a.longitude
            FROM address a
            INNER JOIN customer_address ca ON a.address_id = ca.address_id
            WHERE ca.customer_id = %s AND a.address_id = %s AND ca.is_active = TRUE
            """,
            (user["customer_id"], int(delivery_address_id.strip())),
        )
        if not addr:
            flash(request, "Selected delivery address was not found in your saved addresses.", "error")
            return RedirectResponse("/my-orders", status_code=303)
        new_addr_id = addr["address_id"]
        new_eta = estimate_delivery_minutes(
            order_row["rest_lat"], order_row["rest_lon"], addr["latitude"], addr["longitude"], order_row["delivery_type"]
        )

    updated = execute_query(
        """
        UPDATE orders
        SET payment_method = %s,
            delivery_address_id = %s,
            estimated_delivery_time = %s
        WHERE order_id = %s AND customer_id = %s AND order_status = 'Order Confirmed' AND is_active = TRUE
        """,
        (payment_clean, new_addr_id, new_eta, order_id, user["customer_id"]),
    )
    if updated:
        flash(request, f"Order #{order_id} updated.", "success")
    else:
        flash(request, "Only orders in 'Order Confirmed' status can be edited.", "warning")
    return RedirectResponse("/my-orders", status_code=303)


@app.post("/my-orders/{order_id}/delete")
def delete_my_order(
    request: Request,
    order_id: int,
    cancellation_reason: str = Form(""),
):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    reason_clean = cancellation_reason.strip()
    if len(reason_clean) < 3 or len(reason_clean) > 500:
        flash(request, "Please provide a cancellation reason (3 to 500 characters).", "warning")
        return RedirectResponse("/my-orders", status_code=303)

    cancelled = execute_query(
        """
        UPDATE orders
        SET order_status = 'Cancelled by customer', cancellation_reason = %s
        WHERE order_id = %s AND customer_id = %s AND order_status = 'Order Confirmed' AND is_active = TRUE
        """,
        (reason_clean, order_id, user["customer_id"]),
    )
    if cancelled:
        flash(request, f"Order #{order_id} cancelled by customer (reason recorded).", "info")
        return RedirectResponse("/my-orders", status_code=303)

    # Business Rule: customer may cancel if >= 1 hour passed and order is still not Delivered
    late_cancelled = execute_query(
        """
        UPDATE orders
        SET order_status = 'Cancelled by customer', cancellation_reason = %s
        WHERE order_id = %s
          AND customer_id = %s
          AND order_status IN ('Preparing', 'On the way')
          AND is_active = TRUE
          AND EXTRACT(EPOCH FROM (NOW() - order_date)) >= 3600
        """,
        (reason_clean, order_id, user["customer_id"]),
    )
    if late_cancelled:
        flash(request, f"Delayed Order #{order_id} (>1 hour) cancelled by customer (reason recorded).", "info")
    else:
        flash(
            request,
            "Orders can only be cancelled while 'Order Confirmed' or if more than 1 hour has passed without delivery.",
            "warning",
        )
    return RedirectResponse("/my-orders", status_code=303)


# ---------------------------------------------------------------------------
# Order-Linked Restaurant Reviews (INSERT / UPDATE / DELETE)
# ---------------------------------------------------------------------------
@app.post("/my-orders/{order_id}/review")
def create_order_review(
    request: Request,
    order_id: int,
    rating: int = Form(...),
    comment: str = Form(""),
):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    if rating < 1 or rating > 5:
        flash(request, "Rating must be between 1 and 5 stars.", "error")
        return RedirectResponse("/my-orders", status_code=303)

    order = fetch_one(
        """
        SELECT order_id, restaurant_id, order_status
        FROM orders
        WHERE order_id = %s AND customer_id = %s AND is_active = TRUE
        """,
        (order_id, user["customer_id"]),
    )
    if not order or order["order_status"] != "Delivered":
        flash(request, "You can only review your own Delivered orders.", "warning")
        return RedirectResponse("/my-orders", status_code=303)

    existing_rev = fetch_one(
        "SELECT restaurant_review_id, is_active FROM restaurant_review WHERE order_id = %s",
        (order_id,),
    )
    if existing_rev:
        if existing_rev["is_active"]:
            flash(request, "This order has already been reviewed.", "warning")
        else:
            execute_query(
                """
                UPDATE restaurant_review
                SET rating = %s, comment = %s, date = CURRENT_TIMESTAMP, is_active = TRUE
                WHERE restaurant_review_id = %s AND customer_id = %s
                """,
                (rating, comment.strip() or None, existing_rev["restaurant_review_id"], user["customer_id"]),
            )
            flash(request, f"Review submitted for Order #{order_id}!", "success")
        return RedirectResponse("/my-orders", status_code=303)

    try:
        execute_query(
            """
            INSERT INTO restaurant_review (customer_id, restaurant_id, order_id, rating, comment)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user["customer_id"], order["restaurant_id"], order_id, rating, comment.strip() or None),
        )
        flash(request, f"Review submitted for Order #{order_id}!", "success")
    except pg_errors.UniqueViolation:
        flash(request, "This order has already been reviewed.", "warning")
    return RedirectResponse("/my-orders", status_code=303)


@app.post("/reviews/{review_id}/update")
def update_review(
    request: Request,
    review_id: int,
    rating: int = Form(...),
    comment: str = Form(""),
):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    if rating < 1 or rating > 5:
        flash(request, "Rating must be between 1 and 5 stars.", "error")
        return RedirectResponse("/my-orders", status_code=303)

    updated = execute_query(
        """
        UPDATE restaurant_review
        SET rating = %s, comment = %s
        WHERE restaurant_review_id = %s AND customer_id = %s AND is_active = TRUE
        """,
        (rating, comment.strip() or None, review_id, user["customer_id"]),
    )
    if updated:
        flash(request, "Your review has been updated.", "success")
    else:
        flash(request, "Could not update review.", "error")
    return RedirectResponse("/my-orders", status_code=303)


@app.post("/reviews/{review_id}/delete")
def delete_review(request: Request, review_id: int):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE restaurant_review SET is_active = FALSE WHERE restaurant_review_id = %s AND customer_id = %s AND is_active = TRUE",
        (review_id, user["customer_id"]),
    )
    if updated:
        flash(request, "Review archived (hidden from public view).", "info")
    else:
        flash(request, "Could not remove review.", "error")
    return RedirectResponse("/my-orders", status_code=303)


# ---------------------------------------------------------------------------
# Member Profile + Customer Saved Addresses & Payment Info CRUD
# ---------------------------------------------------------------------------
@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request):
    user, redirect = require_login(request)
    if redirect:
        return redirect

    saved_addresses = []
    saved_payments = []
    if user["customer_id"]:
        saved_addresses = fetch_all(
            """
            SELECT a.*
            FROM address a
            INNER JOIN customer_address ca ON a.address_id = ca.address_id
            WHERE ca.customer_id = %s AND ca.is_active = TRUE
            ORDER BY a.address_id DESC
            """,
            (user["customer_id"],),
        )
        saved_payments = fetch_all(
            """
            SELECT * FROM customer_payment_info
            WHERE customer_id = %s AND is_active = TRUE
            ORDER BY payment_info_id DESC
            """,
            (user["customer_id"],),
        )
    return render(
        request,
        "profile.html",
        {"saved_addresses": saved_addresses, "saved_payments": saved_payments},
    )


@app.post("/profile")
def profile_update(
    request: Request,
    email: str = Form(...),
    first_name: str = Form(...),
    middle_name: str = Form(""),
    last_name: str = Form(...),
    phone_number: str = Form(...),
    gender: Optional[str] = Form(None),
):
    user, redirect = require_login(request)
    if redirect:
        return redirect

    ip = _client_ip(request)
    reg_bucket = f"register:ip:{ip}"
    if _is_rate_limited(reg_bucket, AUTH_WINDOW_SECONDS):
        flash(request, "Too many registration attempts. Please wait 10 minutes and try again.", "error")
        return RedirectResponse("/register", status_code=303)
    _record_rate_hit(reg_bucket, AUTH_WINDOW_SECONDS)

    email_clean = email.strip().lower()
    phone_clean = phone_number.strip()
    fname = first_name.strip()
    lname = last_name.strip()
    if not fname or not lname:
        flash(request, "First name and last name cannot be empty.", "error")
        return RedirectResponse("/profile", status_code=303)
    if not is_valid_email(email_clean):
        flash(request, "Please enter a valid email address (e.g. name@example.com).", "error")
        return RedirectResponse("/profile", status_code=303)
    if not is_valid_phone(phone_clean):
        flash(request, "Phone number must contain digits only (10 to 15 digits).", "error")
        return RedirectResponse("/profile", status_code=303)
    if user["customer_id"] and gender is not None and gender not in GENDERS:
        flash(request, "Please select a valid gender option.", "error")
        return RedirectResponse("/profile", status_code=303)

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE member
                    SET email = %s, first_name = %s, middle_name = %s, last_name = %s, phone_number = %s
                    WHERE member_id = %s
                    """,
                    (email_clean, fname, middle_name.strip() or None, lname, phone_clean, user["member_id"]),
                )
                if user["customer_id"] and gender:
                    cur.execute(
                        "UPDATE customer SET gender = %s WHERE customer_id = %s",
                        (gender, user["customer_id"]),
                    )
        invalidate_current_user(request)
        flash(request, "Account information updated.", "success")
    except pg_errors.UniqueViolation:
        flash(request, "That email address is already used by another account.", "error")
    except (pg_errors.CheckViolation, pg_errors.StringDataRightTruncation):
        flash(request, "Please check input lengths and formatting.", "error")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/password")
def profile_password_update(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
):
    user, redirect = require_login(request)
    if redirect:
        return redirect

    pwd_bucket = f"pwd:user:{user['member_id']}"
    if _is_rate_limited(pwd_bucket, AUTH_WINDOW_SECONDS):
        flash(request, "Too many incorrect password attempts. Please wait 10 minutes and try again.", "error")
        return RedirectResponse("/profile", status_code=303)

    row = fetch_one("SELECT password_hash FROM member WHERE member_id = %s", (user["member_id"],))
    if not row or not verify_password(current_password, row["password_hash"]):
        _record_rate_hit(pwd_bucket, AUTH_WINDOW_SECONDS)
        flash(request, "Current password is incorrect.", "error")
        return RedirectResponse("/profile", status_code=303)
    if len(new_password) < 6 or len(new_password.encode("utf-8")) > 72:
        flash(request, "New password must be between 6 and 72 bytes long.", "error")
        return RedirectResponse("/profile", status_code=303)
    if new_password != confirm_password:
        flash(request, "New passwords do not match.", "error")
        return RedirectResponse("/profile", status_code=303)

    new_hash = hash_password(new_password)
    execute_query(
        "UPDATE member SET password_hash = %s WHERE member_id = %s",
        (new_hash, user["member_id"]),
    )
    _clear_rate_bucket(pwd_bucket)
    request.session["pwd_sig"] = password_signature(new_hash)
    invalidate_current_user(request)
    flash(request, "Password updated and securely hashed with bcrypt.", "success")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/addresses/create")
def customer_address_create(
    request: Request,
    address_title: str = Form(""),
    province: str = Form("Ankara"),
    district: str = Form(...),
    subdistrict: str = Form(...),
    neighborhood: str = Form(...),
    street: str = Form(...),
    floor: str = Form(""),
    building_no: str = Form(""),
    latitude: str = Form("39.900000"),
    longitude: str = Form("32.850000"),
    details: str = Form(""),
):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    prov, dist, sub, neigh, st = province.strip(), district.strip(), subdistrict.strip(), neighborhood.strip(), street.strip()
    if not all([prov, dist, sub, neigh, st]):
        flash(request, "Province, district, subdistrict, neighborhood, and street are required.", "error")
        return RedirectResponse("/profile", status_code=303)

    lat_val = safe_decimal(latitude)
    lon_val = safe_decimal(longitude)
    if (
        lat_val is None
        or lon_val is None
        or lat_val < Decimal("-90")
        or lat_val > Decimal("90")
        or lon_val < Decimal("-180")
        or lon_val > Decimal("180")
    ):
        flash(request, "Latitude must be between -90 and 90 and longitude between -180 and 180.", "error")
        return RedirectResponse("/profile", status_code=303)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO address (
                    address_title, province, district, subdistrict, neighborhood,
                    street, floor, building_no, latitude, longitude, details
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING address_id
                """,
                (
                    address_title.strip() or None,
                    prov,
                    dist,
                    sub,
                    neigh,
                    st,
                    floor.strip() or None,
                    building_no.strip() or None,
                    lat_val,
                    lon_val,
                    details.strip() or None,
                ),
            )
            aid = cur.fetchone()["address_id"]
            cur.execute(
                "INSERT INTO customer_address (customer_id, address_id) VALUES (%s, %s)",
                (user["customer_id"], aid),
            )
    flash(request, "Saved delivery address added.", "success")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/addresses/{address_id}/update")
def customer_address_update(
    request: Request,
    address_id: int,
    address_title: str = Form(""),
    province: str = Form("Ankara"),
    district: str = Form(...),
    subdistrict: str = Form(...),
    neighborhood: str = Form(...),
    street: str = Form(...),
    floor: str = Form(""),
    building_no: str = Form(""),
    latitude: str = Form(""),
    longitude: str = Form(""),
    details: str = Form(""),
):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    prov, dist, sub, neigh, st = province.strip(), district.strip(), subdistrict.strip(), neighborhood.strip(), street.strip()
    if not all([prov, dist, sub, neigh, st]):
        flash(request, "Province, district, subdistrict, neighborhood, and street cannot be empty.", "error")
        return RedirectResponse("/profile", status_code=303)

    lat_val = safe_decimal(latitude) if latitude.strip() else None
    lon_val = safe_decimal(longitude) if longitude.strip() else None
    if (latitude.strip() or longitude.strip()) and (
        lat_val is None
        or lon_val is None
        or lat_val < Decimal("-90")
        or lat_val > Decimal("90")
        or lon_val < Decimal("-180")
        or lon_val > Decimal("180")
    ):
        flash(request, "Latitude must be between -90 and 90 and longitude between -180 and 180.", "error")
        return RedirectResponse("/profile", status_code=303)

    owns = fetch_one(
        "SELECT 1 FROM customer_address WHERE customer_id = %s AND address_id = %s AND is_active = TRUE",
        (user["customer_id"], address_id),
    )
    if not owns:
        flash(request, "You cannot edit this address.", "error")
        return RedirectResponse("/profile", status_code=303)

    # Do not mutate an address in-place if it is shared with another customer or referenced by orders
    shared_or_used = fetch_one(
        """
        SELECT
            EXISTS(SELECT 1 FROM customer_address WHERE address_id = %s AND customer_id <> %s) AS other_customer,
            EXISTS(SELECT 1 FROM orders WHERE delivery_address_id = %s) AS used_in_orders,
            EXISTS(SELECT 1 FROM restaurant WHERE address_id = %s) AS is_restaurant
        """,
        (address_id, user["customer_id"], address_id, address_id),
    )

    if shared_or_used and (shared_or_used["other_customer"] or shared_or_used["used_in_orders"] or shared_or_used["is_restaurant"]):
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO address (
                        address_title, province, district, subdistrict, neighborhood,
                        street, floor, building_no, latitude, longitude, details
                    )
                    SELECT %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, latitude), COALESCE(%s, longitude), %s
                    FROM address WHERE address_id = %s
                    RETURNING address_id
                    """,
                    (
                        address_title.strip() or None,
                        prov,
                        dist,
                        sub,
                        neigh,
                        st,
                        floor.strip() or None,
                        building_no.strip() or None,
                        lat_val,
                        lon_val,
                        details.strip() or None,
                        address_id,
                    ),
                )
                new_aid = cur.fetchone()["address_id"]
                cur.execute(
                    "UPDATE customer_address SET is_active = FALSE WHERE customer_id = %s AND address_id = %s",
                    (user["customer_id"], address_id),
                )
                cur.execute(
                    "INSERT INTO customer_address (customer_id, address_id, is_active) VALUES (%s, %s, TRUE)",
                    (user["customer_id"], new_aid),
                )
    else:
        execute_query(
            """
            UPDATE address
            SET address_title = %s, province = %s, district = %s, subdistrict = %s,
                neighborhood = %s, street = %s, floor = %s, building_no = %s,
                latitude = COALESCE(%s, latitude), longitude = COALESCE(%s, longitude),
                details = %s
            WHERE address_id = %s
            """,
            (
                address_title.strip() or None,
                prov,
                dist,
                sub,
                neigh,
                st,
                floor.strip() or None,
                building_no.strip() or None,
                lat_val,
                lon_val,
                details.strip() or None,
                address_id,
            ),
        )
    flash(request, "Saved delivery address updated.", "success")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/addresses/{address_id}/delete")
def customer_address_delete(request: Request, address_id: int):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE customer_address SET is_active = FALSE WHERE customer_id = %s AND address_id = %s AND is_active = TRUE",
        (user["customer_id"], address_id),
    )
    if updated:
        flash(request, "Saved address removed from your account.", "info")
    else:
        flash(request, "Address not found on your account.", "warning")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/payments/create")
def customer_payment_create(request: Request, saved_payment_info: str = Form(...)):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    info_clean = saved_payment_info.strip()
    if not info_clean or len(info_clean) > 120:
        flash(request, "Payment method label must be between 1 and 120 characters.", "error")
        return RedirectResponse("/profile", status_code=303)

    execute_query(
        "INSERT INTO customer_payment_info (customer_id, saved_payment_info) VALUES (%s, %s)",
        (user["customer_id"], info_clean),
    )
    flash(request, "Saved payment method added.", "success")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/payments/{payment_info_id}/update")
def customer_payment_update(
    request: Request,
    payment_info_id: int,
    saved_payment_info: str = Form(...),
):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    info_clean = saved_payment_info.strip()
    if not info_clean or len(info_clean) > 120:
        flash(request, "Payment method label must be between 1 and 120 characters.", "error")
        return RedirectResponse("/profile", status_code=303)

    updated = execute_query(
        """
        UPDATE customer_payment_info
        SET saved_payment_info = %s
        WHERE payment_info_id = %s AND customer_id = %s AND is_active = TRUE
        """,
        (info_clean, payment_info_id, user["customer_id"]),
    )
    if updated:
        flash(request, "Saved payment method updated.", "success")
    else:
        flash(request, "Payment method not found.", "warning")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/payments/{payment_info_id}/delete")
def customer_payment_delete(request: Request, payment_info_id: int):
    user, blocked = require_customer(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE customer_payment_info SET is_active = FALSE WHERE payment_info_id = %s AND customer_id = %s AND is_active = TRUE",
        (payment_info_id, user["customer_id"]),
    )
    if updated:
        flash(request, "Saved payment method removed.", "info")
    else:
        flash(request, "Payment method not found.", "warning")
    return RedirectResponse("/profile", status_code=303)


# ---------------------------------------------------------------------------
# RESTAURANT MANAGER PORTAL (Strict RBAC: role == 'manager')
# ---------------------------------------------------------------------------
@app.get("/manager", response_class=HTMLResponse)
def manager_dashboard(request: Request):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    rid = user["managed_restaurant_id"]
    restaurant = fetch_one(
        """
        SELECT r.*, a.province, a.district, a.neighborhood, a.street,
               COALESCE(ROUND(AVG(rev.rating), 2), 0.00) AS avg_rating,
               COUNT(rev.restaurant_review_id)           AS review_count
        FROM restaurant r
        INNER JOIN address a ON r.address_id = a.address_id
        LEFT JOIN restaurant_review rev ON r.restaurant_id = rev.restaurant_id AND rev.is_active = TRUE
        WHERE r.restaurant_id = %s
        GROUP BY r.restaurant_id, a.address_id
        """,
        (rid,),
    )
    if restaurant:
        restaurant["banner_url"] = get_restaurant_banner_url(restaurant["restaurant_id"], restaurant["name"])
    kpis = fetch_one(
        """
        SELECT
            COALESCE(SUM(total_price) FILTER (WHERE order_status NOT LIKE 'Cancelled%%'), 0) AS revenue,
            COUNT(*) AS order_count,
            (SELECT COUNT(*) FROM product WHERE restaurant_id = %s AND is_active = TRUE) AS product_count
        FROM orders
        WHERE restaurant_id = %s AND is_active = TRUE
        """,
        (rid, rid),
    )
    cuisines = [
        r["cuisine_type"]
        for r in fetch_all(
            "SELECT cuisine_type FROM restaurant_cuisine WHERE restaurant_id = %s AND is_active = TRUE ORDER BY cuisine_type",
            (rid,),
        )
    ]
    delivery_types = [
        r["delivery_type"]
        for r in fetch_all(
            "SELECT delivery_type FROM restaurant_delivery_type WHERE restaurant_id = %s AND is_active = TRUE",
            (rid,),
        )
    ]
    working_hours = fetch_all(
        """
        SELECT day, opening_time, closing_time
        FROM restaurant_working_hours
        WHERE restaurant_id = %s AND is_active = TRUE
        ORDER BY ARRAY_POSITION(ARRAY['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'], day)
        """,
        (rid,),
    )
    reviews = fetch_all(
        """
        SELECT rev.*, m.first_name, m.last_name
        FROM restaurant_review rev
        INNER JOIN customer c ON rev.customer_id = c.customer_id
        INNER JOIN member m   ON c.member_id     = m.member_id
        WHERE rev.restaurant_id = %s AND rev.is_active = TRUE
        ORDER BY rev.date DESC
        """,
        (rid,),
    )
    return render(
        request,
        "manager/dashboard.html",
        {
            "active_nav": "overview",
            "restaurant": restaurant,
            "kpis": kpis,
            "cuisines_str": ", ".join(cuisines),
            "selected_delivery_types": delivery_types,
            "all_delivery_types": DELIVERY_TYPES,
            "working_hours": working_hours,
            "hours_by_day": {wh["day"]: wh for wh in working_hours},
            "days_of_week": DAYS_OF_WEEK,
            "reviews": reviews,
        },
    )


@app.post("/manager/working-hours/update")
async def manager_working_hours_update(request: Request):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    rid = user["managed_restaurant_id"]
    form = await request.form()
    parsed_hours = []
    closed_days = []
    for day in DAYS_OF_WEEK:
        if form.get(f"closed_{day}"):
            closed_days.append(day)
            continue
        open_t = str(form.get(f"open_{day}", "10:00")).strip()
        close_t = str(form.get(f"close_{day}", "23:00")).strip()
        if not is_valid_time(open_t) or not is_valid_time(close_t):
            flash(request, f"Invalid time format for {day}. Please use HH:MM (00:00 to 23:59).", "error")
            return RedirectResponse("/manager", status_code=303)
        parsed_hours.append((day, open_t, close_t))

    with get_db() as conn:
        with conn.cursor() as cur:
            for day in closed_days:
                cur.execute(
                    "UPDATE restaurant_working_hours SET is_active = FALSE WHERE restaurant_id = %s AND day = %s",
                    (rid, day),
                )
            for day, open_t, close_t in parsed_hours:
                cur.execute(
                    """
                    INSERT INTO restaurant_working_hours (restaurant_id, day, opening_time, closing_time, is_active)
                    VALUES (%s, %s, %s, %s, TRUE)
                    ON CONFLICT (restaurant_id, day)
                    DO UPDATE SET opening_time = EXCLUDED.opening_time, closing_time = EXCLUDED.closing_time, is_active = TRUE
                    """,
                    (rid, day, open_t, close_t),
                )
    flash(request, "Weekly working hours updated.", "success")
    return RedirectResponse("/manager", status_code=303)


@app.post("/manager/restaurant/update")
async def manager_restaurant_update(request: Request):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    rid = user["managed_restaurant_id"]
    form = await request.form()
    name = str(form.get("name", "")).strip()
    phone_number = str(form.get("phone_number", "")).strip()
    email = str(form.get("email", "")).strip().lower()
    min_order_amount = safe_decimal(form.get("min_order_amount", "0"))
    cuisines_raw = str(form.get("cuisines", ""))
    selected_dt = [dt for dt in form.getlist("delivery_types") if dt in DELIVERY_TYPES]

    if not name:
        flash(request, "Restaurant name cannot be empty.", "error")
        return RedirectResponse("/manager", status_code=303)
    if not is_valid_phone(phone_number):
        flash(request, "Phone number must contain digits only (10 to 15 digits).", "error")
        return RedirectResponse("/manager", status_code=303)
    if not is_valid_email(email):
        flash(request, "Please enter a valid restaurant email address.", "error")
        return RedirectResponse("/manager", status_code=303)
    if min_order_amount is None or min_order_amount < 0 or min_order_amount > MAX_MONEY_AMOUNT:
        flash(request, "Minimum order amount must be between 0 and 9,999,999.99 TL.", "error")
        return RedirectResponse("/manager", status_code=303)

    cuisines = [c.strip() for c in cuisines_raw.split(",") if c.strip()]
    if not selected_dt:
        selected_dt = ["Platform_carrier"]

    banner_upload = form.get("banner_image")
    remove_banner = bool(form.get("remove_banner"))
    banner_err = None

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE restaurant
                SET name = %s, phone_number = %s, email = %s, min_order_amount = %s
                WHERE restaurant_id = %s
                """,
                (name, phone_number, email, min_order_amount, rid),
            )
            if cuisines:
                cur.execute("UPDATE restaurant_cuisine SET is_active = FALSE WHERE restaurant_id = %s", (rid,))
                for c in dict.fromkeys(cuisines):
                    cur.execute(
                        """
                        INSERT INTO restaurant_cuisine (restaurant_id, cuisine_type, is_active)
                        VALUES (%s, %s, TRUE)
                        ON CONFLICT (restaurant_id, cuisine_type) DO UPDATE SET is_active = TRUE
                        """,
                        (rid, c),
                    )
            cur.execute("UPDATE restaurant_delivery_type SET is_active = FALSE WHERE restaurant_id = %s", (rid,))
            for dt in dict.fromkeys(selected_dt):
                cur.execute(
                    """
                    INSERT INTO restaurant_delivery_type (restaurant_id, delivery_type, is_active)
                    VALUES (%s, %s, TRUE)
                    ON CONFLICT (restaurant_id, delivery_type) DO UPDATE SET is_active = TRUE
                    """,
                    (rid, dt),
                )

    if remove_banner:
        remove_restaurant_banner(rid)
    elif banner_upload and getattr(banner_upload, "filename", None):
        banner_err = await save_restaurant_banner(rid, banner_upload)

    invalidate_current_user(request)
    if banner_err:
        flash(request, f"Restaurant details saved, but photo upload failed: {banner_err}", "warning")
    else:
        flash(request, "Restaurant profile updated.", "success")
    return RedirectResponse("/manager", status_code=303)


@app.get("/manager/products", response_class=HTMLResponse)
def manager_products(request: Request):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    rid = user["managed_restaurant_id"]
    products = fetch_all(
        "SELECT * FROM product WHERE restaurant_id = %s ORDER BY is_active DESC, product_id DESC",
        (rid,),
    )
    for p in products:
        p["final_price"] = effective_price(p["price"], p["discount_available"], p["discount_percentage"])
    return render(
        request,
        "manager/products.html",
        {
            "active_nav": "products",
            "products": products,
            "categories": PRODUCT_CATEGORIES,
        },
    )


@app.post("/manager/products/create")
def manager_product_create(
    request: Request,
    product_name: str = Form(...),
    description: str = Form(""),
    category: str = Form(...),
    price: str = Form(...),
    discount_available: Optional[str] = Form(None),
    discount_percentage: str = Form(""),
):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    pname = product_name.strip()
    price_dec = safe_decimal(price)
    if not pname:
        flash(request, "Product name cannot be empty.", "error")
        return RedirectResponse("/manager/products", status_code=303)
    if category not in PRODUCT_CATEGORIES:
        flash(request, "Please select a valid category.", "error")
        return RedirectResponse("/manager/products", status_code=303)
    if price_dec is None or price_dec <= Decimal("0.00") or price_dec > MAX_MONEY_AMOUNT:
        flash(request, "Price must be between 0.01 and 9,999,999.99 TL.", "error")
        return RedirectResponse("/manager/products", status_code=303)

    disc_flag, disc_pct, disc_err = parse_discount_fields(
        discount_available, discount_percentage, price_dec, auto_enable_on_value=True
    )
    if disc_err:
        flash(request, disc_err, "error")
        return RedirectResponse("/manager/products", status_code=303)

    execute_query(
        """
        INSERT INTO product (
            restaurant_id, product_name, description, category,
            price, is_available, discount_available, discount_percentage
        )
        VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)
        """,
        (
            user["managed_restaurant_id"],
            pname,
            description.strip() or None,
            category,
            price_dec,
            disc_flag,
            disc_pct,
        ),
    )
    flash(request, f"Product '{pname}' added to your menu.", "success")
    return RedirectResponse("/manager/products", status_code=303)


@app.post("/manager/products/{product_id}/update")
def manager_product_update(
    request: Request,
    product_id: int,
    product_name: str = Form(...),
    description: str = Form(""),
    category: str = Form(...),
    price: str = Form(...),
    is_available: Optional[str] = Form(None),
    discount_available: Optional[str] = Form(None),
    discount_percentage: str = Form(""),
):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    pname = product_name.strip()
    price_dec = safe_decimal(price)
    if not pname:
        flash(request, "Product name cannot be empty.", "error")
        return RedirectResponse("/manager/products", status_code=303)
    if category not in PRODUCT_CATEGORIES:
        flash(request, "Please select a valid category.", "error")
        return RedirectResponse("/manager/products", status_code=303)
    if price_dec is None or price_dec <= Decimal("0.00") or price_dec > MAX_MONEY_AMOUNT:
        flash(request, "Price must be between 0.01 and 9,999,999.99 TL.", "error")
        return RedirectResponse("/manager/products", status_code=303)

    disc_flag, disc_pct, disc_err = parse_discount_fields(
        discount_available, discount_percentage, price_dec, auto_enable_on_value=False
    )
    if disc_err:
        flash(request, disc_err, "error")
        return RedirectResponse("/manager/products", status_code=303)

    updated = execute_query(
        """
        UPDATE product
        SET product_name = %s, description = %s, category = %s, price = %s,
            is_available = %s, discount_available = %s, discount_percentage = %s
        WHERE product_id = %s AND restaurant_id = %s
        """,
        (
            pname,
            description.strip() or None,
            category,
            price_dec,
            bool(is_available),
            disc_flag,
            disc_pct,
            product_id,
            user["managed_restaurant_id"],
        ),
    )
    if updated:
        flash(request, f"Product #{product_id} updated.", "success")
    else:
        flash(request, f"Product #{product_id} was not found in your restaurant.", "error")
    return RedirectResponse("/manager/products", status_code=303)


@app.post("/manager/products/{product_id}/delete")
def manager_product_delete(request: Request, product_id: int):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE product SET is_active = FALSE, is_available = FALSE WHERE product_id = %s AND restaurant_id = %s AND is_active = TRUE",
        (product_id, user["managed_restaurant_id"]),
    )
    if updated:
        flash(request, f"Product #{product_id} archived as passive (hidden from customers, preserved in database).", "info")
    else:
        flash(request, f"Product #{product_id} not found or already passive.", "warning")
    return RedirectResponse("/manager/products", status_code=303)


@app.post("/manager/products/{product_id}/restore")
def manager_product_restore(request: Request, product_id: int):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE product SET is_active = TRUE, is_available = TRUE WHERE product_id = %s AND restaurant_id = %s AND is_active = FALSE",
        (product_id, user["managed_restaurant_id"]),
    )
    if updated:
        flash(request, f"Product #{product_id} restored to active menu.", "success")
    else:
        flash(request, f"Product #{product_id} not found or already active.", "warning")
    return RedirectResponse("/manager/products", status_code=303)


@app.get("/manager/orders", response_class=HTMLResponse)
def manager_orders(request: Request):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    orders = fetch_all(
        """
        SELECT
            o.*,
            m.first_name || ' ' || m.last_name AS customer_name,
            m.phone_number                     AS customer_phone,
            CASE
                WHEN o.delivery_type = 'Pick_up' THEN 'Self Pick-up at Restaurant'
                ELSE COALESCE(a.district || ', ' || a.neighborhood || ', ' || a.street, 'Address removed')
            END AS delivery_location,
            STRING_AGG(p.product_name || ' × ' || oi.quantity, ', ' ORDER BY p.product_name) AS items_summary
        FROM orders o
        INNER JOIN customer c     ON o.customer_id         = c.customer_id
        INNER JOIN member m       ON c.member_id           = m.member_id
        LEFT  JOIN address a      ON o.delivery_address_id = a.address_id
        LEFT  JOIN order_items oi ON o.order_id            = oi.order_id
        LEFT  JOIN product p      ON oi.product_id         = p.product_id
        WHERE o.restaurant_id = %s
          AND o.order_status IN ('Order Confirmed', 'Preparing', 'On the way')
          AND o.is_active = TRUE
        GROUP BY o.order_id, m.first_name, m.last_name, m.phone_number, a.address_id
        ORDER BY o.order_date DESC
        """,
        (user["managed_restaurant_id"],),
    )
    return render(
        request,
        "manager/orders.html",
        {"active_nav": "orders", "orders": orders, "order_statuses": MANAGER_ORDER_STATUSES},
    )


@app.get("/manager/past-orders", response_class=HTMLResponse)
def manager_past_orders(request: Request):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    orders = fetch_all(
        """
        SELECT
            o.*,
            m.first_name || ' ' || m.last_name AS customer_name,
            m.phone_number                     AS customer_phone,
            CASE
                WHEN o.delivery_type = 'Pick_up' THEN 'Self Pick-up at Restaurant'
                ELSE COALESCE(a.district || ', ' || a.neighborhood || ', ' || a.street, 'Address removed')
            END AS delivery_location,
            STRING_AGG(p.product_name || ' × ' || oi.quantity, ', ' ORDER BY p.product_name) AS items_summary
        FROM orders o
        INNER JOIN customer c     ON o.customer_id         = c.customer_id
        INNER JOIN member m       ON c.member_id           = m.member_id
        LEFT  JOIN address a      ON o.delivery_address_id = a.address_id
        LEFT  JOIN order_items oi ON o.order_id            = oi.order_id
        LEFT  JOIN product p      ON oi.product_id         = p.product_id
        WHERE o.restaurant_id = %s
          AND (o.order_status = 'Delivered' OR o.order_status LIKE 'Cancelled%%')
          AND o.is_active = TRUE
        GROUP BY o.order_id, m.first_name, m.last_name, m.phone_number, a.address_id
        ORDER BY o.order_date DESC
        """,
        (user["managed_restaurant_id"],),
    )
    return render(
        request,
        "manager/past_orders.html",
        {"active_nav": "past_orders", "orders": orders},
    )


@app.post("/manager/orders/{order_id}/update")
def manager_order_update(
    request: Request,
    order_id: int,
    order_status: str = Form(...),
    cancellation_reason: str = Form(""),
):
    user, blocked = require_manager(request)
    if blocked:
        return blocked

    if order_status not in MANAGER_ORDER_STATUSES:
        flash(request, "Invalid order status selected.", "error")
        return RedirectResponse("/manager/orders", status_code=303)

    allowed_next = {
        "Order Confirmed": {"Preparing", "On the way", "Delivered", "Cancelled by restaurant", "Cancelled because of carrier problems"},
        "Preparing": {"On the way", "Delivered", "Cancelled by restaurant", "Cancelled because of carrier problems"},
        "On the way": {"Delivered", "Cancelled by restaurant", "Cancelled because of carrier problems"},
    }
    current = fetch_one(
        "SELECT order_status FROM orders WHERE order_id = %s AND restaurant_id = %s AND is_active = TRUE",
        (order_id, user["managed_restaurant_id"]),
    )
    if not current or current["order_status"] not in allowed_next:
        flash(request, f"Order #{order_id} could not be updated (already completed/cancelled or not found).", "warning")
        return RedirectResponse("/manager/orders", status_code=303)
    cur_status = current["order_status"]
    if order_status == cur_status:
        flash(request, f"Order #{order_id} is already in '{cur_status}'.", "info")
        return RedirectResponse("/manager/orders", status_code=303)
    if order_status not in allowed_next[cur_status]:
        flash(request, f"Cannot move order #{order_id} backward from '{cur_status}' to '{order_status}'.", "error")
        return RedirectResponse("/manager/orders", status_code=303)

    reason_clean = None
    if order_status in CANCELLED_STATUSES:
        reason_clean = cancellation_reason.strip()
        if len(reason_clean) < 3 or len(reason_clean) > 500:
            flash(request, "Please provide a cancellation reason (3 to 500 characters) when cancelling an order.", "error")
            return RedirectResponse("/manager/orders", status_code=303)

    updated = execute_query(
        """
        UPDATE orders
        SET order_status = %s, cancellation_reason = %s
        WHERE order_id = %s
          AND restaurant_id = %s
          AND order_status = %s
          AND is_active = TRUE
        """,
        (order_status, reason_clean, order_id, user["managed_restaurant_id"], cur_status),
    )
    if not updated:
        flash(request, f"Order #{order_id} could not be updated (already completed/cancelled or not found).", "warning")
    elif order_status == "Delivered" or order_status in CANCELLED_STATUSES:
        flash(request, f"Order #{order_id} marked as '{order_status}' and moved to Past Orders.", "success")
    else:
        flash(request, f"Order #{order_id} moved to '{order_status}'.", "success")
    return RedirectResponse("/manager/orders", status_code=303)


# ---------------------------------------------------------------------------
# ADMIN PANEL (Strict RBAC: role == 'admin')
# ---------------------------------------------------------------------------
@app.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    kpis = fetch_one(
        """
        SELECT
            (SELECT COALESCE(SUM(total_price), 0) FROM orders WHERE order_status NOT LIKE 'Cancelled%%' AND is_active = TRUE) AS total_revenue,
            (SELECT COUNT(*) FROM orders WHERE is_active = TRUE) AS total_orders,
            (SELECT COUNT(*) FROM restaurant WHERE is_active = TRUE) AS total_restaurants,
            (SELECT COUNT(*) FROM member WHERE is_active = TRUE) AS total_members
        """
    )

    # Complex Query 1: Multi-table JOIN (7 tables!)
    q1_join = fetch_all(
        """
        SELECT
            o.order_id,
            m.first_name || ' ' || m.last_name AS customer_name,
            r.name                              AS restaurant_name,
            CASE
                WHEN o.delivery_type = 'Pick_up' THEN 'Self Pick-up'
                ELSE COALESCE(a.district || ', ' || a.neighborhood, 'Address removed')
            END AS delivery_location,
            o.delivery_type,
            o.payment_method,
            o.order_status,
            o.cancellation_reason,
            STRING_AGG(p.product_name || ' (x' || oi.quantity || ')', ', ' ORDER BY p.product_name) AS ordered_products,
            o.total_price
        FROM orders o
        INNER JOIN customer c     ON o.customer_id         = c.customer_id
        INNER JOIN member m       ON c.member_id           = m.member_id
        INNER JOIN restaurant r   ON o.restaurant_id       = r.restaurant_id
        INNER JOIN order_items oi ON o.order_id            = oi.order_id
        INNER JOIN product p      ON oi.product_id         = p.product_id
        LEFT  JOIN address a      ON o.delivery_address_id = a.address_id
        WHERE o.is_active = TRUE
        GROUP BY o.order_id, m.first_name, m.last_name, r.name, a.district, a.neighborhood,
                 o.delivery_type, o.payment_method, o.order_status, o.cancellation_reason, o.total_price
        ORDER BY o.order_date DESC
        """
    )

    # Complex Query 2: GROUP BY + ORDER BY
    q2_groupby = fetch_all(
        """
        SELECT
            r.restaurant_id,
            r.name                                       AS restaurant_name,
            COALESCE(cuisines.cuisine_list, 'General')   AS cuisines,
            COUNT(o.order_id)                            AS total_orders,
            COALESCE(SUM(o.total_price), 0.00)           AS total_revenue,
            COALESCE(ROUND(AVG(o.total_price), 2), 0.00) AS avg_order_value,
            COALESCE(rev_stats.derived_rating, 0.00)     AS derived_rating
        FROM restaurant r
        LEFT JOIN orders o
               ON r.restaurant_id = o.restaurant_id AND o.order_status NOT LIKE 'Cancelled%%' AND o.is_active = TRUE
        LEFT JOIN (
            SELECT restaurant_id, ROUND(AVG(rating), 2) AS derived_rating
            FROM restaurant_review
            WHERE is_active = TRUE
            GROUP BY restaurant_id
        ) rev_stats ON r.restaurant_id = rev_stats.restaurant_id
        LEFT JOIN (
            SELECT restaurant_id, STRING_AGG(cuisine_type, ', ' ORDER BY cuisine_type) AS cuisine_list
            FROM restaurant_cuisine
            WHERE is_active = TRUE
            GROUP BY restaurant_id
        ) cuisines ON r.restaurant_id = cuisines.restaurant_id
        WHERE r.is_active = TRUE
        GROUP BY r.restaurant_id, r.name, cuisines.cuisine_list, rev_stats.derived_rating
        ORDER BY total_revenue DESC, derived_rating DESC
        """
    )

    # Complex Query 3: Subquery
    q3_subquery = fetch_all(
        """
        SELECT
            c.customer_id,
            m.email,
            m.first_name || ' ' || m.last_name AS customer_name,
            COUNT(o.order_id)                   AS order_count,
            SUM(o.total_price)                  AS total_spent,
            ROUND((
                SELECT AVG(customer_total)
                FROM (
                    SELECT SUM(total_price) AS customer_total
                    FROM orders
                    WHERE order_status NOT LIKE 'Cancelled%%' AND is_active = TRUE
                    GROUP BY customer_id
                ) AS sub_avg
            ), 2)                               AS platform_avg_spending
        FROM customer c
        INNER JOIN member m ON c.member_id   = m.member_id
        INNER JOIN orders o ON c.customer_id = o.customer_id
        WHERE o.order_status NOT LIKE 'Cancelled%%' AND o.is_active = TRUE
        GROUP BY c.customer_id, m.email, m.first_name, m.last_name
        HAVING SUM(o.total_price) > (
            SELECT AVG(customer_total)
            FROM (
                SELECT SUM(total_price) AS customer_total
                FROM orders
                WHERE order_status NOT LIKE 'Cancelled%%' AND is_active = TRUE
                GROUP BY customer_id
            ) AS avg_calc
        )
        ORDER BY total_spent DESC
        """
    )

    table_stats = fetch_all(
        """
        SELECT
            table_name,
            (xpath('/row/cnt/text()', query_to_xml(
                format('SELECT count(*) AS cnt FROM %%I.%%I', table_schema, table_name),
                false, true, ''
            )))[1]::text::int AS row_count
        FROM information_schema.tables
        WHERE table_schema = 'public'
        ORDER BY table_name
        """
    )

    all_tables_ok = bool(table_stats) and all(t["row_count"] >= 3 for t in table_stats)

    return render(
        request,
        "admin/dashboard.html",
        {
            "active_nav": "dashboard",
            "kpis": kpis,
            "q1_join": q1_join,
            "q2_groupby": q2_groupby,
            "q3_subquery": q3_subquery,
            "table_stats": table_stats,
            "all_tables_ok": all_tables_ok,
        },
    )


# --- Admin: Restaurants CRUD ---
@app.get("/admin/restaurants", response_class=HTMLResponse)
def admin_restaurants(request: Request):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    restaurants = fetch_all(
        """
        SELECT
            r.*,
            a.province, a.district, a.neighborhood, a.street,
            COALESCE(cuis.cuisine_list, '')   AS cuisine_list,
            COALESCE(deliv.delivery_list, '') AS delivery_list,
            COALESCE(ROUND(AVG(rev.rating), 1), 0.0) AS derived_rating
        FROM restaurant r
        INNER JOIN address a ON r.address_id = a.address_id
        LEFT JOIN restaurant_review rev ON r.restaurant_id = rev.restaurant_id AND rev.is_active = TRUE
        LEFT JOIN (
            SELECT restaurant_id, STRING_AGG(cuisine_type, ', ' ORDER BY cuisine_type) AS cuisine_list
            FROM restaurant_cuisine
            WHERE is_active = TRUE
            GROUP BY restaurant_id
        ) cuis ON r.restaurant_id = cuis.restaurant_id
        LEFT JOIN (
            SELECT restaurant_id, STRING_AGG(delivery_type, ', ' ORDER BY delivery_type) AS delivery_list
            FROM restaurant_delivery_type
            WHERE is_active = TRUE
            GROUP BY restaurant_id
        ) deliv ON r.restaurant_id = deliv.restaurant_id
        GROUP BY r.restaurant_id, a.address_id, cuis.cuisine_list, deliv.delivery_list
        ORDER BY r.is_active DESC, r.restaurant_id DESC
        """
    )
    for r in restaurants:
        r["banner_url"] = get_restaurant_banner_url(r["restaurant_id"], r["name"])
    return render(
        request,
        "admin/restaurants.html",
        {
            "active_nav": "restaurants",
            "restaurants": restaurants,
            "delivery_types": DELIVERY_TYPES,
        },
    )


@app.post("/admin/restaurants/create")
async def admin_restaurant_create(request: Request):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    form = await request.form()
    name = str(form.get("name", "")).strip()
    phone_number = str(form.get("phone_number", "")).strip()
    email = str(form.get("email", "")).strip().lower()
    min_order_amount = safe_decimal(form.get("min_order_amount", "100"))
    province = str(form.get("province", "Ankara")).strip()
    district = str(form.get("district", "")).strip()
    subdistrict = str(form.get("subdistrict", "")).strip()
    neighborhood = str(form.get("neighborhood", "")).strip()
    street = str(form.get("street", "")).strip()
    lat_val = safe_decimal(form.get("latitude", "39.900000"))
    lon_val = safe_decimal(form.get("longitude", "32.850000"))
    cuisines = [c.strip() for c in str(form.get("cuisines", "Turkish")).split(",") if c.strip()]
    selected_dt = [dt for dt in form.getlist("delivery_types") if dt in DELIVERY_TYPES] or ["Platform_carrier"]

    if not name or not all([province, district, subdistrict, neighborhood, street]):
        flash(request, "Restaurant name and all address fields are required.", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)
    if (
        lat_val is None
        or lon_val is None
        or lat_val < Decimal("-90")
        or lat_val > Decimal("90")
        or lon_val < Decimal("-180")
        or lon_val > Decimal("180")
    ):
        flash(request, "Latitude must be between -90 and 90 and longitude between -180 and 180.", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)
    if not is_valid_phone(phone_number):
        flash(request, "Phone number must contain digits only (10 to 15 digits).", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)
    if not is_valid_email(email):
        flash(request, "Please enter a valid restaurant email address.", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)
    if min_order_amount is None or min_order_amount < 0 or min_order_amount > MAX_MONEY_AMOUNT:
        flash(request, "Minimum order amount must be between 0 and 9,999,999.99 TL.", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO address (address_title, province, district, subdistrict, neighborhood, street, latitude, longitude)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING address_id
                """,
                (name, province, district, subdistrict, neighborhood, street, lat_val, lon_val),
            )
            addr_id = cur.fetchone()["address_id"]

            cur.execute(
                """
                INSERT INTO restaurant (address_id, name, phone_number, email, min_order_amount)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING restaurant_id
                """,
                (addr_id, name, phone_number, email, min_order_amount),
            )
            rid = cur.fetchone()["restaurant_id"]

            for c in dict.fromkeys(cuisines or ["General"]):
                cur.execute(
                    "INSERT INTO restaurant_cuisine (restaurant_id, cuisine_type) VALUES (%s, %s)",
                    (rid, c),
                )
            for dt in dict.fromkeys(selected_dt):
                cur.execute(
                    "INSERT INTO restaurant_delivery_type (restaurant_id, delivery_type) VALUES (%s, %s)",
                    (rid, dt),
                )
            for day in DAYS_OF_WEEK:
                cur.execute(
                    """
                    INSERT INTO restaurant_working_hours (restaurant_id, day, opening_time, closing_time)
                    VALUES (%s, %s, '10:00', '23:00')
                    """,
                    (rid, day),
                )

    banner_upload = form.get("banner_image")
    banner_err = None
    if banner_upload and getattr(banner_upload, "filename", None):
        banner_err = await save_restaurant_banner(rid, banner_upload)

    if banner_err:
        flash(request, f"Restaurant '{name}' created (auto color assigned), but photo failed: {banner_err}", "warning")
    else:
        flash(request, f"Restaurant '{name}' created with address, cuisines, delivery types, and working hours.", "success")
    return RedirectResponse("/admin/restaurants", status_code=303)


@app.post("/admin/restaurants/{restaurant_id}/update")
async def admin_restaurant_update(request: Request, restaurant_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    form = await request.form()
    name_clean = str(form.get("name", "")).strip()
    phone_clean = str(form.get("phone_number", "")).strip()
    email_clean = str(form.get("email", "")).strip().lower()
    min_order_amount = safe_decimal(form.get("min_order_amount", "0"))
    cuisines_raw = str(form.get("cuisines", ""))
    selected_dt = [dt for dt in form.getlist("delivery_types") if dt in DELIVERY_TYPES]

    if not name_clean:
        flash(request, "Restaurant name cannot be empty.", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)
    if not is_valid_phone(phone_clean):
        flash(request, "Phone number must contain digits only (10 to 15 digits).", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)
    if not is_valid_email(email_clean):
        flash(request, "Please enter a valid restaurant email address.", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)
    if min_order_amount is None or min_order_amount < 0 or min_order_amount > MAX_MONEY_AMOUNT:
        flash(request, "Minimum order amount must be between 0 and 9,999,999.99 TL.", "error")
        return RedirectResponse("/admin/restaurants", status_code=303)

    cuisines = [c.strip() for c in cuisines_raw.split(",") if c.strip()]
    banner_upload = form.get("banner_image")
    remove_banner = bool(form.get("remove_banner"))
    banner_err = None

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE restaurant
                SET name = %s, phone_number = %s, email = %s, min_order_amount = %s
                WHERE restaurant_id = %s
                """,
                (name_clean, phone_clean, email_clean, min_order_amount, restaurant_id),
            )
            updated = cur.rowcount
            if updated:
                if cuisines:
                    cur.execute("UPDATE restaurant_cuisine SET is_active = FALSE WHERE restaurant_id = %s", (restaurant_id,))
                    for c in dict.fromkeys(cuisines):
                        cur.execute(
                            """
                            INSERT INTO restaurant_cuisine (restaurant_id, cuisine_type, is_active)
                            VALUES (%s, %s, TRUE)
                            ON CONFLICT (restaurant_id, cuisine_type) DO UPDATE SET is_active = TRUE
                            """,
                            (restaurant_id, c),
                        )
                if "has_delivery_types_field" in form or "delivery_types" in form:
                    dt_final = selected_dt or ["Platform_carrier"]
                    cur.execute("UPDATE restaurant_delivery_type SET is_active = FALSE WHERE restaurant_id = %s", (restaurant_id,))
                    for dt in dict.fromkeys(dt_final):
                        cur.execute(
                            """
                            INSERT INTO restaurant_delivery_type (restaurant_id, delivery_type, is_active)
                            VALUES (%s, %s, TRUE)
                            ON CONFLICT (restaurant_id, delivery_type) DO UPDATE SET is_active = TRUE
                            """,
                            (restaurant_id, dt),
                        )
    if updated:
        if remove_banner:
            remove_restaurant_banner(restaurant_id)
        elif banner_upload and getattr(banner_upload, "filename", None):
            banner_err = await save_restaurant_banner(restaurant_id, banner_upload)
        if banner_err:
            flash(request, f"Restaurant #{restaurant_id} updated, but photo upload failed: {banner_err}", "warning")
        else:
            flash(request, f"Restaurant #{restaurant_id} updated.", "success")
    else:
        flash(request, f"Restaurant #{restaurant_id} not found.", "error")
    return RedirectResponse("/admin/restaurants", status_code=303)


@app.post("/admin/restaurants/{restaurant_id}/delete")
def admin_restaurant_delete(request: Request, restaurant_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE restaurant SET is_active = FALSE WHERE restaurant_id = %s AND is_active = TRUE",
        (restaurant_id,),
    )
    if updated:
        flash(request, f"Restaurant #{restaurant_id} archived as passive (hidden from storefront, all data preserved).", "info")
    else:
        flash(request, f"Restaurant #{restaurant_id} not found or already passive.", "warning")
    return RedirectResponse("/admin/restaurants", status_code=303)


@app.post("/admin/restaurants/{restaurant_id}/restore")
def admin_restaurant_restore(request: Request, restaurant_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE restaurant SET is_active = TRUE WHERE restaurant_id = %s AND is_active = FALSE",
        (restaurant_id,),
    )
    if updated:
        flash(request, f"Restaurant #{restaurant_id} restored to active storefront.", "success")
    else:
        flash(request, f"Restaurant #{restaurant_id} not found or already active.", "warning")
    return RedirectResponse("/admin/restaurants", status_code=303)


# --- Admin: Products CRUD ---
@app.get("/admin/products", response_class=HTMLResponse)
def admin_products(request: Request):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    products = fetch_all(
        """
        SELECT p.*, r.name AS restaurant_name
        FROM product p
        INNER JOIN restaurant r ON p.restaurant_id = r.restaurant_id
        ORDER BY p.is_active DESC, p.product_id DESC
        """
    )
    for p in products:
        p["final_price"] = effective_price(p["price"], p["discount_available"], p["discount_percentage"])
    restaurants = fetch_all("SELECT restaurant_id, name, is_active FROM restaurant ORDER BY is_active DESC, name")
    active_restaurants = [r for r in restaurants if r["is_active"]]
    return render(
        request,
        "admin/products.html",
        {
            "active_nav": "products",
            "products": products,
            "restaurants": restaurants,
            "active_restaurants": active_restaurants,
            "categories": PRODUCT_CATEGORIES,
        },
    )


@app.post("/admin/products/create")
def admin_product_create(
    request: Request,
    restaurant_id: int = Form(...),
    product_name: str = Form(...),
    description: str = Form(""),
    category: str = Form(...),
    price: str = Form(...),
    discount_available: Optional[str] = Form(None),
    discount_percentage: str = Form(""),
):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    pname = product_name.strip()
    price_dec = safe_decimal(price)
    if not pname:
        flash(request, "Product name cannot be empty.", "error")
        return RedirectResponse("/admin/products", status_code=303)
    if category not in PRODUCT_CATEGORIES:
        flash(request, "Please select a valid category.", "error")
        return RedirectResponse("/admin/products", status_code=303)
    if price_dec is None or price_dec <= Decimal("0.00") or price_dec > MAX_MONEY_AMOUNT:
        flash(request, "Price must be between 0.01 and 9,999,999.99 TL.", "error")
        return RedirectResponse("/admin/products", status_code=303)

    disc_flag, disc_pct, disc_err = parse_discount_fields(
        discount_available, discount_percentage, price_dec, auto_enable_on_value=True
    )
    if disc_err:
        flash(request, disc_err, "error")
        return RedirectResponse("/admin/products", status_code=303)

    try:
        execute_query(
            """
            INSERT INTO product (
                restaurant_id, product_name, description, category,
                price, is_available, discount_available, discount_percentage
            )
            VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)
            """,
            (restaurant_id, pname, description.strip() or None, category, price_dec, disc_flag, disc_pct),
        )
        flash(request, f"Product '{pname}' added.", "success")
    except (pg_errors.ForeignKeyViolation, pg_errors.CheckViolation):
        flash(request, "Selected restaurant was not found or inputs violate table constraints.", "error")
    return RedirectResponse("/admin/products", status_code=303)


@app.post("/admin/products/{product_id}/update")
def admin_product_update(
    request: Request,
    product_id: int,
    restaurant_id: int = Form(...),
    product_name: str = Form(...),
    description: str = Form(""),
    category: str = Form(...),
    price: str = Form(...),
    is_available: Optional[str] = Form(None),
    discount_available: Optional[str] = Form(None),
    discount_percentage: str = Form(""),
):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    pname = product_name.strip()
    price_dec = safe_decimal(price)
    if not pname:
        flash(request, "Product name cannot be empty.", "error")
        return RedirectResponse("/admin/products", status_code=303)
    if category not in PRODUCT_CATEGORIES:
        flash(request, "Please select a valid category.", "error")
        return RedirectResponse("/admin/products", status_code=303)
    if price_dec is None or price_dec <= Decimal("0.00") or price_dec > MAX_MONEY_AMOUNT:
        flash(request, "Price must be between 0.01 and 9,999,999.99 TL.", "error")
        return RedirectResponse("/admin/products", status_code=303)

    disc_flag, disc_pct, disc_err = parse_discount_fields(
        discount_available, discount_percentage, price_dec, auto_enable_on_value=False
    )
    if disc_err:
        flash(request, disc_err, "error")
        return RedirectResponse("/admin/products", status_code=303)

    try:
        updated = execute_query(
            """
            UPDATE product
            SET restaurant_id = %s, product_name = %s, description = %s, category = %s,
                price = %s, is_available = %s, discount_available = %s, discount_percentage = %s
            WHERE product_id = %s
            """,
            (
                restaurant_id,
                pname,
                description.strip() or None,
                category,
                price_dec,
                bool(is_available),
                disc_flag,
                disc_pct,
                product_id,
            ),
        )
        if updated:
            flash(request, f"Product #{product_id} updated.", "success")
        else:
            flash(request, f"Product #{product_id} not found.", "error")
    except (pg_errors.ForeignKeyViolation, pg_errors.CheckViolation):
        flash(request, "Selected restaurant was not found or inputs violate table constraints.", "error")
    return RedirectResponse("/admin/products", status_code=303)


@app.post("/admin/products/{product_id}/delete")
def admin_product_delete(request: Request, product_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE product SET is_active = FALSE, is_available = FALSE WHERE product_id = %s AND is_active = TRUE",
        (product_id,),
    )
    if updated:
        flash(request, f"Product #{product_id} archived as passive (hidden from customers, all order history preserved).", "info")
    else:
        flash(request, f"Product #{product_id} not found or already passive.", "warning")
    return RedirectResponse("/admin/products", status_code=303)


@app.post("/admin/products/{product_id}/restore")
def admin_product_restore(request: Request, product_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked

    updated = execute_query(
        "UPDATE product SET is_active = TRUE, is_available = TRUE WHERE product_id = %s AND is_active = FALSE",
        (product_id,),
    )
    if updated:
        flash(request, f"Product #{product_id} restored to active catalog.", "success")
    else:
        flash(request, f"Product #{product_id} not found or already active.", "warning")
    return RedirectResponse("/admin/products", status_code=303)


# --- Admin: Orders Management ---
@app.get("/admin/orders", response_class=HTMLResponse)
def admin_orders(request: Request):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    orders = fetch_all(
        """
        SELECT
            o.*,
            m.first_name || ' ' || m.last_name AS customer_name,
            m.email                            AS customer_email,
            r.name                             AS restaurant_name,
            CASE
                WHEN o.delivery_type = 'Pick_up' THEN 'Self Pick-up'
                ELSE COALESCE(a.district || ', ' || a.neighborhood, 'Address removed')
            END AS delivery_location,
            STRING_AGG(p.product_name || ' × ' || oi.quantity, ', ' ORDER BY p.product_name) AS items_summary
        FROM orders o
        INNER JOIN customer c     ON o.customer_id         = c.customer_id
        INNER JOIN member m       ON c.member_id           = m.member_id
        INNER JOIN restaurant r   ON o.restaurant_id       = r.restaurant_id
        LEFT  JOIN address a      ON o.delivery_address_id = a.address_id
        LEFT  JOIN order_items oi ON o.order_id            = oi.order_id
        LEFT  JOIN product p      ON oi.product_id         = p.product_id
        GROUP BY o.order_id, m.first_name, m.last_name, m.email, r.name, a.address_id
        ORDER BY o.is_active DESC, o.order_date DESC
        """
    )
    return render(
        request,
        "admin/orders.html",
        {"active_nav": "orders", "orders": orders, "order_statuses": ORDER_STATUSES},
    )


@app.post("/admin/orders/{order_id}/update")
def admin_order_update(
    request: Request,
    order_id: int,
    order_status: str = Form(...),
    cancellation_reason: str = Form(""),
):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    if order_status not in ORDER_STATUSES:
        flash(request, "Invalid order status.", "error")
        return RedirectResponse("/admin/orders", status_code=303)
    reason_clean = None
    if order_status in CANCELLED_STATUSES:
        reason_clean = cancellation_reason.strip()
        if len(reason_clean) < 3 or len(reason_clean) > 500:
            flash(request, "Please provide a cancellation reason (3 to 500 characters) when cancelling an order.", "error")
            return RedirectResponse("/admin/orders", status_code=303)
    updated = execute_query(
        "UPDATE orders SET order_status = %s, cancellation_reason = %s WHERE order_id = %s",
        (order_status, reason_clean, order_id),
    )
    if updated:
        flash(request, f"Order #{order_id} status updated to '{order_status}'.", "success")
    else:
        flash(request, f"Order #{order_id} not found.", "warning")
    return RedirectResponse("/admin/orders", status_code=303)


@app.post("/admin/orders/{order_id}/delete")
def admin_order_delete(request: Request, order_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    updated = execute_query("UPDATE orders SET is_active = FALSE WHERE order_id = %s AND is_active = TRUE", (order_id,))
    if updated:
        flash(request, f"Order #{order_id} archived as passive (hidden from customer & manager views, preserved in database).", "info")
    else:
        flash(request, f"Order #{order_id} not found or already passive.", "warning")
    return RedirectResponse("/admin/orders", status_code=303)


@app.post("/admin/orders/{order_id}/restore")
def admin_order_restore(request: Request, order_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    updated = execute_query("UPDATE orders SET is_active = TRUE WHERE order_id = %s AND is_active = FALSE", (order_id,))
    if updated:
        flash(request, f"Order #{order_id} restored to active orders.", "success")
    else:
        flash(request, f"Order #{order_id} not found or already active.", "warning")
    return RedirectResponse("/admin/orders", status_code=303)


# --- Admin: Reviews Moderation ---
@app.get("/admin/reviews", response_class=HTMLResponse)
def admin_reviews(request: Request):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    reviews = fetch_all(
        """
        SELECT rev.*, r.name AS restaurant_name,
               m.first_name || ' ' || m.last_name AS customer_name, m.email AS customer_email
        FROM restaurant_review rev
        INNER JOIN restaurant r ON rev.restaurant_id = r.restaurant_id
        INNER JOIN customer c   ON rev.customer_id   = c.customer_id
        INNER JOIN member m     ON c.member_id       = m.member_id
        ORDER BY rev.is_active DESC, rev.date DESC
        """
    )
    return render(request, "admin/reviews.html", {"active_nav": "reviews", "reviews": reviews})


@app.post("/admin/reviews/{review_id}/delete")
def admin_review_delete(request: Request, review_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    updated = execute_query("UPDATE restaurant_review SET is_active = FALSE WHERE restaurant_review_id = %s AND is_active = TRUE", (review_id,))
    if updated:
        flash(request, f"Review #{review_id} archived as passive (hidden from public view, preserved in database).", "info")
    else:
        flash(request, f"Review #{review_id} not found or already passive.", "warning")
    return RedirectResponse("/admin/reviews", status_code=303)


@app.post("/admin/reviews/{review_id}/restore")
def admin_review_restore(request: Request, review_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    updated = execute_query("UPDATE restaurant_review SET is_active = TRUE WHERE restaurant_review_id = %s AND is_active = FALSE", (review_id,))
    if updated:
        flash(request, f"Review #{review_id} restored to public visibility.", "success")
    else:
        flash(request, f"Review #{review_id} not found or already active.", "warning")
    return RedirectResponse("/admin/reviews", status_code=303)


# --- Admin: Members & Restaurant Managers Management ---
@app.get("/admin/members", response_class=HTMLResponse)
def admin_members(request: Request):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    members = fetch_all(
        """
        SELECT
            m.member_id, m.email, m.first_name, m.middle_name, m.last_name, m.phone_number, m.is_banned, m.is_active,
            CASE
                WHEN a.admin_id IS NOT NULL THEN 'admin'
                WHEN rm.manager_id IS NOT NULL THEN 'manager'
                WHEN c.customer_id IS NOT NULL THEN 'customer'
                ELSE 'member'
            END AS role,
            r.name AS managed_restaurant,
            c.gender
        FROM member m
        LEFT JOIN admin a               ON m.member_id = a.member_id
        LEFT JOIN restaurant_manager rm ON m.member_id = rm.member_id
        LEFT JOIN restaurant r          ON rm.restaurant_id = r.restaurant_id
        LEFT JOIN customer c            ON m.member_id = c.member_id
        ORDER BY m.is_active DESC, m.member_id ASC
        """
    )
    restaurants = fetch_all("SELECT restaurant_id, name FROM restaurant WHERE is_active = TRUE ORDER BY name")
    return render(
        request,
        "admin/members.html",
        {"active_nav": "members", "members": members, "restaurants": restaurants},
    )


@app.post("/admin/members/create-manager")
def admin_create_manager(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    first_name: str = Form(...),
    last_name: str = Form(...),
    phone_number: str = Form(...),
    restaurant_id: int = Form(...),
):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    ip = _client_ip(request)
    reg_bucket = f"register:ip:{ip}"
    if _is_rate_limited(reg_bucket, AUTH_WINDOW_SECONDS):
        flash(request, "Too many registration attempts. Please wait 10 minutes and try again.", "error")
        return RedirectResponse("/register", status_code=303)
    _record_rate_hit(reg_bucket, AUTH_WINDOW_SECONDS)

    email_clean = email.strip().lower()
    phone_clean = phone_number.strip()
    fname = first_name.strip()
    lname = last_name.strip()
    if not fname or not lname:
        flash(request, "First name and last name are required.", "error")
        return RedirectResponse("/admin/members", status_code=303)
    if not is_valid_email(email_clean):
        flash(request, "Please enter a valid email address for the manager.", "error")
        return RedirectResponse("/admin/members", status_code=303)
    if not is_valid_phone(phone_clean):
        flash(request, "Phone number must contain digits only (10 to 15 digits).", "error")
        return RedirectResponse("/admin/members", status_code=303)
    if len(password) < 6 or len(password.encode("utf-8")) > 72:
        flash(request, "Password must be between 6 and 72 bytes long.", "error")
        return RedirectResponse("/admin/members", status_code=303)
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO member (email, first_name, last_name, password_hash, phone_number)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING member_id
                    """,
                    (email_clean, fname, lname, hash_password(password), phone_clean),
                )
                mid = cur.fetchone()["member_id"]
                cur.execute(
                    "INSERT INTO restaurant_manager (member_id, restaurant_id) VALUES (%s, %s)",
                    (mid, restaurant_id),
                )
        flash(request, f"Restaurant Manager '{email_clean}' created.", "success")
    except pg_errors.UniqueViolation:
        flash(request, "That email is already registered.", "error")
    except (pg_errors.ForeignKeyViolation, pg_errors.CheckViolation):
        flash(request, "Selected restaurant was not found or input violates constraints.", "error")
    return RedirectResponse("/admin/members", status_code=303)


@app.post("/admin/members/{member_id}/toggle-ban")
def admin_member_toggle_ban(request: Request, member_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    if member_id == user["member_id"]:
        flash(request, "You cannot ban your own active admin account.", "warning")
        return RedirectResponse("/admin/members", status_code=303)
    row = fetch_one(
        "UPDATE member SET is_banned = NOT is_banned WHERE member_id = %s RETURNING email, is_banned",
        (member_id,),
    )
    if row:
        state = "banned" if row["is_banned"] else "unbanned"
        flash(request, f"Member '{row['email']}' has been {state}.", "warning" if row["is_banned"] else "success")
    return RedirectResponse("/admin/members", status_code=303)


@app.post("/admin/members/{member_id}/delete")
def admin_member_delete(request: Request, member_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    if member_id == user["member_id"]:
        flash(request, "You cannot deactivate your own active admin account.", "warning")
        return RedirectResponse("/admin/members", status_code=303)
    updated = execute_query("UPDATE member SET is_active = FALSE WHERE member_id = %s AND is_active = TRUE", (member_id,))
    if updated:
        flash(request, f"Member #{member_id} archived as passive (sign-in blocked, all records preserved).", "info")
    else:
        flash(request, f"Member #{member_id} not found or already passive.", "warning")
    return RedirectResponse("/admin/members", status_code=303)


@app.post("/admin/members/{member_id}/restore")
def admin_member_restore(request: Request, member_id: int):
    user, blocked = require_admin(request)
    if blocked:
        return blocked
    updated = execute_query("UPDATE member SET is_active = TRUE WHERE member_id = %s AND is_active = FALSE", (member_id,))
    if updated:
        flash(request, f"Member #{member_id} restored to active status.", "success")
    else:
        flash(request, f"Member #{member_id} not found or already active.", "warning")
    return RedirectResponse("/admin/members", status_code=303)
