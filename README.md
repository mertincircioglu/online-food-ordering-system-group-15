# BiteFlow — Online Food Ordering System (Group 15)


**Course:** CMPE341 — Database Design & Management (Atilim University, 2026–2027 Fall)
**Group:** Group 15  
**Topic:** Online Food Ordering System  

A fully Dockerized, 3-role web application backed by **PostgreSQL 16** and **FastAPI** implementing our **10-entity EER Diagram** mapped to **15 Normalized Relational Tables**, with bcrypt password authentication, strict role-based access control (RBAC), full CRUD (`INSERT`, `UPDATE`, `DELETE`) operations, coordinate-based delivery time estimation, Light/Dark mode, and complex SQL analytical queries.

---

## Live Deployment (AWS EC2 + Custom Domain)

- **Storefront (HTTPS):** https://biteflow.online
- **Login:** https://biteflow.online/login
- **Admin Panel:** https://biteflow.online/admin
- **Restaurant Manager Portal:** https://biteflow.online/manager
- **AWS EC2 Public IP (HTTP):** http://16.171.26.54

---

## Screenshots

![BiteFlow Storefront Hero](docs/screenshots/01-storefront-hero.png)

<table>
  <tr>
    <td width="50%">
      <strong>Featured Kitchens & Multi-Facet Filtering (Light Mode)</strong><br />
      <img src="docs/screenshots/02-restaurants-grid.png" alt="BiteFlow Featured Kitchens Grid" />
    </td>
    <td width="50%">
      <strong>Dark Mode Storefront & 16:9 Kitchen Covers</strong><br />
      <img src="docs/screenshots/03-dark-mode.png" alt="BiteFlow Dark Mode Restaurant Cards" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>Restaurant Menu, Discounts & Sticky Cart</strong><br />
      <img src="docs/screenshots/04-restaurant-menu.png" alt="BiteFlow Restaurant Menu Page" />
    </td>
    <td width="50%">
      <strong>Live Executed PostgreSQL SQL Inspector</strong><br />
      <img src="docs/screenshots/05-live-sql-inspector.png" alt="BiteFlow Live SQL Inspector" />
    </td>
  </tr>
</table>

---

## Quick Start (Local — Single Command)

Make sure [Docker](https://www.docker.com/) and Docker Compose are installed, then run:

```bash
git clone https://github.com/mertincircioglu/online-food-ordering-system-group-15.git
cd online-food-ordering-system-group-15
docker compose up
```

Once the local containers are running on your machine, the app is available on port `8000` (routes `/`, `/login`, `/admin`, `/manager`) — or visit https://biteflow.online directly to explore the live deployment without running Docker locally.

> PostgreSQL automatically executes [`db/init.sql`](db/init.sql) on first startup, creating all **15 normalized tables** with constraints and seeding at least 3+ realistic records in every table.

---

## Test Accounts (Roles & Credentials)

> Demo credentials are intentionally hidden from the public `/login` screen and kept here for reviewers and local testing.

All passwords are stored securely using **bcrypt** (cost factor 12). Sign in using the **Email** as username:

| Role | Email (Username) | Password | Permissions |
| :--- | :--- | :--- | :--- |
| **Admin** | `admin@biteflow.com` | `admin123` | System-wide CRUD on restaurants (address, cuisines, delivery types, working hours, optional cover photo uploads), products, orders, reviews moderation, members & restaurant managers (**Ban / Unban** separate from **Delete**), plus live SQL analytics (`7-table JOIN`, `GROUP BY + ORDER BY`, `Subquery`) and 15-table database health summary. |
| **Restaurant Manager** | `manager1@biteflow.com` | `manager123` | Dedicated Manager Portal for **Anatolia Grill House**: update restaurant details, cuisines, delivery types, cover photo (or revert to auto gradient), and 7-day working hours, Insert/Update/Delete own menu products & discounts, manage active **Incoming Orders** (Delivered/Cancelled orders automatically move to **Past Orders**), view customer reviews. |
| **Customer** | `customer1@atilim.edu.tr` | `customer123` | Search/filter restaurants by cuisine & delivery type, filter menus by category or active discounts, place orders (delivery or self pick-up), update/cancel own `Order Confirmed` orders (or cancel delayed orders >1 hour), submit/edit/delete 1:1 reviews on `Delivered` orders, update profile/password and manage saved delivery addresses & payment methods. Blocked (`403 Forbidden`) from `/admin/*` and `/manager/*`. |

Additional seeded accounts (across **8 Ankara kitchens** and **58 dishes**):
- Admins: `ops@biteflow.com`, `support@biteflow.com` (`admin123`)
- Restaurant Managers: `manager2@biteflow.com` (Napoli Woodfire Pizzeria), `manager3@biteflow.com` (Smash & Craft Burgers), `manager4@biteflow.com` (Sakura Sushi Bar), `manager5@biteflow.com` (Green Bowl Kitchen), `manager6@biteflow.com` (Bosphorus Seafood & Meze), `manager7@biteflow.com` (Spice Route Indian Kitchen), `manager8@biteflow.com` (Artisan Pide & Lahmacun Firini) (`manager123`)
- Customers: `ayse@atilim.edu.tr`, `can@atilim.edu.tr`, `zeynep@atilim.edu.tr` (`customer123`)

---

## Key Features & Security Highlights

- **8 Ankara Partner Kitchens & 58 Menu Items:** Rich local dataset across Turkish Kebab, Pide & Lahmacun, Woodfire Pizza, Smash Burgers, Sushi, Healthy Bowls, Seafood & Meze, and Indian Curry, with multi-tag cuisine & delivery-option filtering.
- **Custom Cover Photo Uploads & Auto Gradient Fallback:** Admins and Restaurant Managers can upload or replace custom `16:9` cover images (`JPEG`/`PNG`/`WebP`, up to 5 MB persisted on `/app/app/static/uploads`) — newly created restaurants without an uploaded cover automatically receive a cohesive gradient banner.
- **Live Executed PostgreSQL SQL Inspector:** Collapsible footer drawer on every storefront, manager, and admin page displaying the exact parameterized PostgreSQL queries executed during that request, bound parameters, row counts, timing (`ms`), and one-click SQL copy.
- **3-Layer Input Validation:** Strict digits-only phone numbers (`10–15` digits) and valid email format enforced across HTML5 frontend, FastAPI backend, and PostgreSQL regex `CHECK` constraints.
- **Authentication & Authorization:** `bcrypt` password hashing, signed `HttpOnly` session cookies (`SameSite=Lax`, `Secure` enabled in production via `COOKIE_SECURE=true`, 12-hour expiry), strict server-side RBAC (`403 Forbidden`), and Admin **Ban / Unban** support (`member.is_banned`).
- **Hardened Web & Database Layer:** Login brute-force rate limiting (10 attempts / 5 min per IP), HTTP security headers (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`), parameterized SQL queries everywhere, and localhost-only PostgreSQL port binding (`127.0.0.1:5432`).
- **Modern UX:** Responsive food-tech UI with persistent **Light / Dark Mode** toggle.

---

## Database Schema (15 Normalized Tables from 10-Entity EER Model)

1. **`member`** — Superclass holding email, name (`first_name`, `middle_name`, `last_name`), `password_hash`, `phone_number`, `is_banned`
2. **`admin`** — Disjoint subclass of `member`
3. **`customer`** — Disjoint subclass of `member` (`gender`)
4. **`restaurant_manager`** — Disjoint subclass of `member`, linked to `restaurant`
5. **`address`** — Full structured address (`province`, `district`, `subdistrict`, `neighborhood`, `street`, `floor`, `building_no`, `latitude`, `longitude`, `details`)
6. **`customer_address`** — M:N saved delivery addresses per customer
7. **`customer_payment_info`** — Multi-valued saved payment methods per customer
8. **`restaurant`** — Partner restaurants (1:1 `address_id`, `min_order_amount`; rating dynamically derived from `restaurant_review`)
9. **`restaurant_working_hours`** — Weekly schedule (`day`, `opening_time`, `closing_time`)
10. **`restaurant_delivery_type`** — Supported delivery options (`Platform_carrier`, `Restaurant_carrier`, `Pick_up`)
11. **`restaurant_cuisine`** — Multi-valued cuisine tags per restaurant
12. **`product`** — Menu items (`category`, `price`, `is_available`, `discount_available`, `discount_percentage`)
13. **`orders`** — Customer orders (optional `delivery_address_id` for `Pick_up`, `delivery_type`, `payment_method`, `order_status`, `estimated_delivery_time`, `total_price`)
14. **`order_items`** — Composite PK `(order_id, product_id)` with snapshot `unit_price` and `quantity`
15. **`restaurant_review`** — 1:1 verified review per order (`order_id UNIQUE`, `rating` 1–5, optional `comment`)

SQL & Design files:
- Schema & Seed Data: [`db/init.sql`](db/init.sql)
- Required Complex SQL Queries: [`db/queries.sql`](db/queries.sql) (also executed live in `/admin`)
- Logical Schema DBML Source: [`docs/er-diagram.dbml`](docs/er-diagram.dbml)

---

## Cloud Deployment (AWS EC2 Ubuntu + Caddy HTTPS)

Deployed on an AWS EC2 (`eu-north-1`, Ubuntu) Linux instance behind **Caddy** for automatic Let's Encrypt HTTPS on `https://biteflow.online` while also serving `http://16.171.26.54`:

```bash
git clone https://github.com/mertincircioglu/online-food-ordering-system-group-15.git
cd online-food-ordering-system-group-15
printf "SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\n" "$(openssl rand -hex 32)" "$(openssl rand -hex 16)" > .env
sudo docker compose up -d --build
```

---

## Resetting the Database Volume

```bash
docker compose down -v
docker compose up --build
```
