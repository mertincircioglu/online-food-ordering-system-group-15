import hashlib
import hmac

import bcrypt
from fastapi import Request
from db import fetch_one

_UNSET = object()


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            password_hash.encode("utf-8"),
        )
    except Exception:
        return False


def password_signature(password_hash: str) -> str:
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:16]


def invalidate_current_user(request: Request) -> None:
    if hasattr(request.state, "_current_user"):
        delattr(request.state, "_current_user")


def get_current_user(request: Request):
    cached = getattr(request.state, "_current_user", _UNSET)
    if cached is not _UNSET:
        return cached

    member_id = request.session.get("member_id")
    if not member_id:
        request.state._current_user = None
        return None
    row = fetch_one(
        """
        SELECT
            m.member_id,
            m.email,
            m.first_name,
            m.middle_name,
            m.last_name,
            m.phone_number,
            m.is_banned,
            m.is_active,
            m.password_hash,
            a.admin_id,
            rm.manager_id,
            rm.restaurant_id AS managed_restaurant_id,
            r.name           AS managed_restaurant_name,
            c.customer_id,
            c.gender,
            CASE
                WHEN a.admin_id IS NOT NULL THEN 'admin'
                WHEN rm.manager_id IS NOT NULL THEN 'manager'
                WHEN c.customer_id IS NOT NULL THEN 'customer'
                ELSE 'member'
            END AS role
        FROM member m
        LEFT JOIN admin a               ON m.member_id = a.member_id
        LEFT JOIN restaurant_manager rm ON m.member_id = rm.member_id
        LEFT JOIN restaurant r          ON rm.restaurant_id = r.restaurant_id
        LEFT JOIN customer c            ON m.member_id = c.member_id
        WHERE m.member_id = %s
        """,
        (member_id,),
    )
    if not row:
        request.state._current_user = None
        return None
    if row["is_banned"]:
        request.session.clear()
        request.state._current_user = None
        return None
    if not row["is_active"]:
        request.session.clear()
        request.state._current_user = None
        return None
    pwd_sig = request.session.get("pwd_sig")
    if pwd_sig is not None and not hmac.compare_digest(str(pwd_sig), password_signature(row["password_hash"])):
        request.session.clear()
        request.state._current_user = None
        return None
    row.pop("password_hash", None)
    parts = [row["first_name"], row["middle_name"], row["last_name"]]
    row["full_name"] = " ".join(p for p in parts if p)
    request.state._current_user = row
    return row


def flash(request: Request, message: str, category: str = "success"):
    flashes = request.session.get("_flashes", [])
    flashes.append({"message": message, "category": category})
    request.session["_flashes"] = flashes


def pop_flashes(request: Request):
    return request.session.pop("_flashes", [])
