# app.py
#!/usr/bin/env python3
#!/usr/bin/env python3
"""
app.py - Prime Events (working example)

Single-file Flask app with:
 - single app instance and config
 - CSRF protection via Flask-WTF
 - simple SQLite DB initialization and product seed
 - product listing and product detail pages
 - cart, checkout, and quotation endpoints
 - minimal order creation skeleton and helpers

Install dependencies:
pip install Flask Flask-WTF Flask-Mail stripe
Run:
python app.py
"""
import os
import json
import sqlite3
from decimal import Decimal
import logging

from flask import (
    Flask, g, render_template, request, jsonify, abort, url_for,
    flash, redirect, session
)
from flask_mail import Mail, Message
import stripe

# CSRF (Flask-WTF)
from flask_wtf import CSRFProtect
from flask_wtf.csrf import generate_csrf, validate_csrf
from wtforms import ValidationError
from flask_wtf import FlaskForm
from wtforms import StringField, SubmitField
from wtforms.validators import DataRequired, Optional

# ---------- App creation and configuration ----------
app = Flask(__name__)

# IMPORTANT: set a secure secret key in production (use env var)
app.config['SECRET_KEY'] = os.getenv('FLASK_SECRET', 'dev-secret')

# Mail config (from env)
app.config.update(
    MAIL_SERVER=os.getenv("MAIL_SERVER", ""),
    MAIL_PORT=int(os.getenv("MAIL_PORT", "587") or 587),
    MAIL_USE_TLS=os.getenv("MAIL_USE_TLS", "true").lower() in ("1", "true", "yes"),
    MAIL_USERNAME=os.getenv("MAIL_USERNAME", ""),
    MAIL_PASSWORD=os.getenv("MAIL_PASSWORD", ""),
    MAIL_DEFAULT_SENDER=(os.getenv("MAIL_SENDER_NAME", "Prime Events"), os.getenv("MAIL_SENDER_EMAIL", "no-reply@example.com"))
)

# development-friendly session cookie settings (remove/adjust for production)
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = False

# Other config values (read from env)
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_PUBLISHABLE_KEY = os.getenv("STRIPE_PUBLISHABLE_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

# Initialize logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize CSRF protection and inject token into templates
csrf = CSRFProtect(app)


class QuoteMetaForm(FlaskForm):
    """
    Minimal FlaskForm used to provide CSRF token and validate client contact info.
    - client_name is required
    - at least one of client_email or client_phone is required (enforced in validate)
    """
    client_name = StringField('Client name', validators=[DataRequired(message="Please enter your name")])
    client_email = StringField('Client email', validators=[Optional()])
    client_phone = StringField('Client phone', validators=[Optional()])
    submit = SubmitField('Get Quote')

    # Keep signature compatible with WTForms / Flask-WTF
    def validate(self, extra_validators=None):
        rv = super().validate(extra_validators=extra_validators)
        if not rv:
            return False

        email = (self.client_email.data or "").strip()
        phone = (self.client_phone.data or "").strip()
        if not email and not phone:
            # attach error so template can display it
            self.client_email.errors.append("Provide an email or phone number so we can save the quotation.")
            return False

        return True


@app.context_processor
def inject_csrf_token():
    # return a callable so templates can use {{ csrf_token() }}
    return dict(csrf_token=generate_csrf)


# Initialize Flask-Mail
mail = Mail(app)

# Initialize Stripe if configured
if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

# ---------- Paths and DB ----------
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.getenv("SQLITE_DB", os.path.join(BASE_DIR, "prime_events.db"))

# ---------- DB helpers ----------
def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES)
        db.row_factory = sqlite3.Row
        g._database = db
    return db

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()

def init_db():
    """Create tables if they don't exist."""
    db = get_db()
    cur = db.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS products (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      category TEXT,
      title TEXT,
      price NUMERIC,
      unit TEXT,
      image TEXT,
      excerpt TEXT,
      description TEXT,
      bulk_min_quantity INTEGER,
      bulk_discount_price NUMERIC,
      stock INTEGER
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS orders (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      buyer_name TEXT NOT NULL,
      buyer_email TEXT,
      buyer_phone TEXT,
      event_date TEXT,
      event_type TEXT,
      guest_count INTEGER,
      location TEXT,
      notes TEXT,
      grand_total NUMERIC DEFAULT 0,
      payment_status TEXT DEFAULT 'pending',
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS order_items (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      order_id INTEGER NOT NULL,
      product_id INTEGER NOT NULL,
      quantity INTEGER NOT NULL,
      unit_price NUMERIC,
      total_price NUMERIC,
      FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS carts (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      user_id INTEGER,
      session_id TEXT,
      payload TEXT NOT NULL,
      updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS quotations (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      client_name TEXT,
      client_email TEXT,
      client_phone TEXT,
      grand_total NUMERIC DEFAULT 0,
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS quotation_items (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      quotation_id INTEGER,
      product_id INTEGER,
      quantity INTEGER,
      unit_price NUMERIC,
      total_price NUMERIC,
      FOREIGN KEY(quotation_id) REFERENCES quotations(id) ON DELETE CASCADE
    );
    """)

    db.commit()

# Initialize DB and seed products if empty
with app.app_context():
    init_db()

# ---------- Product seed ----------
PRODUCTS_SEED = [
    ("catering","Catering Excellence",20000,"per event","catering1.jpeg",
     "Delicious menus tailored to every occasion.",
     "Customized catering services for weddings, corporate events and private parties", None, None, 10),

    ("tents","Small Tent (30–50 guests)",5000,"per tent","tent1.jpeg",
     "Perfect for intimate gatherings.","Compact tent suitable for small family events",3,4500,5),

    ("tents","Large Tent (100–300 guests)",15000,"per tent","tent3.jpeg",
     "Spacious and elegant.","Large tent ideal for weddings and corporate functions",2,14000,2),

    ("chairs","Plastic Chair",50,"per chair","chair1.jpeg",
     "Affordable and practical.","Durable plastic chairs",100,40,500),

    ("chairs","Banquet Chair",150,"per chair","chairv.jpeg",
     "Elegant seating for formal occasions.","Padded banquet chairs",50,120,200),

    ("chairs","VIP Chair",300,"per chair","chairvip.jpeg",
     "Premium seating for distinguished guests.","Luxurious VIP chairs",20,250,50),

    ("public_address","Public Address Systems",8000,"per event","public1.jpeg",
     "Clear sound for speeches and music.","Professional PA systems", None, None, 10)
]

def seed_products():
    db = get_db()
    cur = db.cursor()
    inserted = 0
    for row in PRODUCTS_SEED:
        category, title, price, unit, image, excerpt, description, bulk_min, bulk_price, stock = row
        cur.execute("SELECT id FROM products WHERE title = ? LIMIT 1", (title,))
        if cur.fetchone():
            continue
        cur.execute("""
            INSERT INTO products (category, title, price, unit, image, excerpt, description, bulk_min_quantity, bulk_discount_price, stock)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (category, title, price, unit, image, excerpt, description, bulk_min, bulk_price, stock))
        inserted += 1
    db.commit()
    return inserted

with app.app_context():
    cur = get_db().cursor()
    cur.execute("SELECT COUNT(*) as c FROM products")
    if cur.fetchone()["c"] == 0:
        n = seed_products()
        logger.info("Seeded %d products", n)

# ---------- Basic helpers ----------
def fetch_all_products(category=None, q=None):
    db = get_db()
    cur = db.cursor()
    sql = "SELECT * FROM products"
    params = []
    where = []
    if category and category.lower() not in ('all', ''):
        where.append("category = ?")
        params.append(category)
    if q:
        where.append("(title LIKE ? OR excerpt LIKE ? OR description LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, like])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC"
    cur.execute(sql, params)
    return [dict(r) for r in cur.fetchall()]

def fetch_product_by_id(product_id):
    db = get_db()
    cur = db.cursor()
    cur.execute("SELECT * FROM products WHERE id = ?", (product_id,))
    r = cur.fetchone()
    return dict(r) if r else None

# compatibility wrapper used by verify_and_resolve_items
def get_product_by_id(product_id):
    return fetch_product_by_id(product_id)

# ---------- Server-side cart persistence ----------
def save_server_cart(session_id=None, user_id=None, payload=None):
    db = get_db()
    cur = db.cursor()
    data = json.dumps(payload or [])
    if user_id:
        cur.execute("SELECT id FROM carts WHERE user_id = ? LIMIT 1", (user_id,))
        row = cur.fetchone()
        if row:
            cur.execute("UPDATE carts SET payload = ? WHERE id = ?", (data, row["id"]))
        else:
            cur.execute("INSERT INTO carts (user_id, payload) VALUES (?, ?)", (user_id, data))
    else:
        cur.execute("SELECT id FROM carts WHERE session_id = ? LIMIT 1", (session_id,))
        row = cur.fetchone()
        if row:
            cur.execute("UPDATE carts SET payload = ? WHERE id = ?", (data, row["id"]))
        else:
            cur.execute("INSERT INTO carts (session_id, payload) VALUES (?, ?)", (session_id, data))
    db.commit()

def load_server_cart(session_id=None, user_id=None):
    db = get_db()
    cur = db.cursor()
    if user_id:
        cur.execute("SELECT payload FROM carts WHERE user_id = ? LIMIT 1", (user_id,))
    else:
        cur.execute("SELECT payload FROM carts WHERE session_id = ? LIMIT 1", (session_id,))
    row = cur.fetchone()
    if not row:
        return []
    try:
        return json.loads(row["payload"] or "[]")
    except Exception:
        return []

# ---------- Routes ----------
@app.route("/")
def index():
    products = fetch_all_products()
    featured = [p for p in products[:4] if isinstance(p, dict) and p.get('id')]
    return render_template("index.html", featured=featured)

@app.route("/shop")
def shop():
    cat = request.args.get("category")
    q = request.args.get("q")
    products = fetch_all_products(category=cat, q=q)
    all_products = fetch_all_products()
    cats = sorted({p["category"] for p in all_products if p.get("category")})
    categories = ["all"] + cats
    active_category = cat or "all"
    return render_template("shop.html", products=products, categories=categories, active_category=active_category)

@app.route("/product/<int:product_id>")
def product_detail(product_id):
    p = fetch_product_by_id(product_id)
    if not p:
        abort(404)
    return render_template("product_detail.html", product=p)

@app.route("/cart")
def cart():
    return render_template("cart.html")

@app.route('/cart/count')
def cart_count():
    cart = session.get('cart', {})
    if isinstance(cart, dict):
        count = sum(int(v) for v in cart.values())
    elif isinstance(cart, list):
        count = sum(int(it.get('quantity', 0) or 0) for it in cart if isinstance(it, dict))
    else:
        count = 0
    return jsonify({"count": count})

@app.route('/cart/add', methods=['POST'])
def cart_add():
    token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
    if token:
        try:
            validate_csrf(token)
        except ValidationError:
            return jsonify({'success': False, 'message': 'Invalid CSRF token'}), 400

    data = request.get_json(silent=True) or request.form.to_dict() or {}
    product_id = data.get('product_id')
    if product_id is None:
        return jsonify({'success': False, 'message': 'Missing product_id'}), 400

    try:
        pid = int(str(product_id).strip())
    except Exception:
        return jsonify({'success': False, 'message': 'Invalid product_id'}), 400

    try:
        quantity = int(data.get('quantity', 1) or 1)
    except (ValueError, TypeError):
        quantity = 1
    if quantity <= 0:
        quantity = 1

    prod = fetch_product_by_id(pid)
    if not prod:
        return jsonify({'success': False, 'message': 'Product not found'}), 404

    cart = session.get('cart', {})
    if not isinstance(cart, dict):
        cart = {}

    key = str(pid)
    cart[key] = int(cart.get(key, 0)) + quantity
    session['cart'] = cart

    count = sum(int(v) for v in cart.values())
    return jsonify({'success': True, 'count': count, 'cart': cart, 'message': 'Added to cart'})

@app.route("/api/cart/save", methods=["POST"])
def api_cart_save():
    data = request.get_json(silent=True) or {}
    raw = data.get("items", [])

    normalized = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                pid = str(int(str(k).strip()))
                qty = int(v)
            except Exception:
                continue
            if qty <= 0:
                continue
            normalized[pid] = normalized.get(pid, 0) + qty
    elif isinstance(raw, list):
        for it in raw:
            if not isinstance(it, dict):
                continue
            pid_raw = it.get("product_id") or it.get("id")
            if pid_raw is None:
                continue
            try:
                pid = str(int(str(pid_raw).strip()))
                qty = int(it.get("quantity") or it.get("qty") or 0)
            except Exception:
                continue
            if qty <= 0:
                continue
            normalized[pid] = normalized.get(pid, 0) + qty

    session['cart'] = normalized
    try:
        save_server_cart(session_id=request.cookies.get("session"), user_id=None, payload=[{"product_id":k,"quantity":v} for k,v in normalized.items()])
    except Exception:
        logger.exception("Failed to save server cart")

    return jsonify({"success": True, "cart": normalized})

@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    if request.method == "GET":
        cart = session.get("cart", {}) or {}
        items = []
        if isinstance(cart, dict):
            for pid_str, qty in cart.items():
                try:
                    pid = int(pid_str)
                    qty_i = int(qty)
                except Exception:
                    continue
                p = fetch_product_by_id(pid)
                if not p:
                    continue
                unit_price = float(p.get("price") or 0)
                total = float((Decimal(str(unit_price)) * Decimal(qty_i)).quantize(Decimal("0.01")))
                items.append({
                    "product_id": pid,
                    "title": p.get("title"),
                    "unit_price": unit_price,
                    "quantity": qty_i,
                    "total": total
                })
        elif isinstance(cart, list):
            for it in cart:
                if not isinstance(it, dict):
                    continue
                try:
                    pid = int(it.get("product_id") or it.get("id"))
                    qty_i = int(it.get("quantity") or it.get("qty") or 0)
                except Exception:
                    continue
                p = fetch_product_by_id(pid)
                if not p:
                    continue
                unit_price = float(it.get("unit_price") or p.get("price") or 0)
                total = float((Decimal(str(unit_price)) * Decimal(qty_i)).quantize(Decimal("0.01")))
                items.append({
                    "product_id": pid,
                    "title": it.get("title") or p.get("title"),
                    "unit_price": unit_price,
                    "quantity": qty_i,
                    "total": total
                })
        grand_total = sum(i["total"] for i in items)
        return render_template("checkout.html", items=items, grand_total=grand_total)

    token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
    if token:
        try:
            validate_csrf(token)
        except ValidationError:
            return jsonify({"success": False, "error": "invalid_csrf", "message": "Invalid CSRF token"}), 400

    data = request.get_json(silent=True) or request.form.to_dict() or {}
    customer = (data.get("customer_name") or "").strip()
    contact_email = (data.get("contact_email") or "").strip()
    contact_phone = (data.get("contact_phone") or "").strip()
    event_date = data.get("event_date")
    event_type = data.get("event_type")
    try:
        guest_count = int(data.get("guest_count") or 0)
    except Exception:
        guest_count = 0
    location = data.get("location", "")
    notes = data.get("notes", "")

    raw_items = data.get("items", None)

    def _items_from_session():
        s = session.get("cart", {}) or {}
        out = []
        if isinstance(s, dict):
            for k, v in s.items():
                try:
                    pid = int(k)
                    qty = int(v)
                except Exception:
                    continue
                out.append({"product_id": pid, "quantity": qty})
        elif isinstance(s, list):
            for it in s:
                if not isinstance(it, dict):
                    continue
                try:
                    pid = int(it.get("product_id") or it.get("id"))
                    qty = int(it.get("quantity") or it.get("qty") or 0)
                except Exception:
                    continue
                out.append({"product_id": pid, "quantity": qty})
        return out

    def _normalize_client_items(raw):
        if raw is None:
            return []
        normalized = []
        if isinstance(raw, dict) and not isinstance(raw, list):
            for k, v in raw.items():
                try:
                    pid = int(str(k).strip())
                    qty = int(v)
                except Exception:
                    continue
                if qty <= 0:
                    continue
                normalized.append({"product_id": pid, "quantity": qty})
            return normalized
        if isinstance(raw, list):
            for it in raw:
                if not isinstance(it, dict):
                    continue
                pid_raw = it.get("product_id") if it.get("product_id") is not None else it.get("id")
                if pid_raw is None:
                    continue
                pid_str = str(pid_raw).strip()
                if pid_str.lower() == "null" or pid_str == "":
                    continue
                try:
                    pid = int(pid_str)
                except Exception:
                    continue
                try:
                    qty = int(it.get("quantity") or it.get("qty") or 0)
                except Exception:
                    qty = 0
                if qty <= 0:
                    continue
                normalized.append({"product_id": pid, "quantity": qty})
            return normalized
        return []

    client_items = _normalize_client_items(raw_items) if raw_items is not None else []
    if not client_items:
        client_items = _items_from_session()

    if not client_items:
        return jsonify({"success": False, "error": "empty_cart", "message": "Your cart is empty or contains invalid items"}), 400

    if not customer or not (contact_email or contact_phone):
        return jsonify({"success": False, "error": "missing_contact", "message": "Please provide your name and either email or phone"}), 400

    ok, resolved_or_error, grand = verify_and_resolve_items(client_items)
    if not ok:
        return jsonify({"success": False, "error": resolved_or_error}), 400

    order_id, create_err = create_order_transaction(
        customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, client_items
    )
    if not order_id:
        return jsonify({"success": False, "error": create_err}), 400

    session.pop("cart", None)
    return jsonify({"success": True, "order_id": order_id})

def create_order_transaction(customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, items):
    db = get_db()
    cur = db.cursor()
    try:
        ok, resolved_or_error, grand = verify_and_resolve_items(items)
        if not ok:
            return None, resolved_or_error
        cur.execute("""
            INSERT INTO orders (buyer_name, buyer_email, buyer_phone, event_date, event_type, guest_count, location, notes, grand_total, payment_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, grand, "pending"))
        oid = cur.lastrowid
        for it in resolved_or_error:
            cur.execute("""
                INSERT INTO order_items (order_id, product_id, quantity, unit_price, total_price)
                VALUES (?, ?, ?, ?, ?)
            """, (oid, it["product_id"], it["quantity"], it["unit_price"], it["total_price"]))
        db.commit()
        return oid, resolved_or_error
    except Exception:
        db.rollback()
        logger.exception("create_order_transaction failed")
        return None, "internal_error"

def verify_and_resolve_items(items):
    resolved = []
    from decimal import Decimal, ROUND_HALF_UP

    if not isinstance(items, (list, tuple)):
        return False, "invalid_items_payload", None

    grand = Decimal("0.00")

    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            return False, f"invalid_item_at_index_{idx}", None
        raw_pid = it.get("product_id")
        if raw_pid is None:
            return False, f"invalid_product_id_at_index_{idx}: null", None
        pid_str = str(raw_pid).strip()
        if pid_str == "" or pid_str.lower() == "null":
            return False, f"invalid_product_id_at_index_{idx}: '{raw_pid}'", None
        try:
            pid = int(pid_str)
        except (ValueError, TypeError):
            return False, f"invalid_product_id_at_index_{idx}: '{pid_str}'", None

        product = get_product_by_id(pid)
        if not product:
            return False, f"product_not_found_{pid}", None

        try:
            qty = int(it.get("quantity", 0) or 0)
        except (ValueError, TypeError):
            return False, f"invalid_quantity_at_index_{idx}", None
        if qty <= 0:
            return False, f"invalid_quantity_at_index_{idx}: {qty}", None

        try:
            unit_price = Decimal(str(it.get("unit_price"))) if it.get("unit_price") is not None else None
            if unit_price is None or unit_price < 0:
                unit_price = Decimal(str(product.get("price", 0)))
        except Exception:
            unit_price = Decimal(str(product.get("price", 0)))

        line_total = (unit_price * Decimal(qty)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        grand += line_total

        resolved.append({
            "product_id": pid,
            "title": product.get("title") or str(product.get("id")),
            "unit_price": float(unit_price),
            "quantity": qty,
            "total_price": float(line_total)
        })

    grand_total = float(grand.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return True, resolved, grand_total

# ---------- Quote form and result (GET shows form, POST saves quotation) ----------
@app.route("/quote", methods=["GET", "POST"])
def quote():
    products = fetch_all_products()
    form = QuoteMetaForm()

    # GET: render form (form provides CSRF token via hidden_tag)
    if request.method == "GET":
        return render_template("quote_form.html", products=products, form=form)

    # POST: validate CSRF and client fields via FlaskForm
    if not form.validate_on_submit():
        flash("Please fix the errors below and resubmit the form.", "danger")
        return render_template("quote_form.html", products=products, form=form), 400

    data = request.form  # ImmutableMultiDict
    selections = []
    grand_total = 0.0
    items_for_db = []

    for p in products:
        try:
            qty = int(data.get(f"quantity_{p['id']}", 0) or 0)
        except (ValueError, TypeError):
            qty = 0
        if qty > 0:
            unit_price = float(p.get("price") or 0)
            total = unit_price * qty
            selections.append({
                "product_id": p["id"],
                "title": p["title"],
                "quantity": qty,
                "unit": p.get("unit"),
                "unit_price": unit_price,
                "total": total
            })
            items_for_db.append({
                "product_id": p["id"],
                "quantity": qty,
                "unit_price": unit_price,
                "total_price": total
            })
            grand_total += total

    client_name = (form.client_name.data or "").strip()
    client_email = (form.client_email.data or "").strip()
    client_phone = (form.client_phone.data or "").strip()
    quotation_id = None

    if selections and client_name and (client_email or client_phone):
        db = get_db()
        cur = db.cursor()
        cur.execute(
            "INSERT INTO quotations (client_name, client_email, client_phone, grand_total) VALUES (?, ?, ?, ?)",
            (client_name, client_email, client_phone, grand_total)
        )
        qid = cur.lastrowid
        for it in items_for_db:
            cur.execute(
                "INSERT INTO quotation_items (quotation_id, product_id, quantity, unit_price, total_price) VALUES (?, ?, ?, ?, ?)",
                (qid, it["product_id"], it["quantity"], it["unit_price"], it["total_price"])
            )
        db.commit()
        quotation_id = qid

    return render_template("quote_result.html", selections=selections, grand_total=grand_total, quotation_id=quotation_id)

@app.route("/about")
def about():
    return render_template("about.html")

@app.route("/terms")
def terms():
    return render_template("terms.html")

@app.route("/privacy")
def privacy():
    return render_template("privacy.html")

from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField, SubmitField
from wtforms.validators import DataRequired, Email, Length

class ContactForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(min=2)])
    email = StringField("Email", validators=[DataRequired(), Email()])
    message = TextAreaField("Message", validators=[DataRequired(), Length(min=10)])
    submit = SubmitField("Send")

@app.route("/contact", methods=["GET", "POST"])
def contact():
    form = ContactForm()                 # ALWAYS create the form
    if request.method == "GET":
        # ensure CSRF token is generated (optional; Flask-WTF will generate on form.hidden_tag())
        generate_csrf()
        return render_template("contact.html", form=form)

    # POST: validate form (includes CSRF via form.hidden_tag())
    if not form.validate_on_submit():
        # re-render with the form (so template has 'form' and shows errors)
        flash("Please fix the errors below and resubmit the form.", "danger")
        return render_template("contact.html", form=form), 400

    # form validated: process submission
    name = form.name.data.strip()
    email = form.email.data.strip()
    message = form.message.data.strip()

    try:
        msg = Message(subject=f"Contact from {name}", recipients=[app.config['MAIL_DEFAULT_SENDER'][1]])
        msg.body = f"From: {name} <{email}>\n\n{message}"
        mail.send(msg)
    except Exception:
        logger.exception("Failed to send contact email")
        flash("Thanks — your message was received. (Email sending failed.)", "success")
        return render_template("contact.html", form=form), 200

    flash("Thanks — your message was sent. We'll contact you shortly.", "success")
    return render_template("contact.html", form=form), 200


# Add near your other routes in app.py
# Add this route to your existing app.py (paste near your other routes).
# This version does NOT use a Blueprint and integrates with the DB/tables already in your file.
from flask import abort, current_app

@app.route("/order/<int:product_id>", methods=["GET", "POST"])
def order(product_id):
    """
    Render order page (GET) and create a simple order (POST).
    Accepts JSON (AJAX) or form-encoded POSTs.
    Returns JSON on POST.
    """
    # fetch product using existing helper in your app
    product = fetch_product_by_id(product_id)
    if not product:
        abort(404)

    # GET -> render page
    if request.method == "GET":
        # pass static_image_folder if you use it in templates
        return render_template("order.html", product=product, static_image_folder=app.config.get("STATIC_IMAGE_FOLDER", "images"))

    # POST -> create order
    data = request.get_json(silent=True) or request.form.to_dict() or {}

    # Honeypot: silently accept bot submissions
    if (data.get("website") or request.form.get("website")):
        return jsonify({"success": True, "message": "Thanks — your message was received."}), 200

    # CSRF: accept header X-CSRFToken or form field csrf_token
    token = request.headers.get("X-CSRFToken") or data.get("csrf_token") or request.form.get("csrf_token")
    if token:
        try:
            validate_csrf(token)
        except Exception:
            return jsonify({"success": False, "message": "Invalid CSRF token"}), 400

    # Required fields (accept from JSON or form)
    buyer_name = (data.get("buyer_name") or request.form.get("buyer_name") or "").strip()
    buyer_phone = (data.get("buyer_phone") or request.form.get("buyer_phone") or "").strip()
    buyer_email = (data.get("buyer_email") or request.form.get("buyer_email") or "").strip()
    try:
        quantity = int(data.get("quantity") or request.form.get("quantity") or 1)
    except Exception:
        quantity = 1
    address = (data.get("address") or request.form.get("address") or "").strip()
    notes = (data.get("notes") or request.form.get("notes") or "").strip()

    if not buyer_name or not buyer_phone or quantity <= 0:
        return jsonify({"success": False, "message": "Name, phone and a valid quantity are required."}), 400

    # compute totals using product price
    try:
        unit_price = float(product.get("price") or 0)
    except Exception:
        unit_price = 0.0
    total_price = round(unit_price * quantity, 2)

    # persist order and order_items
    db = get_db()
    cur = db.cursor()
    try:
        cur.execute("""
            INSERT INTO orders (buyer_name, buyer_email, buyer_phone, address, notes, grand_total, payment_status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (buyer_name, buyer_email, buyer_phone, address, notes, total_price, "pending"))
        order_id = cur.lastrowid

        cur.execute("""
            INSERT INTO order_items (order_id, product_id, quantity, unit_price, total_price)
            VALUES (?, ?, ?, ?, ?)
        """, (order_id, product_id, quantity, unit_price, total_price))

        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to create order")
        return jsonify({"success": False, "message": "Could not create order."}), 500

    # optional: notify admin (non-blocking)
    try:
        # app.config['MAIL_DEFAULT_SENDER'] is a tuple (name, email) in your config
        admin_sender = app.config.get("MAIL_DEFAULT_SENDER")
        recipients = []
        if isinstance(admin_sender, (list, tuple)) and len(admin_sender) >= 2:
            recipients = [admin_sender[1]]
        elif isinstance(admin_sender, str) and admin_sender:
            recipients = [admin_sender]

        if recipients and mail:
            msg = Message(subject=f"New order #{order_id} - {product.get('title')}",
                          recipients=recipients)
            msg.body = (
                f"Order #{order_id}\n"
                f"Product: {product.get('title')}\n"
                f"Quantity: {quantity}\n"
                f"Unit price: KES {unit_price}\n"
                f"Total: KES {total_price}\n\n"
                f"Buyer: {buyer_name}\n"
                f"Phone: {buyer_phone}\n"
                f"Email: {buyer_email}\n"
                f"Address: {address}\n\n"
                f"Notes:\n{notes}"
            )
            # send but don't fail the request if mail fails
            try:
                mail.send(msg)
            except Exception:
                logger.exception("Failed to send order notification email")
    except Exception:
        logger.exception("Order notification step failed")

    return jsonify({"success": True, "order_id": order_id}), 200


# ---------- Run server ----------
if __name__ == "__main__":
    app.run(debug=True)


# """
# app.py - Prime Events (consolidated, working example)

# Single-file Flask app with:
#  - single app instance and config
#  - CSRF protection via Flask-WTF
#  - simple SQLite DB initialization and product seed
#  - product listing and product detail pages
#  - AJAX add-to-cart endpoint with CSRF validation and cart count
#  - server-side cart persistence endpoint
#  - minimal order creation skeleton and helpers

# Notes:
#  - Set environment variables for production: FLASK_SECRET, MAIL_*, STRIPE_*
#  - Install dependencies: Flask, Flask-WTF, Flask-Mail, stripe (optional)
# """
# import os
# import json
# import sqlite3
# from decimal import Decimal
# from functools import wraps
# from secrets import token_urlsafe
# import logging

# from flask import (
#     Flask, g, render_template, request, jsonify, abort, url_for,
#     flash, redirect, Response, session, current_app
# )
# from flask_mail import Mail, Message
# import stripe

# # CSRF (Flask-WTF)
# from flask_wtf import CSRFProtect
# from flask_wtf.csrf import generate_csrf, validate_csrf
# from wtforms import ValidationError
# from flask_wtf import FlaskForm
# from wtforms import StringField, SubmitField
# from wtforms.validators import Optional


# # ---------- App creation and configuration ----------
# app = Flask(__name__)

# # IMPORTANT: set a secure secret key in production (use env var)
# app.config['SECRET_KEY'] = os.getenv('FLASK_SECRET', 'dev-secret')

# # Mail config (from env)
# app.config.update(
#     MAIL_SERVER=os.getenv("MAIL_SERVER", ""),
#     MAIL_PORT=int(os.getenv("MAIL_PORT", "587") or 587),
#     MAIL_USE_TLS=os.getenv("MAIL_USE_TLS", "true").lower() in ("1", "true", "yes"),
#     MAIL_USERNAME=os.getenv("MAIL_USERNAME", ""),
#     MAIL_PASSWORD=os.getenv("MAIL_PASSWORD", ""),
#     MAIL_DEFAULT_SENDER=(os.getenv("MAIL_SENDER_NAME", "Prime Events"), os.getenv("MAIL_SENDER_EMAIL", "no-reply@example.com"))
# )

# # Other config values (read from env)
# STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
# STRIPE_PUBLISHABLE_KEY = os.getenv("STRIPE_PUBLISHABLE_KEY", "")
# STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

# ADMIN_USER = os.getenv("ADMIN_USER", "admin")
# ADMIN_PASS = os.getenv("ADMIN_PASS", "changeme")

# # Initialize logging
# logging.basicConfig(level=logging.INFO)
# logger = logging.getLogger(__name__)

# # Initialize CSRF protection and inject token into templates
# csrf = CSRFProtect(app)


# class QuoteMetaForm(FlaskForm):
#     client_name = StringField('Client name', validators=[Optional()])
#     client_email = StringField('Client email', validators=[Optional()])
#     client_phone = StringField('Client phone', validators=[Optional()])
#     submit = SubmitField('Get Quote')


# @app.context_processor
# def inject_csrf_token():
#     # return a callable so templates can use {{ csrf_token() }}
#     return dict(csrf_token=generate_csrf)


# # Initialize Flask-Mail
# mail = Mail(app)

# # Initialize Stripe if configured
# if STRIPE_SECRET_KEY:
#     stripe.api_key = STRIPE_SECRET_KEY

# # ---------- Paths and DB ----------
# BASE_DIR = os.path.abspath(os.path.dirname(__file__))
# DB_PATH = os.getenv("SQLITE_DB", os.path.join(BASE_DIR, "prime_events.db"))

# # ---------- DB helpers ----------
# def get_db():
#     db = getattr(g, "_database", None)
#     if db is None:
#         db = sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES)
#         db.row_factory = sqlite3.Row
#         g._database = db
#     return db

# @app.teardown_appcontext
# def close_connection(exception):
#     db = getattr(g, "_database", None)
#     if db is not None:
#         db.close()

# def init_db():
#     """Create tables if they don't exist."""
#     db = get_db()
#     cur = db.cursor()

#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS products (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       category TEXT,
#       title TEXT,
#       price NUMERIC,
#       unit TEXT,
#       image TEXT,
#       excerpt TEXT,
#       description TEXT,
#       bulk_min_quantity INTEGER,
#       bulk_discount_price NUMERIC,
#       stock INTEGER
#     );
#     """)

#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS orders (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       buyer_name TEXT NOT NULL,
#       buyer_email TEXT,
#       buyer_phone TEXT,
#       event_date TEXT,
#       event_type TEXT,
#       guest_count INTEGER,
#       location TEXT,
#       notes TEXT,
#       grand_total NUMERIC DEFAULT 0,
#       payment_status TEXT DEFAULT 'pending',
#       created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
#       updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
#     );
#     """)

#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS order_items (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       order_id INTEGER NOT NULL,
#       product_id INTEGER NOT NULL,
#       quantity INTEGER NOT NULL,
#       unit_price NUMERIC,
#       total_price NUMERIC,
#       FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
#     );
#     """)

#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS carts (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       user_id INTEGER,
#       session_id TEXT,
#       payload TEXT NOT NULL,
#       updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
#     );
#     """)

#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS quotations (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       client_name TEXT,
#       client_email TEXT,
#       client_phone TEXT,
#       grand_total NUMERIC DEFAULT 0,
#       created_at DATETIME DEFAULT CURRENT_TIMESTAMP
#     );
#     """)
#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS quotation_items (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       quotation_id INTEGER,
#       product_id INTEGER,
#       quantity INTEGER,
#       unit_price NUMERIC,
#       total_price NUMERIC,
#       FOREIGN KEY(quotation_id) REFERENCES quotations(id) ON DELETE CASCADE
#     );
#     """)

#     db.commit()

# # Initialize DB and seed products if empty
# with app.app_context():
#     init_db()

# # ---------- Product seed ----------
# PRODUCTS_SEED = [
#     ("catering","Catering Excellence",20000,"per event","catering1.jpeg",
#      "Delicious menus tailored to every occasion.",
#      "Customized catering services for weddings, corporate events and private parties", None, None, 10),

#     ("tents","Small Tent (30–50 guests)",5000,"per tent","tent1.jpeg",
#      "Perfect for intimate gatherings.","Compact tent suitable for small family events",3,4500,5),

#     ("tents","Large Tent (100–300 guests)",15000,"per tent","tent3.jpeg",
#      "Spacious and elegant.","Large tent ideal for weddings and corporate functions",2,14000,2),

#     ("chairs","Plastic Chair",50,"per chair","chair1.jpeg",
#      "Affordable and practical.","Durable plastic chairs",100,40,500),

#     ("chairs","Banquet Chair",150,"per chair","chairv.jpeg",
#      "Elegant seating for formal occasions.","Padded banquet chairs",50,120,200),

#     ("chairs","VIP Chair",300,"per chair","chairvip.jpeg",
#      "Premium seating for distinguished guests.","Luxurious VIP chairs",20,250,50),

#     ("public_address","Public Address Systems",8000,"per event","public1.jpeg",
#      "Clear sound for speeches and music.","Professional PA systems", None, None, 10)
# ]

# def seed_products():
#     db = get_db()
#     cur = db.cursor()
#     inserted = 0
#     for row in PRODUCTS_SEED:
#         category, title, price, unit, image, excerpt, description, bulk_min, bulk_price, stock = row
#         cur.execute("SELECT id FROM products WHERE title = ? LIMIT 1", (title,))
#         if cur.fetchone():
#             continue
#         cur.execute("""
#             INSERT INTO products (category, title, price, unit, image, excerpt, description, bulk_min_quantity, bulk_discount_price, stock)
#             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
#         """, (category, title, price, unit, image, excerpt, description, bulk_min, bulk_price, stock))
#         inserted += 1
#     db.commit()
#     return inserted

# with app.app_context():
#     cur = get_db().cursor()
#     cur.execute("SELECT COUNT(*) as c FROM products")
#     if cur.fetchone()["c"] == 0:
#         n = seed_products()
#         logger.info("Seeded %d products", n)

# # ---------- Basic helpers ----------
# def fetch_all_products(category=None, q=None):
#     db = get_db()
#     cur = db.cursor()
#     sql = "SELECT * FROM products"
#     params = []
#     where = []
#     if category and category.lower() not in ('all', ''):
#         where.append("category = ?")
#         params.append(category)
#     if q:
#         where.append("(title LIKE ? OR excerpt LIKE ? OR description LIKE ?)")
#         like = f"%{q}%"
#         params.extend([like, like, like])
#     if where:
#         sql += " WHERE " + " AND ".join(where)
#     sql += " ORDER BY id DESC"
#     cur.execute(sql, params)
#     return [dict(r) for r in cur.fetchall()]

# def fetch_product_by_id(product_id):
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("SELECT * FROM products WHERE id = ?", (product_id,))
#     r = cur.fetchone()
#     return dict(r) if r else None

# # compatibility wrapper used by verify_and_resolve_items
# def get_product_by_id(product_id):
#     return fetch_product_by_id(product_id)

# # ---------- Server-side cart persistence ----------
# def save_server_cart(session_id=None, user_id=None, payload=None):
#     db = get_db()
#     cur = db.cursor()
#     data = json.dumps(payload or [])
#     if user_id:
#         cur.execute("SELECT id FROM carts WHERE user_id = ? LIMIT 1", (user_id,))
#         row = cur.fetchone()
#         if row:
#             cur.execute("UPDATE carts SET payload = ? WHERE id = ?", (data, row["id"]))
#         else:
#             cur.execute("INSERT INTO carts (user_id, payload) VALUES (?, ?)", (user_id, data))
#     else:
#         cur.execute("SELECT id FROM carts WHERE session_id = ? LIMIT 1", (session_id,))
#         row = cur.fetchone()
#         if row:
#             cur.execute("UPDATE carts SET payload = ? WHERE id = ?", (data, row["id"]))
#         else:
#             cur.execute("INSERT INTO carts (session_id, payload) VALUES (?, ?)", (session_id, data))
#     db.commit()

# def load_server_cart(session_id=None, user_id=None):
#     db = get_db()
#     cur = db.cursor()
#     if user_id:
#         cur.execute("SELECT payload FROM carts WHERE user_id = ? LIMIT 1", (user_id,))
#     else:
#         cur.execute("SELECT payload FROM carts WHERE session_id = ? LIMIT 1", (session_id,))
#     row = cur.fetchone()
#     if not row:
#         return []
#     try:
#         return json.loads(row["payload"] or "[]")
#     except Exception:
#         return []

# # ---------- Routes ----------
# @app.route("/")
# def index():
#     products = fetch_all_products()
#     featured = [p for p in products[:4] if isinstance(p, dict) and p.get('id')]
#     return render_template("index.html", featured=featured)

# @app.route("/shop")
# def shop():
#     cat = request.args.get("category")
#     q = request.args.get("q")
#     products = fetch_all_products(category=cat, q=q)
#     all_products = fetch_all_products()
#     cats = sorted({p["category"] for p in all_products if p.get("category")})
#     categories = ["all"] + cats
#     active_category = cat or "all"
#     return render_template("shop.html", products=products, categories=categories, active_category=active_category)

# @app.route("/product/<int:product_id>")
# def product_detail(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         abort(404)
#     return render_template("product_detail.html", product=p)


# # --- Cart endpoints (server-side canonical shape: session['cart'] as dict {product_id_str: qty}) ---
# from flask import make_response

# @app.route("/cart")
# def cart():
#     return render_template("cart.html")

# @app.route('/cart/count')
# def cart_count():
#     cart = session.get('cart', {})
#     if isinstance(cart, dict):
#         count = sum(int(v) for v in cart.values())
#     elif isinstance(cart, list):
#         # list of item objects
#         count = sum(int(it.get('quantity', 0) or 0) for it in cart if isinstance(it, dict))
#     else:
#         count = 0
#     return jsonify({"count": count})

# @app.route('/cart/add', methods=['POST'])
# def cart_add():
#     # Accept JSON body {product_id, quantity} or form data
#     token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
#     if token:
#         try:
#             validate_csrf(token)
#         except ValidationError:
#             return jsonify({'success': False, 'message': 'Invalid CSRF token'}), 400

#     data = request.get_json(silent=True) or request.form.to_dict() or {}
#     product_id = data.get('product_id')
#     if product_id is None:
#         return jsonify({'success': False, 'message': 'Missing product_id'}), 400

#     try:
#         pid = int(str(product_id).strip())
#     except Exception:
#         return jsonify({'success': False, 'message': 'Invalid product_id'}), 400

#     try:
#         quantity = int(data.get('quantity', 1) or 1)
#     except (ValueError, TypeError):
#         quantity = 1
#     if quantity <= 0:
#         quantity = 1

#     # Ensure product exists
#     prod = fetch_product_by_id(pid)
#     if not prod:
#         return jsonify({'success': False, 'message': 'Product not found'}), 404

#     # Keep session cart as dict { "pid": qty }
#     cart = session.get('cart', {})
#     if not isinstance(cart, dict):
#         cart = {}

#     key = str(pid)
#     cart[key] = int(cart.get(key, 0)) + quantity
#     session['cart'] = cart

#     count = sum(int(v) for v in cart.values())
#     # Return the canonical cart shape so client can sync localStorage if needed
#     return jsonify({'success': True, 'count': count, 'cart': cart, 'message': 'Added to cart'})

# @app.route("/api/cart/save", methods=["POST"])
# def api_cart_save():
#     """
#     Accepts JSON payload { items: [...] } where items can be:
#       - array of objects [{product_id, quantity, ...}, ...]
#       - object map {"1": 2, "2": 3}
#     This endpoint persists the payload server-side (session + carts table).
#     """
#     data = request.get_json(silent=True) or {}
#     raw = data.get("items", [])

#     # Normalize into dict {pid_str: qty}
#     normalized = {}
#     if isinstance(raw, dict):
#         # map form {"1":2}
#         for k, v in raw.items():
#             try:
#                 pid = str(int(str(k).strip()))
#                 qty = int(v)
#             except Exception:
#                 continue
#             if qty <= 0:
#                 continue
#             normalized[pid] = normalized.get(pid, 0) + qty
#     elif isinstance(raw, list):
#         for it in raw:
#             if not isinstance(it, dict):
#                 continue
#             pid_raw = it.get("product_id") or it.get("id")
#             if pid_raw is None:
#                 continue
#             try:
#                 pid = str(int(str(pid_raw).strip()))
#                 qty = int(it.get("quantity") or it.get("qty") or 0)
#             except Exception:
#                 continue
#             if qty <= 0:
#                 continue
#             normalized[pid] = normalized.get(pid, 0) + qty

#     # Save to session and optional DB
#     session['cart'] = normalized
#     # Also persist to carts table for server-side persistence
#     try:
#         save_server_cart(session_id=request.cookies.get("session"), user_id=None, payload=[{"product_id":k,"quantity":v} for k,v in normalized.items()])
#     except Exception:
#         logger.exception("Failed to save server cart")

#     return jsonify({"success": True, "cart": normalized})

# # --- Robust checkout route ---
# @app.route("/checkout", methods=["GET", "POST"])
# def checkout():
#     # GET: render checkout page using session cart (dict or list)
#     if request.method == "GET":
#         cart = session.get("cart", {}) or {}
#         items = []
#         if isinstance(cart, dict):
#             for pid_str, qty in cart.items():
#                 try:
#                     pid = int(pid_str)
#                     qty_i = int(qty)
#                 except Exception:
#                     continue
#                 p = fetch_product_by_id(pid)
#                 if not p:
#                     continue
#                 unit_price = float(p.get("price") or 0)
#                 total = float((Decimal(str(unit_price)) * Decimal(qty_i)).quantize(Decimal("0.01")))
#                 items.append({
#                     "product_id": pid,
#                     "title": p.get("title"),
#                     "unit_price": unit_price,
#                     "quantity": qty_i,
#                     "total": total
#                 })
#         elif isinstance(cart, list):
#             for it in cart:
#                 if not isinstance(it, dict):
#                     continue
#                 try:
#                     pid = int(it.get("product_id") or it.get("id"))
#                     qty_i = int(it.get("quantity") or it.get("qty") or 0)
#                 except Exception:
#                     continue
#                 p = fetch_product_by_id(pid)
#                 if not p:
#                     continue
#                 unit_price = float(it.get("unit_price") or p.get("price") or 0)
#                 total = float((Decimal(str(unit_price)) * Decimal(qty_i)).quantize(Decimal("0.01")))
#                 items.append({
#                     "product_id": pid,
#                     "title": it.get("title") or p.get("title"),
#                     "unit_price": unit_price,
#                     "quantity": qty_i,
#                     "total": total
#                 })
#         grand_total = sum(i["total"] for i in items)
#         return render_template("checkout.html", items=items, grand_total=grand_total)

#     # POST: accept JSON (AJAX) or form submission to create an order
#     token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
#     if token:
#         try:
#             validate_csrf(token)
#         except ValidationError:
#             return jsonify({"success": False, "error": "invalid_csrf", "message": "Invalid CSRF token"}), 400

#     data = request.get_json(silent=True) or request.form.to_dict() or {}
#     customer = (data.get("customer_name") or "").strip()
#     contact_email = (data.get("contact_email") or "").strip()
#     contact_phone = (data.get("contact_phone") or "").strip()
#     event_date = data.get("event_date")
#     event_type = data.get("event_type")
#     try:
#         guest_count = int(data.get("guest_count") or 0)
#     except Exception:
#         guest_count = 0
#     location = data.get("location", "")
#     notes = data.get("notes", "")

#     # Normalize incoming items (accept array, map, or fallback to session)
#     raw_items = data.get("items", None)

#     def _items_from_session():
#         s = session.get("cart", {}) or {}
#         out = []
#         if isinstance(s, dict):
#             for k, v in s.items():
#                 try:
#                     pid = int(k)
#                     qty = int(v)
#                 except Exception:
#                     continue
#                 out.append({"product_id": pid, "quantity": qty})
#         elif isinstance(s, list):
#             for it in s:
#                 if not isinstance(it, dict):
#                     continue
#                 try:
#                     pid = int(it.get("product_id") or it.get("id"))
#                     qty = int(it.get("quantity") or it.get("qty") or 0)
#                 except Exception:
#                     continue
#                 out.append({"product_id": pid, "quantity": qty})
#         return out

#     def _normalize_client_items(raw):
#         if raw is None:
#             return []
#         normalized = []
#         if isinstance(raw, dict) and not isinstance(raw, list):
#             for k, v in raw.items():
#                 try:
#                     pid = int(str(k).strip())
#                     qty = int(v)
#                 except Exception:
#                     continue
#                 if qty <= 0:
#                     continue
#                 normalized.append({"product_id": pid, "quantity": qty})
#             return normalized
#         if isinstance(raw, list):
#             for it in raw:
#                 if not isinstance(it, dict):
#                     continue
#                 pid_raw = it.get("product_id") if it.get("product_id") is not None else it.get("id")
#                 if pid_raw is None:
#                     continue
#                 pid_str = str(pid_raw).strip()
#                 if pid_str.lower() == "null" or pid_str == "":
#                     continue
#                 try:
#                     pid = int(pid_str)
#                 except Exception:
#                     continue
#                 try:
#                     qty = int(it.get("quantity") or it.get("qty") or 0)
#                 except Exception:
#                     qty = 0
#                 if qty <= 0:
#                     continue
#                 normalized.append({"product_id": pid, "quantity": qty})
#             return normalized
#         return []

#     client_items = _normalize_client_items(raw_items) if raw_items is not None else []
#     if not client_items:
#         client_items = _items_from_session()

#     if not client_items:
#         return jsonify({"success": False, "error": "empty_cart", "message": "Your cart is empty or contains invalid items"}), 400

#     if not customer or not (contact_email or contact_phone):
#         return jsonify({"success": False, "error": "missing_contact", "message": "Please provide your name and either email or phone"}), 400

#     ok, resolved_or_error, grand = verify_and_resolve_items(client_items)
#     if not ok:
#         return jsonify({"success": False, "error": resolved_or_error}), 400

#     order_id, create_err = create_order_transaction(
#         customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, client_items
#     )
#     if not order_id:
#         return jsonify({"success": False, "error": create_err}), 400

#     session.pop("cart", None)
#     return jsonify({"success": True, "order_id": order_id})


# # @app.route("/cart")
# # def cart():
# #     # Render cart page (client-side cart may be used)
# #     return render_template("cart.html")

# # @app.route('/cart/count')
# # def cart_count():
# #     cart = session.get('cart', {})
# #     count = sum(cart.values()) if isinstance(cart, dict) else 0
# #     return jsonify({"count": count})

# # @app.route('/cart/add', methods=['POST'])
# # def cart_add():
# #     # Validate CSRF token from header (AJAX)
# #     token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
# #     try:
# #         validate_csrf(token)
# #     except ValidationError:
# #         return jsonify({'success': False, 'message': 'Invalid CSRF token'}), 400

# #     data = request.get_json() or {}
# #     product_id = data.get('product_id')
# #     if product_id is None:
# #         return jsonify({'success': False, 'message': 'Missing product_id'}), 400
# #     try:
# #         quantity = int(data.get('quantity', 1))
# #     except (ValueError, TypeError):
# #         quantity = 1
# #     if quantity <= 0:
# #         quantity = 1

# #     # Ensure product exists
# #     prod = fetch_product_by_id(int(product_id))
# #     if not prod:
# #         return jsonify({'success': False, 'message': 'Product not found'}), 404

# #     cart = session.get('cart', {})
# #     if not isinstance(cart, dict):
# #         cart = {}
# #     # Use string keys for JSON/session stability
# #     key = str(product_id)
# #     cart[key] = cart.get(key, 0) + quantity
# #     session['cart'] = cart
# #     count = sum(cart.values())
# #     return jsonify({'success': True, 'count': count, 'message': 'Added to cart'})

# # @app.route("/api/cart/save", methods=["POST"])
# # def api_cart_save():
# #     data = request.get_json() or {}
# #     payload = data.get("items", [])
# #     session_id = request.cookies.get("session") or None
# #     user_id = None  # integrate with auth if you have it
# #     save_server_cart(session_id=session_id, user_id=user_id, payload=payload)
# #     return jsonify({"success": True})

# # ---------- Minimal order creation skeleton (optional) ----------
# def create_order_transaction(customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, items):
#     """
#     Simple order creation skeleton that verifies items and inserts order + items.
#     Returns (order_id, resolved_items) or (None, error_message).
#     """
#     db = get_db()
#     cur = db.cursor()
#     try:
#         ok, resolved_or_error, grand = verify_and_resolve_items(items)
#         if not ok:
#             return None, resolved_or_error
#         cur.execute("""
#             INSERT INTO orders (buyer_name, buyer_email, buyer_phone, event_date, event_type, guest_count, location, notes, grand_total, payment_status)
#             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
#         """, (customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, grand, "pending"))
#         oid = cur.lastrowid
#         for it in resolved_or_error:
#             cur.execute("""
#                 INSERT INTO order_items (order_id, product_id, quantity, unit_price, total_price)
#                 VALUES (?, ?, ?, ?, ?)
#             """, (oid, it["product_id"], it["quantity"], it["unit_price"], it["total_price"]))
#         db.commit()
#         return oid, resolved_or_error
#     except Exception:
#         db.rollback()
#         logger.exception("create_order_transaction failed")
#         return None, "internal_error"

# # ---------- Utilities used by verify_and_resolve_items ----------
# def verify_and_resolve_items(items):
#     """
#     Validate and resolve incoming cart items.
#     Returns (True, resolved_items, grand_total) or (False, error_message, None).
#     """
#     resolved = []
#     from decimal import Decimal, ROUND_HALF_UP

#     if not isinstance(items, (list, tuple)):
#         return False, "invalid_items_payload", None

#     grand = Decimal("0.00")

#     for idx, it in enumerate(items):
#         if not isinstance(it, dict):
#             return False, f"invalid_item_at_index_{idx}", None
#         raw_pid = it.get("product_id")
#         if raw_pid is None:
#             return False, f"invalid_product_id_at_index_{idx}: null", None
#         pid_str = str(raw_pid).strip()
#         if pid_str == "" or pid_str.lower() == "null":
#             return False, f"invalid_product_id_at_index_{idx}: '{raw_pid}'", None
#         try:
#             pid = int(pid_str)
#         except (ValueError, TypeError):
#             return False, f"invalid_product_id_at_index_{idx}: '{pid_str}'", None

#         product = get_product_by_id(pid)
#         if not product:
#             return False, f"product_not_found_{pid}", None

#         try:
#             qty = int(it.get("quantity", 0) or 0)
#         except (ValueError, TypeError):
#             return False, f"invalid_quantity_at_index_{idx}", None
#         if qty <= 0:
#             return False, f"invalid_quantity_at_index_{idx}: {qty}", None

#         try:
#             unit_price = Decimal(str(it.get("unit_price"))) if it.get("unit_price") is not None else None
#             if unit_price is None or unit_price < 0:
#                 unit_price = Decimal(str(product.get("price", 0)))
#         except Exception:
#             unit_price = Decimal(str(product.get("price", 0)))

#         line_total = (unit_price * Decimal(qty)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
#         grand += line_total

#         resolved.append({
#             "product_id": pid,
#             "title": product.get("title") or str(product.get("id")),
#             "unit_price": float(unit_price),
#             "quantity": qty,
#             "total_price": float(line_total)
#         })

#     grand_total = float(grand.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
#     return True, resolved, grand_total


# # Quote form and result (GET shows form, POST saves quotation)
# @app.route("/quote", methods=["GET", "POST"])
# def quote():
#     products = fetch_all_products()
#     form = QuoteMetaForm()

#     # GET: render form (form provides CSRF token via hidden_tag)
#     if request.method == "GET":
#         return render_template("quote_form.html", products=products, form=form)

#     # POST: validate CSRF and client fields via FlaskForm
#     if not form.validate_on_submit():
#         # CSRF missing/invalid or other form-level problem
#         flash("Form submission failed. Please try again.", "danger")
#         return render_template("quote_form.html", products=products, form=form), 400

#     # Build quotation from submitted form fields (quantities still read from request.form)
#     data = request.form  # ImmutableMultiDict
#     selections = []
#     grand_total = 0.0
#     items_for_db = []

#     for p in products:
#         try:
#             qty = int(data.get(f"quantity_{p['id']}", 0) or 0)
#         except (ValueError, TypeError):
#             qty = 0
#         if qty > 0:
#             unit_price = float(p.get("price") or 0)
#             total = unit_price * qty
#             selections.append({
#                 "product_id": p["id"],
#                 "title": p["title"],
#                 "quantity": qty,
#                 "unit": p.get("unit"),
#                 "unit_price": unit_price,
#                 "total": total
#             })
#             items_for_db.append({
#                 "product_id": p["id"],
#                 "quantity": qty,
#                 "unit_price": unit_price,
#                 "total_price": total
#             })
#             grand_total += total

#     # Use form.data for client fields (already validated for CSRF)
#     client_name = (form.client_name.data or "").strip()
#     client_email = (form.client_email.data or "").strip()
#     client_phone = (form.client_phone.data or "").strip()
#     quotation_id = None

#     if client_name and (client_email or client_phone):
#         db = get_db()
#         cur = db.cursor()
#         cur.execute(
#             "INSERT INTO quotations (client_name, client_email, client_phone, grand_total) VALUES (?, ?, ?, ?)",
#             (client_name, client_email, client_phone, grand_total)
#         )
#         qid = cur.lastrowid
#         for it in items_for_db:
#             cur.execute(
#                 "INSERT INTO quotation_items (quotation_id, product_id, quantity, unit_price, total_price) VALUES (?, ?, ?, ?, ?)",
#                 (qid, it["product_id"], it["quantity"], it["unit_price"], it["total_price"])
#             )
#         db.commit()
#         quotation_id = qid

#     return render_template("quote_result.html", selections=selections, grand_total=grand_total, quotation_id=quotation_id)


# # About page
# @app.route("/about")
# def about():
#     return render_template("about.html")

# # Contact page (GET form, POST accepts form or JSON)
# @app.route("/contact", methods=["GET", "POST"])
# def contact():
#     if request.method == "GET":
#         return render_template("contact.html")

#     # Validate CSRF if provided via AJAX header
#     token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
#     if token:
#         try:
#             validate_csrf(token)
#         except ValidationError:
#             return jsonify({"success": False, "message": "Invalid CSRF token"}), 400

#     data = request.get_json(silent=True) or request.form.to_dict() or {}
#     name = (data.get("name") or "").strip()
#     email = (data.get("email") or "").strip()
#     message = (data.get("message") or "").strip()

#     if not name or not (email or message):
#         if request.is_json:
#             return jsonify({"success": False, "message": "Please provide name and either email or message"}), 400
#         flash("Please provide your name and either email or message", "warning")
#         return render_template("contact.html", name=name, email=email, message=message)

#     # Optional: persist or email the message; keep it simple here
#     try:
#         subject = f"Contact message from {name}"
#         body = f"Name: {name}\nEmail: {email}\n\nMessage:\n{message}"
#         admin_email = app.config.get("MAIL_DEFAULT_SENDER")
#         if admin_email and isinstance(admin_email, (list, tuple)):
#             admin_addr = admin_email[1] if len(admin_email) > 1 else admin_email[0]
#         else:
#             admin_addr = admin_email if admin_email else None
#         if admin_addr:
#             msg = Message(subject=subject, recipients=[admin_addr], body=body)
#             mail.send(msg)
#     except Exception:
#         logger.exception("Failed to send contact email")

#     if request.is_json:
#         return jsonify({"success": True, "message": "Thanks — your message was received."})
#     flash("Thanks — your message was received.", "success")
#     return redirect(url_for("contact"))

# # Checkout page (GET shows checkout form, POST creates an order)


# # @app.route("/checkout", methods=["GET", "POST"])
# # def checkout():
# #     # GET: render checkout page with cart items from session
# #     if request.method == "GET":
# #         cart = session.get("cart", {}) or {}
# #         # Build a list of items with product details
# #         items = []
# #         for pid_str, qty in cart.items():
# #             try:
# #                 pid = int(pid_str)
# #             except Exception:
# #                 continue
# #             p = fetch_product_by_id(pid)
# #             if not p:
# #                 continue
# #             items.append({
# #                 "product_id": pid,
# #                 "title": p.get("title"),
# #                 "unit_price": float(p.get("price") or 0),
# #                 "quantity": int(qty),
# #                 "total": float((Decimal(str(p.get("price") or 0)) * Decimal(qty)).quantize(Decimal("0.01")))
# #             })
# #         grand_total = sum(i["total"] for i in items)
# #         return render_template("checkout.html", items=items, grand_total=grand_total)

# #     # POST: accept JSON (AJAX) or form submission to create an order
# #     # Validate CSRF token if provided via header
# #     token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
# #     if token:
# #         try:
# #             validate_csrf(token)
# #         except ValidationError:
# #             return jsonify({"success": False, "message": "Invalid CSRF token"}), 400

# #     data = request.get_json(silent=True) or request.form.to_dict() or {}
# #     customer = (data.get("customer_name") or "").strip()
# #     contact_email = (data.get("contact_email") or "").strip()
# #     contact_phone = (data.get("contact_phone") or "").strip()
# #     event_date = data.get("event_date")
# #     event_type = data.get("event_type")
# #     try:
# #         guest_count = int(data.get("guest_count") or 0)
# #     except Exception:
# #         guest_count = 0
# #     location = data.get("location", "")
# #     notes = data.get("notes", "")

# #     # Build items payload for verification
# #     raw_items = data.get("items")
# #     if raw_items is None:
# #         # fallback to session cart
# #         cart = session.get("cart", {}) or {}
# #         raw_items = []
# #         for pid_str, qty in cart.items():
# #             try:
# #                 pid = int(pid_str)
# #             except Exception:
# #                 continue
# #             raw_items.append({"product_id": pid, "quantity": int(qty)})

# #     if not customer or not (contact_email or contact_phone) or not raw_items:
# #         return jsonify({"success": False, "error": "Missing required fields or empty cart"}), 400

# #     order_id, resolved_or_error = create_order_transaction(
# #         customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, raw_items
# #     )
# #     if not order_id:
# #         return jsonify({"success": False, "error": resolved_or_error}), 400

# #     # Optionally: clear session cart after order creation
# #     session.pop("cart", None)

# #     # If you have Stripe configured you could return a checkout URL here.
# #     return jsonify({"success": True, "order_id": order_id})


# # Terms page
# @app.route("/terms")
# def terms():
#     return render_template("terms.html")

# # Privacy page
# @app.route("/privacy")
# def privacy():
#     return render_template("privacy.html")



# # ---------- Run ----------
# if __name__ == "__main__":
#     # Use debug=True for development only
#     app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=True)



# """
# Prime Events - unified Flask app (SQLite)
# Features:
#  - products seed
#  - server-side carts (carts table)
#  - orders + order_items with server-side price verification and stock decrement
#  - Stripe checkout session creation (requires STRIPE keys)
#  - MPesa STK push skeleton (requires MPESA credentials)
#  - Email confirmation via Flask-Mail
#  - Admin area protected by HTTP Basic auth
#  - /api/cart/save endpoint to persist client cart server-side
# """

# import os
# import json
# import sqlite3
# from decimal import Decimal
# from functools import wraps
# from flask import Flask, g, render_template, request, jsonify, abort, url_for, flash, redirect, Response
# from flask_mail import Mail, Message
# import stripe
# import logging
# from flask import Flask, jsonify, request
# from flask import Flask
# from flask_wtf import CSRFProtect
# from flask_wtf.csrf import generate_csrf

# app = Flask(__name__)
# app.config['SECRET_KEY'] = 'replace-with-a-secure-random-secret'  # set securely in production

# # Initialize CSRF protection
# csrf = CSRFProtect(app)

# # Make csrf_token() available in all templates
# @app.context_processor
# def inject_csrf_token():
#     return dict(csrf_token=generate_csrf)


# # ---------- Configuration ----------
# BASE_DIR = os.path.abspath(os.path.dirname(__file__))
# DB_PATH = os.getenv("SQLITE_DB", os.path.join(BASE_DIR, "prime_events.db"))

# # App config via env vars
# ADMIN_USER = os.getenv("ADMIN_USER", "admin")
# ADMIN_PASS = os.getenv("ADMIN_PASS", "changeme")

# STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
# STRIPE_PUBLISHABLE_KEY = os.getenv("STRIPE_PUBLISHABLE_KEY", "")
# STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

# # Flask-Mail config (set real values in env)
# MAIL_SERVER = os.getenv("MAIL_SERVER", "")
# MAIL_PORT = int(os.getenv("MAIL_PORT", "587") or 587)
# MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() in ("1","true","yes")
# MAIL_USERNAME = os.getenv("MAIL_USERNAME", "")
# MAIL_PASSWORD = os.getenv("MAIL_PASSWORD", "")
# MAIL_DEFAULT_SENDER = (os.getenv("MAIL_SENDER_NAME", "Prime Events"), os.getenv("MAIL_SENDER_EMAIL", "no-reply@example.com"))

# # MPesa placeholders (implement OAuth & STK push for production)
# MPESA_CONSUMER_KEY = os.getenv("MPESA_CONSUMER_KEY", "")
# MPESA_CONSUMER_SECRET = os.getenv("MPESA_CONSUMER_SECRET", "")
# MPESA_SHORTCODE = os.getenv("MPESA_SHORTCODE", "")
# MPESA_PASSKEY = os.getenv("MPESA_PASSKEY", "")
# MPESA_ENV = os.getenv("MPESA_ENV", "sandbox")

# # Logging
# logging.basicConfig(level=logging.INFO)
# logger = logging.getLogger(__name__)

# # Flask app
# app = Flask(__name__)
# app.config.update(
#     SECRET_KEY=os.getenv("FLASK_SECRET", "dev-secret"),
#     MAIL_SERVER=MAIL_SERVER,
#     MAIL_PORT=MAIL_PORT,
#     MAIL_USE_TLS=MAIL_USE_TLS,
#     MAIL_USERNAME=MAIL_USERNAME,
#     MAIL_PASSWORD=MAIL_PASSWORD,
#     MAIL_DEFAULT_SENDER=MAIL_DEFAULT_SENDER
# )

# # Initialize Flask-Mail and Stripe
# mail = Mail(app)
# if STRIPE_SECRET_KEY:
#     stripe.api_key = STRIPE_SECRET_KEY

# # ---------- DB helpers ----------
# def get_db():
#     db = getattr(g, "_database", None)
#     if db is None:
#         db = sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES)
#         db.row_factory = sqlite3.Row
#         g._database = db
#     return db

# @app.teardown_appcontext
# def close_connection(exception):
#     db = getattr(g, "_database", None)
#     if db is not None:
#         db.close()

# def init_db():
#     """Create tables if they don't exist."""
#     db = get_db()
#     cur = db.cursor()

#     # products table (if not exists)
#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS products (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       category TEXT,
#       title TEXT,
#       price NUMERIC,
#       unit TEXT,
#       image TEXT,
#       excerpt TEXT,
#       description TEXT,
#       bulk_min_quantity INTEGER,
#       bulk_discount_price NUMERIC,
#       stock INTEGER
#     );
#     """)

#     # old-style orders may exist; we'll create normalized orders + order_items
#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS orders (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       buyer_name TEXT NOT NULL,
#       buyer_email TEXT,
#       buyer_phone TEXT,
#       event_date TEXT,
#       event_type TEXT,
#       guest_count INTEGER,
#       location TEXT,
#       notes TEXT,
#       grand_total NUMERIC DEFAULT 0,
#       payment_status TEXT DEFAULT 'pending',
#       created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
#       updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
#     );
#     """)

#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS order_items (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       order_id INTEGER NOT NULL,
#       product_id INTEGER NOT NULL,
#       quantity INTEGER NOT NULL,
#       unit_price NUMERIC,
#       total_price NUMERIC,
#       FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
#     );
#     """)

#     # carts table for server-side cart persistence
#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS carts (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       user_id INTEGER,
#       session_id TEXT,
#       payload TEXT NOT NULL,
#       updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
#     );
#     """)

#     # quotations and quotation_items (if you use them)
#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS quotations (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       client_name TEXT,
#       client_email TEXT,
#       client_phone TEXT,
#       grand_total NUMERIC DEFAULT 0,
#       created_at DATETIME DEFAULT CURRENT_TIMESTAMP
#     );
#     """)
#     cur.execute("""
#     CREATE TABLE IF NOT EXISTS quotation_items (
#       id INTEGER PRIMARY KEY AUTOINCREMENT,
#       quotation_id INTEGER,
#       product_id INTEGER,
#       quantity INTEGER,
#       unit_price NUMERIC,
#       total_price NUMERIC,
#       FOREIGN KEY(quotation_id) REFERENCES quotations(id) ON DELETE CASCADE
#     );
#     """)

#     # triggers to update updated_at on update (orders and carts)
#     cur.execute("""
#     CREATE TRIGGER IF NOT EXISTS orders_updated_at
#     AFTER UPDATE ON orders
#     FOR EACH ROW
#     BEGIN
#       UPDATE orders SET updated_at = CURRENT_TIMESTAMP WHERE id = OLD.id;
#     END;
#     """)
#     cur.execute("""
#     CREATE TRIGGER IF NOT EXISTS carts_updated_at
#     AFTER UPDATE ON carts
#     FOR EACH ROW
#     BEGIN
#       UPDATE carts SET updated_at = CURRENT_TIMESTAMP WHERE id = OLD.id;
#     END;
#     """)

#     db.commit()

# # Ensure DB is initialized at startup
# with app.app_context():
#     init_db()

# # ---------- Product seed ----------
# PRODUCTS_SEED = [
#     ("catering","Catering Excellence",20000,"per event","catering1.jpeg",
#      "Delicious menus tailored to every occasion.",
#      "Customized catering services for weddings, corporate events and private parties", None, None, 10),

#     ("tents","Small Tent (30–50 guests)",5000,"per tent","tent1.jpeg",
#      "Perfect for intimate gatherings.","Compact tent suitable for small family events",3,4500,5),

#     ("tents","Large Tent (100–300 guests)",15000,"per tent","tent3.jpeg",
#      "Spacious and elegant.","Large tent ideal for weddings and corporate functions",2,14000,2),

#     ("chairs","Plastic Chair",50,"per chair","chair1.jpeg",
#      "Affordable and practical.","Durable plastic chairs",100,40,500),

#     ("chairs","Banquet Chair",150,"per chair","chairv.jpeg",
#      "Elegant seating for formal occasions.","Padded banquet chairs",50,120,200),

#     ("chairs","VIP Chair",300,"per chair","chairvip.jpeg",
#      "Premium seating for distinguished guests.","Luxurious VIP chairs",20,250,50),

#     ("public_address","Public Address Systems",8000,"per event","public1.jpeg",
#      "Clear sound for speeches and music.","Professional PA systems", None, None, 10)
# ]

# def seed_products():
#     db = get_db()
#     cur = db.cursor()
#     inserted = 0
#     for row in PRODUCTS_SEED:
#         category, title, price, unit, image, excerpt, description, bulk_min, bulk_price, stock = row
#         cur.execute("SELECT id FROM products WHERE title = ? LIMIT 1", (title,))
#         if cur.fetchone():
#             continue
#         cur.execute("""
#             INSERT INTO products (category, title, price, unit, image, excerpt, description, bulk_min_quantity, bulk_discount_price, stock)
#             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
#         """, (category, title, price, unit, image, excerpt, description, bulk_min, bulk_price, stock))
#         inserted += 1
#     db.commit()
#     return inserted

# # Seed on first run if table empty
# with app.app_context():
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("SELECT COUNT(*) as c FROM products")
#     if cur.fetchone()["c"] == 0:
#         n = seed_products()
#         logger.info("Seeded %d products", n)

# # ---------- Basic helpers ----------
# def fetch_all_products(category=None, q=None):
#     db = get_db()
#     cur = db.cursor()
#     sql = "SELECT * FROM products"
#     params = []
#     where = []
#     if category and category.lower() not in ('all', ''):
#         where.append("category = ?")
#         params.append(category)
#     if q:
#         where.append("(title LIKE ? OR excerpt LIKE ? OR description LIKE ?)")
#         like = f"%{q}%"
#         params.extend([like, like, like])
#     if where:
#         sql += " WHERE " + " AND ".join(where)
#     sql += " ORDER BY id DESC"
#     cur.execute(sql, params)
#     return [dict(r) for r in cur.fetchall()]

# def fetch_product_by_id(product_id):
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("SELECT * FROM products WHERE id = ?", (product_id,))
#     r = cur.fetchone()
#     return dict(r) if r else None

# # ---------- Server-side cart persistence ----------
# def save_server_cart(session_id=None, user_id=None, payload=None):
#     db = get_db()
#     cur = db.cursor()
#     data = json.dumps(payload or [])
#     if user_id:
#         cur.execute("SELECT id FROM carts WHERE user_id = ? LIMIT 1", (user_id,))
#         row = cur.fetchone()
#         if row:
#             cur.execute("UPDATE carts SET payload = ? WHERE id = ?", (data, row["id"]))
#         else:
#             cur.execute("INSERT INTO carts (user_id, payload) VALUES (?, ?)", (user_id, data))
#     else:
#         cur.execute("SELECT id FROM carts WHERE session_id = ? LIMIT 1", (session_id,))
#         row = cur.fetchone()
#         if row:
#             cur.execute("UPDATE carts SET payload = ? WHERE id = ?", (data, row["id"]))
#         else:
#             cur.execute("INSERT INTO carts (session_id, payload) VALUES (?, ?)", (session_id, data))
#     db.commit()

# def load_server_cart(session_id=None, user_id=None):
#     db = get_db()
#     cur = db.cursor()
#     if user_id:
#         cur.execute("SELECT payload FROM carts WHERE user_id = ? LIMIT 1", (user_id,))
#     else:
#         cur.execute("SELECT payload FROM carts WHERE session_id = ? LIMIT 1", (session_id,))
#     row = cur.fetchone()
#     if not row:
#         return []
#     try:
#         return json.loads(row["payload"] or "[]")
#     except Exception:
#         return []

# # ---------- Price verification & inventory ----------
# def verify_and_resolve_items(items):
#     """
#     Validate and resolve incoming cart items.
#     Returns:
#       (True, resolved_items, grand_total) on success
#       (False, error_message, None) on failure
#     Each resolved item is a dict with keys:
#       product_id (int), title, unit_price (float), quantity (int), total_price (float)
#     """
#     resolved = []
#     from decimal import Decimal, ROUND_HALF_UP

#     if not isinstance(items, (list, tuple)):
#         return False, "invalid_items_payload", None

#     grand = Decimal("0.00")

#     for idx, it in enumerate(items):
#         # Defensive extraction
#         raw_pid = it.get("product_id") if isinstance(it, dict) else None

#         # Normalize raw_pid: handle None, 'null', 'Null', empty string, numeric strings
#         if raw_pid is None:
#             return False, f"invalid_product_id_at_index_{idx}: null", None
#         pid_str = str(raw_pid).strip()
#         if pid_str == "" or pid_str.lower() == "null":
#             return False, f"invalid_product_id_at_index_{idx}: '{raw_pid}'", None

#         # Parse integer id
#         try:
#             pid = int(pid_str)
#         except (ValueError, TypeError):
#             return False, f"invalid_product_id_at_index_{idx}: '{pid_str}'", None

#         # Lookup product in DB or in-memory store
#         # Replace `get_product_by_id` with your actual lookup function
#         product = get_product_by_id(pid)
#         if not product:
#             return False, f"product_not_found_{pid}", None

#         # Extract and normalize quantity and unit_price from incoming item (fallback to product price)
#         try:
#             qty = int(it.get("quantity", 0) or 0)
#         except (ValueError, TypeError):
#             return False, f"invalid_quantity_at_index_{idx}", None
#         if qty <= 0:
#             return False, f"invalid_quantity_at_index_{idx}: {qty}", None

#         # Prefer explicit unit_price from client only if it's a valid number; otherwise use product.price
#         try:
#             unit_price = Decimal(str(it.get("unit_price"))) if it.get("unit_price") is not None else None
#             if unit_price is None or unit_price < 0:
#                 unit_price = Decimal(str(product.get("price", 0)))
#         except Exception:
#             unit_price = Decimal(str(product.get("price", 0)))

#         # Compute total price for the line
#         line_total = (unit_price * Decimal(qty)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
#         grand += line_total

#         resolved.append({
#             "product_id": pid,
#             "title": product.get("title") or product.get("name") or str(product.get("id")),
#             "unit_price": float(unit_price),
#             "quantity": qty,
#             "total_price": float(line_total)
#         })

#     grand_total = float(grand.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
#     return True, resolved, grand_total


# # def verify_and_resolve_items(items):
# #     """
# #     items: list of dicts {product_id, quantity, unit_price, total_price}
# #     Returns (ok, resolved_items_or_error, grand_total)
# #     """
# #     db = get_db()
# #     cur = db.cursor()
# #     resolved = []
# #     grand = Decimal("0.00")
# #     for it in items:
# #         pid = int(it.get("product_id"))
# #         qty = int(it.get("quantity") or 0)
# #         cur.execute("SELECT id, title, price, bulk_min_quantity, bulk_discount_price, stock FROM products WHERE id = ?", (pid,))
# #         row = cur.fetchone()
# #         if not row:
# #             return False, f"Product {pid} not found", None
# #         # check stock
# #         if row["stock"] is not None and row["stock"] < qty:
# #             return False, f"Insufficient stock for {row['title']}", None
# #         unit_price = Decimal(str(row["price"] or 0))
# #         if row["bulk_min_quantity"] and row["bulk_discount_price"]:
# #             try:
# #                 if qty >= int(row["bulk_min_quantity"]):
# #                     unit_price = Decimal(str(row["bulk_discount_price"]))
# #             except Exception:
# #                 pass
# #         total_price = unit_price * qty
# #         grand += total_price
# #         resolved.append({
# #             "product_id": pid,
# #             "title": row["title"],
# #             "quantity": qty,
# #             "unit_price": float(unit_price),
# #             "total_price": float(total_price)
# #         })
# #     return True, resolved, float(grand)

# def create_order_transaction(customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, items):
#     """
#     Verifies items and stock, inserts order and order_items, decrements stock atomically.
#     Returns (order_id, resolved_items) on success, or (None, error_message) on failure.
#     """
#     db = get_db()
#     cur = db.cursor()
#     try:
#         ok, resolved_or_error, grand = verify_and_resolve_items(items)
#         if not ok:
#             return None, resolved_or_error
#         # insert order
#         cur.execute("""
#             INSERT INTO orders (buyer_name, buyer_email, buyer_phone, event_date, event_type, guest_count, location, notes, grand_total, payment_status)
#             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
#         """, (customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, grand, "pending"))
#         oid = cur.lastrowid
#         # insert items and decrement stock
#         for it in resolved_or_error:
#             cur.execute("""
#                 INSERT INTO order_items (order_id, product_id, quantity, unit_price, total_price)
#                 VALUES (?, ?, ?, ?, ?)
#             """, (oid, it["product_id"], it["quantity"], it["unit_price"], it["total_price"]))
#             # decrement stock if not null
#             cur.execute("SELECT stock FROM products WHERE id = ? FOR UPDATE", (it["product_id"],))
#             r = cur.fetchone()
#             if r and r["stock"] is not None:
#                 new_stock = int(r["stock"]) - int(it["quantity"])
#                 if new_stock < 0:
#                     db.rollback()
#                     return None, f"Insufficient stock for product {it['product_id']}"
#                 cur.execute("UPDATE products SET stock = ? WHERE id = ?", (new_stock, it["product_id"]))
#         db.commit()
#         return oid, resolved_or_error
#     except sqlite3.OperationalError:
#         # SQLite does not support SELECT ... FOR UPDATE; fallback to simple check and update
#         try:
#             # re-run simpler transaction
#             cur.execute("BEGIN")
#             ok, resolved_or_error, grand = verify_and_resolve_items(items)
#             if not ok:
#                 cur.execute("ROLLBACK")
#                 return None, resolved_or_error
#             cur.execute("""
#                 INSERT INTO orders (buyer_name, buyer_email, buyer_phone, event_date, event_type, guest_count, location, notes, grand_total, payment_status)
#                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
#             """, (customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, grand, "pending"))
#             oid = cur.lastrowid
#             for it in resolved_or_error:
#                 cur.execute("""
#                     INSERT INTO order_items (order_id, product_id, quantity, unit_price, total_price)
#                     VALUES (?, ?, ?, ?, ?)
#                 """, (oid, it["product_id"], it["quantity"], it["unit_price"], it["total_price"]))
#                 cur.execute("SELECT stock FROM products WHERE id = ?", (it["product_id"],))
#                 r = cur.fetchone()
#                 if r and r["stock"] is not None:
#                     new_stock = int(r["stock"]) - int(it["quantity"])
#                     if new_stock < 0:
#                         cur.execute("ROLLBACK")
#                         return None, f"Insufficient stock for product {it['product_id']}"
#                     cur.execute("UPDATE products SET stock = ? WHERE id = ?", (new_stock, it["product_id"]))
#             cur.execute("COMMIT")
#             return oid, resolved_or_error
#         except Exception:
#             db.rollback()
#             logger.exception("Failed create_order_transaction fallback")
#             return None, "internal_error"
#     except Exception:
#         db.rollback()
#         logger.exception("Failed create_order_transaction")
#         return None, "internal_error"

# # ---------- Email sending ----------
# def send_order_email(order_id, to_email):
#     if not to_email:
#         return False
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
#     order = cur.fetchone()
#     cur.execute("SELECT oi.*, p.title FROM order_items oi LEFT JOIN products p ON p.id = oi.product_id WHERE oi.order_id = ?", (order_id,))
#     items = cur.fetchall()
#     if not order:
#         return False
#     subject = f"Order confirmation — #{order_id}"
#     lines = [f"Hello {order['buyer_name']},", "", f"Thank you for your booking. Reference: #{order_id}", "", "Order details:"]
#     for it in items:
#         lines.append(f"- {it['title']} x{it['quantity']} — {it['total_price']}")
#     lines += ["", f"Total: {order['grand_total']}", "", "We will contact you shortly.", "", "Best regards,", "Prime Events Solutions"]
#     try:
#         msg = Message(subject=subject, recipients=[to_email], body="\n".join(lines))
#         mail.send(msg)
#         return True
#     except Exception:
#         logger.exception("Failed to send order email")
#         return False

# # ---------- Stripe checkout creation ----------
# def create_stripe_checkout_session(order_id, resolved_items, success_url, cancel_url):
#     if not STRIPE_SECRET_KEY:
#         raise RuntimeError("Stripe not configured")
#     line_items = []
#     for it in resolved_items:
#         line_items.append({
#             "price_data": {
#                 "currency": "usd",
#                 "product_data": {"name": it.get("title", f"Product {it['product_id']}")},
#                 "unit_amount": int(Decimal(str(it["unit_price"])) * 100),
#             },
#             "quantity": int(it["quantity"]),
#         })
#     session = stripe.checkout.Session.create(
#         payment_method_types=["card"],
#         line_items=line_items,
#         mode="payment",
#         success_url=success_url,
#         cancel_url=cancel_url,
#         metadata={"order_id": str(order_id)}
#     )
#     return session

# # ---------- MPesa STK push skeleton ----------
# def mpesa_stk_push(phone, amount, account_reference, transaction_desc):
#     # Skeleton: implement OAuth and STK push per Safaricom docs
#     logger.info("MPesa STK push requested: phone=%s amount=%s", phone, amount)
#     return {"success": False, "error": "MPesa integration not configured. Implement OAuth and STK push per Safaricom docs."}

# # ---------- Admin auth decorator ----------
# def check_admin_auth(username, password):
#     return username == ADMIN_USER and password == ADMIN_PASS

# def admin_required(f):
#     @wraps(f)
#     def decorated(*args, **kwargs):
#         auth = request.authorization
#         if not auth or not check_admin_auth(auth.username, auth.password):
#             return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Admin Area"'})
#         return f(*args, **kwargs)
#     return decorated

# # ---------- Routes ----------
# # @app.route("/")
# # def index():
# #     products = fetch_all_products()
# #     featured = products[:4]
# #     return render_template("index.html", featured=featured)

# @app.route("/_debug/products")
# def _debug_products():
#     # Only enable in debug mode
#     if not app.debug:
#         abort(404)
#     prods = fetch_all_products()
#     out = []
#     for i, p in enumerate(prods[:20]):
#         if isinstance(p, dict):
#             out.append({"index": i, "type": "dict", "keys": list(p.keys()), "id": p.get("id"), "title": p.get("title")})
#         else:
#             out.append({"index": i, "type": str(type(p)), "repr": repr(p)})
#     return jsonify(out)


# @app.route("/")
# def index():
#     products = fetch_all_products()
#     # keep only items that are dict-like and have a truthy id
#     featured = [p for p in products[:4] if isinstance(p, dict) and p.get('id')]
#     # log any problematic items for debugging
#     bad = [p for p in products[:4] if not (isinstance(p, dict) and p.get('id'))]
#     if bad:
#         logger.warning("index: skipped featured items missing id: %s", bad)
#     return render_template("index.html", featured=featured)


# @app.route("/shop")
# def shop():
#     cat = request.args.get("category")
#     q = request.args.get("q")
#     products = fetch_all_products(category=cat, q=q)
#     all_products = fetch_all_products()
#     cats = sorted({p["category"] for p in all_products if p.get("category")})
#     categories = ["all"] + cats
#     active_category = cat or "all"
#     return render_template("shop.html", products=products, categories=categories, active_category=active_category)

# # @app.route("/shop")
# # def shop():
# #     cat = request.args.get("category")
# #     q = request.args.get("q")
# #     products = fetch_all_products(category=cat, q=q)
# #     all_products = fetch_all_products()
# #     cats = sorted({p["category"] for p in all_products if p.get("category")})
# #     categories = ["all"] + cats
# #     active_category = cat or "all"
# #     return render_template("shop.html", products=products, categories=categories, active_category=active_category)

# @app.route("/product/<int:product_id>")
# def product_detail(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         abort(404)
#     return render_template("product_detail.html", product=p)

# @app.route("/quote", methods=["GET", "POST"])
# def quote():
#     products = fetch_all_products()
#     if request.method == "GET":
#         return render_template("quote_form.html", products=products)
#     data = request.form.to_dict()
#     selections = []
#     grand_total = 0.0
#     items_for_db = []
#     for p in products:
#         qty = int(data.get(f"quantity_{p['id']}", 0) or 0)
#         if qty > 0:
#             total = float(p["price"]) * qty
#             selections.append({"product_id": p["id"], "title": p["title"], "quantity": qty, "unit": p.get("unit"), "unit_price": float(p["price"]), "total": total})
#             items_for_db.append({"product_id": p["id"], "quantity": qty, "unit_price": float(p["price"]), "total_price": total})
#             grand_total += total
#     client_name = data.get("client_name")
#     client_email = data.get("client_email")
#     client_phone = data.get("client_phone")
#     quotation_id = None
#     if client_name and (client_email or client_phone):
#         db = get_db()
#         cur = db.cursor()
#         cur.execute("INSERT INTO quotations (client_name, client_email, client_phone, grand_total) VALUES (?, ?, ?, ?)",
#                     (client_name, client_email, client_phone, grand_total))
#         qid = cur.lastrowid
#         for it in items_for_db:
#             cur.execute("INSERT INTO quotation_items (quotation_id, product_id, quantity, unit_price, total_price) VALUES (?, ?, ?, ?, ?)",
#                         (qid, it["product_id"], it["quantity"], it["unit_price"], it["total_price"]))
#         db.commit()
#         quotation_id = qid
#     return render_template("quote_result.html", selections=selections, grand_total=grand_total, quotation_id=quotation_id)

# @app.route("/cart")
# def cart():
#     return render_template("cart.html")

# from flask_wtf.csrf import validate_csrf
# from wtforms import ValidationError
# from flask import request, jsonify, session

# @app.route('/cart/add', methods=['POST'])
# def cart_add():
#     token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
#     try:
#         validate_csrf(token)
#     except ValidationError:
#         return jsonify({'success': False, 'message': 'Invalid CSRF token'}), 400

#     data = request.get_json() or {}
#     product_id = data.get('product_id')
#     quantity = int(data.get('quantity', 1))

#     cart = session.get('cart', {})
#     cart[product_id] = cart.get(product_id, 0) + quantity
#     session['cart'] = cart
#     count = sum(cart.values())

#     return jsonify({'success': True, 'count': count, 'message': 'Added to cart'})


# @app.route("/api/cart/save", methods=["POST"])
# def api_cart_save():
#     data = request.get_json() or {}
#     payload = data.get("items", [])
#     session_id = request.cookies.get("session") or None
#     user_id = None  # integrate with auth if you have it
#     save_server_cart(session_id=session_id, user_id=user_id, payload=payload)
#     return jsonify({"success": True})

# # @app.route("/checkout", methods=["GET", "POST"])
# # def checkout():
# #     if request.method == "GET":
# #         products = fetch_all_products()
# #         return render_template("checkout.html", products=products)
# #     data = request.get_json() or {}
# #     customer = data.get("customer_name", "").strip()
# #     contact_email = data.get("contact_email", "").strip()
# #     contact_phone = data.get("contact_phone", "").strip()
# #     event_date = data.get("event_date")
# #     event_type = data.get("event_type")
# #     guest_count = int(data.get("guest_count") or 0)
# #     location = data.get("location", "").strip()
# #     notes = data.get("notes", "").strip()
# #     items = data.get("items", [])
# #     if not customer or not (contact_email or contact_phone) or not items:
# #         return jsonify({"success": False, "error": "Missing required fields or empty cart"}), 400
# #     order_id, resolved_or_error = create_order_transaction(customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, items)
# #     if not order_id:
# #         return jsonify({"success": False, "error": resolved_or_error}), 400
# #     payment_method = data.get("payment_method")
# #     if payment_method == "stripe":
# #         success_url = url_for("order_confirmation", order_id=order_id, _external=True) + "?paid=true"
# #         cancel_url = url_for("checkout", _external=True) + "?canceled=1"
# #         try:
# #             session = create_stripe_checkout_session(order_id, resolved_or_error, success_url, cancel_url)
# #             return jsonify({"success": True, "checkout_url": session.url, "order_id": order_id})
# #         except Exception as e:
# #             logger.exception("Stripe session creation failed")
# #             return jsonify({"success": False, "error": "Stripe session creation failed"}), 500
# #     if payment_method == "mpesa":
# #         phone = contact_phone
# #         amount = sum(it["total_price"] for it in resolved_or_error) if isinstance(resolved_or_error, list) else 0
# #         mpesa_resp = mpesa_stk_push(phone, amount, account_reference=str(order_id), transaction_desc="Prime Events booking")
# #         if mpesa_resp.get("success"):
# #             return jsonify({"success": True, "order_id": order_id, "mpesa": mpesa_resp})
# #         else:
# #             return jsonify({"success": False, "error": mpesa_resp.get("error", "MPesa failed")}), 500
# #     # default offline: send confirmation email and return order id
# #     send_order_email(order_id, contact_email)
# #     return jsonify({"success": True, "order_id": order_id})

# from decimal import Decimal, ROUND_HALF_UP
# from flask import request, jsonify, render_template, url_for, current_app

# # --- Helper: normalize incoming items (client -> server) ---
# def _normalize_items(raw_items):
#     """
#     Convert raw client items into a normalized list.
#     Each item becomes a dict with product_id (string), title, unit_price (float),
#     quantity (int), total_price (float), unit, image.
#     """
#     normalized = []
#     if not isinstance(raw_items, (list, tuple)):
#         return normalized
#     for it in raw_items:
#         try:
#             pid = it.get("product_id") if isinstance(it, dict) else None
#             pid = "" if pid is None else str(pid).strip()
#             title = str(it.get("title") or it.get("name") or "")
#             unit_price = float(it.get("unit_price") if it.get("unit_price") is not None else it.get("price") or 0) or 0.0
#             quantity = int(it.get("quantity") or it.get("qty") or 0) or 0
#             total_price = float(it.get("total_price") if it.get("total_price") is not None else unit_price * quantity) or round(unit_price * quantity, 2)
#             normalized.append({
#                 "product_id": pid,
#                 "title": title,
#                 "unit_price": unit_price,
#                 "quantity": quantity,
#                 "total_price": total_price,
#                 "unit": it.get("unit") or "",
#                 "image": it.get("image") or ""
#             })
#         except Exception:
#             # skip malformed item
#             continue
#     return normalized

# # --- Helper: verify and resolve items against product store/DB ---
# def verify_and_resolve_items(items):
#     """
#     Validate product_id, quantity and resolve product details.
#     Returns (True, resolved_items, grand_total) on success
#             (False, error_message, None) on failure
#     resolved_items: list of dicts with numeric product_id, title, unit_price, quantity, total_price
#     """
#     resolved = []
#     if not isinstance(items, (list, tuple)):
#         return False, "invalid_items_payload", None

#     grand = Decimal("0.00")

#     for idx, it in enumerate(items):
#         if not isinstance(it, dict):
#             return False, f"invalid_item_at_index_{idx}", None

#         raw_pid = it.get("product_id")
#         if raw_pid is None:
#             return False, f"invalid_product_id_at_index_{idx}: null", None
#         pid_str = str(raw_pid).strip()
#         if pid_str == "" or pid_str.lower() == "null" or not pid_str.isdigit():
#             return False, f"invalid_product_id_at_index_{idx}: '{raw_pid}'", None

#         try:
#             pid = int(pid_str)
#         except Exception:
#             return False, f"invalid_product_id_at_index_{idx}: '{pid_str}'", None

#         # Lookup product - replace with your real DB lookup
#         product = get_product_by_id(pid)
#         if not product:
#             return False, f"product_not_found_{pid}", None

#         try:
#             qty = int(it.get("quantity") or it.get("qty") or 0)
#         except Exception:
#             return False, f"invalid_quantity_at_index_{idx}", None
#         if qty <= 0:
#             return False, f"invalid_quantity_at_index_{idx}: {qty}", None

#         # Prefer client unit_price only if valid, otherwise use product price
#         try:
#             unit_price = Decimal(str(it.get("unit_price"))) if it.get("unit_price") is not None else None
#             if unit_price is None or unit_price < 0:
#                 unit_price = Decimal(str(product.get("price", 0)))
#         except Exception:
#             unit_price = Decimal(str(product.get("price", 0)))

#         line_total = (unit_price * Decimal(qty)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
#         grand += line_total

#         resolved.append({
#             "product_id": pid,
#             "title": product.get("title") or product.get("name") or str(pid),
#             "unit_price": float(unit_price),
#             "quantity": qty,
#             "total_price": float(line_total)
#         })

#     grand_total = float(grand.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
#     return True, resolved, grand_total

# # --- Example stub for product lookup (replace with real DB call) ---
# def get_product_by_id(pid):
#     """
#     Replace this with your actual DB query.
#     Must return a dict with at least 'price' and 'title' or None if not found.
#     """
#     # Example in-memory sample (remove in production)
#     sample_products = {
#         1: {"id": 1, "title": "Service A", "price": 1500.0},
#         2: {"id": 2, "title": "Service B", "price": 2500.0},
#         3: {"id": 3, "title": "Service C", "price": 3500.0},
#     }
#     return sample_products.get(pid)

# # --- Create order transaction wrapper that uses verify_and_resolve_items ---
# def create_order_transaction(customer, contact_email, contact_phone,
#                              event_date, event_type, guest_count, location, notes, items):
#     """
#     Validate items and persist order. Returns (order_id, resolved_items_or_error)
#     On failure returns (None, error_message)
#     """
#     ok, resolved_or_error, grand = verify_and_resolve_items(items)
#     if not ok:
#         return None, resolved_or_error

#     # Persist order to DB (replace with your persistence logic)
#     try:
#         order_id = persist_order_to_db({
#             "customer": customer,
#             "contact_email": contact_email,
#             "contact_phone": contact_phone,
#             "event_date": event_date,
#             "event_type": event_type,
#             "guest_count": guest_count,
#             "location": location,
#             "notes": notes,
#             "items": resolved_or_error,
#             "total": grand
#         })
#     except Exception as e:
#         current_app.logger.exception("Failed to persist order")
#         return None, "order_persistence_failed"

#     return order_id, resolved_or_error

# # --- Example stub for persisting order (replace with real DB logic) ---
# def persist_order_to_db(order_data):
#     """
#     Replace with real DB insert. Return a new order id.
#     This stub returns a fake order id for testing.
#     """
#     # In production, insert into DB and return generated id
#     import time
#     return int(time.time())  # simple unique id for demo

# # --- The checkout route (GET + POST) ---
# @app.route("/checkout", methods=["GET", "POST"])
# def checkout():
#     # GET: render checkout page
#     if request.method == "GET":
#         products = fetch_all_products()  # keep existing behavior
#         return render_template("checkout.html", products=products)

#     # POST: expect JSON payload
#     try:
#         data = request.get_json(force=True, silent=True)
#         if not data:
#             current_app.logger.warning("Checkout called with empty or invalid JSON")
#             return jsonify({"success": False, "error": "invalid_json_payload"}), 400

#         # Basic fields
#         customer = (data.get("customer_name") or "").strip()
#         contact_email = (data.get("contact_email") or "").strip()
#         contact_phone = (data.get("contact_phone") or "").strip()
#         event_date = data.get("event_date")
#         event_type = data.get("event_type")
#         try:
#             guest_count = int(data.get("guest_count") or 0)
#         except Exception:
#             guest_count = 0
#         location = (data.get("location") or "").strip()
#         notes = (data.get("notes") or "").strip()

#         # Normalize items and compute totals
#         raw_items = data.get("items") or []
#         items = _normalize_items(raw_items)
#         subtotal = sum(Decimal(str(it["total_price"])) for it in items) if items else Decimal("0.00")
#         subtotal = subtotal.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

#         # Validation
#         if not customer:
#             return jsonify({"success": False, "error": "missing_customer_name"}), 400
#         if not (contact_email or contact_phone):
#             return jsonify({"success": False, "error": "missing_contact_info"}), 400
#         if not items:
#             return jsonify({"success": False, "error": "empty_cart"}), 400

#         # Early item-level validation: ensure product_id looks valid before creating order
#         for idx, it in enumerate(items):
#             raw_pid = it.get("product_id")
#             if raw_pid is None:
#                 return jsonify({"success": False, "error": f"invalid_product_id_at_index_{idx}: null"}), 400
#             pid_str = str(raw_pid).strip()
#             if pid_str == "" or pid_str.lower() == "null" or not pid_str.isdigit():
#                 return jsonify({"success": False, "error": f"invalid_product_id_at_index_{idx}: '{raw_pid}'"}), 400

#         # Log payload for debugging (sanitize in production)
#         current_app.logger.info("Checkout payload received: customer=%s phone=%s items=%d subtotal=%s",
#                                 customer, contact_phone, len(items), str(subtotal))

#         # Create order transaction (use your existing function)
#         order_id, resolved_or_error = create_order_transaction(
#             customer, contact_email, contact_phone,
#             event_date, event_type, guest_count, location, notes, items
#         )

#         if not order_id:
#             current_app.logger.warning("Order creation failed: %s", resolved_or_error)
#             return jsonify({"success": False, "error": resolved_or_error}), 400

#         # Payment handling (stripe / mpesa / offline)
#         payment_method = (data.get("payment_method") or "").lower()

#         if payment_method == "stripe":
#             success_url = url_for("order_confirmation", order_id=order_id, _external=True) + "?paid=true"
#             cancel_url = url_for("checkout", _external=True) + "?canceled=1"
#             try:
#                 session = create_stripe_checkout_session(order_id, resolved_or_error, success_url, cancel_url)
#                 return jsonify({"success": True, "checkout_url": session.url, "order_id": order_id}), 200
#             except Exception:
#                 current_app.logger.exception("Stripe session creation failed for order %s", order_id)
#                 return jsonify({"success": False, "error": "stripe_session_creation_failed"}), 500

#         if payment_method == "mpesa":
#             phone = contact_phone
#             try:
#                 amount = Decimal("0.00")
#                 if isinstance(resolved_or_error, list):
#                     amount = sum(Decimal(str(it.get("total_price", 0))) for it in resolved_or_error)
#                 else:
#                     amount = subtotal
#                 amount = float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
#             except Exception:
#                 amount = float(subtotal)
#             try:
#                 mpesa_resp = mpesa_stk_push(phone, amount, account_reference=str(order_id),
#                                            transaction_desc="Prime Events booking")
#             except Exception:
#                 current_app.logger.exception("Mpesa STK push failed for order %s", order_id)
#                 return jsonify({"success": False, "error": "mpesa_request_failed"}), 500

#             if mpesa_resp.get("success"):
#                 return jsonify({"success": True, "order_id": order_id, "mpesa": mpesa_resp}), 200
#             else:
#                 current_app.logger.warning("Mpesa response error for order %s: %s", order_id, mpesa_resp)
#                 return jsonify({"success": False, "error": mpesa_resp.get("error", "mpesa_failed")}), 500

#         # Default offline flow: send confirmation email and return order id
#         try:
#             send_order_email(order_id, contact_email)
#         except Exception:
#             current_app.logger.exception("Failed to send order email for order %s", order_id)

#         return jsonify({"success": True, "order_id": order_id}), 200

#     except Exception as exc:
#         current_app.logger.exception("Checkout failed with unexpected error")
#         return jsonify({"success": False, "error": "internal_error", "detail": str(exc)}), 500


# @app.route("/order/confirmation/<int:order_id>")
# def order_confirmation(order_id):
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
#     order = cur.fetchone()
#     if not order:
#         abort(404)
#     cur.execute("SELECT oi.*, p.title FROM order_items oi LEFT JOIN products p ON p.id = oi.product_id WHERE oi.order_id = ?", (order_id,))
#     items = cur.fetchall()
#     return render_template("order_confirmation.html", order=order, items=items)

# @app.route("/order/<int:product_id>", methods=["GET", "POST"])
# def order(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         abort(404)
#     if request.method == "GET":
#         return render_template("order_form.html", product=p)
#     data = request.form.to_dict()
#     name = (data.get("buyer_name") or "").strip()
#     phone = (data.get("buyer_phone") or "").strip()
#     email = (data.get("buyer_email") or "").strip()
#     try:
#         quantity = int(data.get("quantity") or 1)
#     except Exception:
#         quantity = 1
#     address = data.get("address") or ""
#     notes = data.get("notes") or ""
#     if not name or not phone or quantity < 1:
#         flash("Please fill required fields", "danger")
#         return redirect(url_for("order", product_id=product_id))
#     # simple single-product order (legacy)
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("INSERT INTO orders (buyer_name, buyer_email, buyer_phone, location, notes, grand_total) VALUES (?, ?, ?, ?, ?, ?)",
#                 (name, email, phone, address, notes, float(p["price"]) * quantity))
#     oid = cur.lastrowid
#     cur.execute("INSERT INTO order_items (order_id, product_id, quantity, unit_price, total_price) VALUES (?, ?, ?, ?, ?)",
#                 (oid, product_id, quantity, float(p["price"]), float(p["price"]) * quantity))
#     # decrement stock if present
#     if p.get("stock") is not None:
#         new_stock = (p.get("stock") or 0) - quantity
#         if new_stock < 0:
#             flash("Insufficient stock", "danger")
#             return redirect(url_for("product_detail", product_id=product_id))
#         cur.execute("UPDATE products SET stock = ? WHERE id = ?", (new_stock, product_id))
#     db.commit()
#     flash(f"Order placed (ID: {oid}). We will contact you shortly.", "success")
#     return redirect(url_for("product_detail", product_id=product_id))

# @app.route("/contact", methods=["GET", "POST"])
# def contact():
#     if request.method == "GET":
#         return render_template("contact.html")
#     name = (request.form.get("name") or "").strip()
#     email = (request.form.get("email") or "").strip()
#     phone = (request.form.get("phone") or "").strip()
#     message = (request.form.get("message") or "").strip()
#     subject = (request.form.get("subject") or "Website contact").strip()
#     if not name or not email or not message:
#         flash("Please fill in the required fields.", "danger")
#         return redirect(url_for("contact"))
#     logger.info("Contact form from %s <%s> phone=%s subject=%s message=%s", name, email, phone, subject, message)
#     flash("Message sent — thank you!", "success")
#     return redirect(url_for("contact"))

# # ---------- Admin routes ----------
# @app.route("/admin/product/<int:product_id>/stock", methods=["POST"])
# @admin_required
# def admin_update_stock(product_id):
#     try:
#         new_stock = int(request.form.get("stock") or 0)
#     except Exception:
#         new_stock = 0
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("UPDATE products SET stock = ? WHERE id = ?", (new_stock, product_id))
#     db.commit()
#     return redirect(url_for("admin_product_list"))

# @app.route("/admin/products")
# @admin_required
# def admin_product_list():
#     products = fetch_all_products()
#     return render_template("admin/products.html", products=products)

# @app.route("/admin/orders")
# @admin_required
# def admin_orders():
#     db = get_db()
#     cur = db.cursor()
#     cur.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT 200")
#     orders = cur.fetchall()
#     return render_template("admin/orders.html", orders=orders)

# @app.route("/admin/order/<int:order_id>", methods=["GET", "POST"])
# @admin_required
# def admin_order_detail(order_id):
#     db = get_db()
#     cur = db.cursor()
#     if request.method == "POST":
#         status = request.form.get("payment_status")
#         cur.execute("UPDATE orders SET payment_status = ? WHERE id = ?", (status, order_id))
#         db.commit()
#     cur.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
#     order = cur.fetchone()
#     cur.execute("SELECT oi.*, p.title FROM order_items oi LEFT JOIN products p ON p.id = oi.product_id WHERE oi.order_id = ?", (order_id,))
#     items = cur.fetchall()
#     return render_template("admin/order_detail.html", order=order, items=items)

# # ---------- Stripe webhook ----------
# @app.route("/webhook/stripe", methods=["POST"])
# def stripe_webhook():
#     payload = request.data
#     sig_header = request.headers.get("stripe-signature")
#     endpoint_secret = STRIPE_WEBHOOK_SECRET
#     if not endpoint_secret:
#         # If not configured, accept and return 200 (for local testing)
#         return "", 200
#     try:
#         event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)
#     except Exception:
#         logger.exception("Stripe webhook error")
#         return "", 400
#     if event["type"] == "checkout.session.completed":
#         session = event["data"]["object"]
#         order_id = session.get("metadata", {}).get("order_id")
#         if order_id:
#             db = get_db()
#             cur = db.cursor()
#             cur.execute("UPDATE orders SET payment_status = 'paid' WHERE id = ?", (order_id,))
#             db.commit()
#             cur.execute("SELECT buyer_email FROM orders WHERE id = ?", (order_id,))
#             r = cur.fetchone()
#             if r and r["buyer_email"]:
#                 send_order_email(order_id, r["buyer_email"])
#     return "", 200

# # informational pages
# @app.route('/about')
# def about():
#     return render_template('about.html')

# @app.route('/terms')
# def terms():
#     return render_template('terms.html')

# @app.route('/privacy')
# def privacy():
#     return render_template('privacy.html')


# # ---------- Run ----------
# if __name__ == "__main__":
#     # For local dev
#     app.run(debug=True, host="0.0.0.0", port=int(os.getenv("PORT", 5000)))




# from flask import Flask, render_template, request, jsonify, abort, url_for, flash, redirect
# import pymysql
# from pymysql.cursors import DictCursor
# import os
# import logging

# app = Flask(__name__)
# app.secret_key = os.getenv('FLASK_SECRET', 'dev-secret')
# logging.basicConfig(level=logging.INFO)
# logger = logging.getLogger(__name__)

# # --- DB config (use env vars in production) ---
# DB_CONFIG = {
#     "host": os.getenv("DB_HOST", "localhost"),
#     "user": os.getenv("DB_USER", "prime_user"),
#     "password": os.getenv("DB_PASS", "StrongPass"),
#     "database": os.getenv("DB_NAME", "prime_events"),
#     "cursorclass": DictCursor,
#     "charset": "utf8mb4",
#     "autocommit": False
# }

# def get_db():
#     return pymysql.connect(**DB_CONFIG)


# # --- Product seed helper (paste near other DB helpers in app.py) ---
# PRODUCTS_SEED = [
#     ("catering","Catering Excellence",20000,"per event","catering.jpeg",
#      "Delicious menus tailored to every occasion.",
#      "Customized catering services for weddings, corporate events and private parties", None, None),

#     ("tents","Small Tent (30–50 guests)",5000,"per tent","tent_small.jpeg",
#      "Perfect for intimate gatherings.","Compact tent suitable for small family events",3,4500),

#     ("tents","Large Tent (100–300 guests)",15000,"per tent","tent_large.jpeg",
#      "Spacious and elegant.","Large tent ideal for weddings and corporate functions",2,14000),

#     ("tents","Extra-Large Tent (500+ guests)",30000,"per tent","tent_xlarge.jpeg",
#      "Massive coverage for grand events.","Extra-large tent for festivals and mega events",2,28000),

#     ("chairs","Plastic Chair",50,"per chair","chair_plastic.jpeg",
#      "Affordable and practical.","Durable plastic chairs",100,40),

#     ("chairs","Banquet Chair",150,"per chair","chair_banquet.jpeg",
#      "Elegant seating for formal occasions.","Padded banquet chairs",50,120),

#     ("chairs","VIP Chair",300,"per chair","chair_vip.jpeg",
#      "Premium seating for distinguished guests.","Luxurious VIP chairs",20,250),

#     ("public_address","Public Address Systems",8000,"per event","pa_system.jpeg",
#      "Clear sound for speeches and music.","Professional PA systems", None, None)
# ]

# def seed_products():
#     """
#     Insert seed products into the products table if they don't already exist.
#     Run once from the same venv as Flask:
#       python -c "from app import seed_products; seed_products()"
#     """
#     db = None
#     try:
#         db = get_db()
#         cur = db.cursor()
#         inserted = 0
#         for row in PRODUCTS_SEED:
#             category, title, price, unit, image, excerpt, description, bulk_min, bulk_price = row

#             # Check if product with same title already exists
#             cur.execute("SELECT id FROM products WHERE title = %s LIMIT 1", (title,))
#             if cur.fetchone():
#                 continue

#             cur.execute(
#                 """
#                 INSERT INTO products
#                 (category, title, price, unit, image, excerpt, description, bulk_min_quantity, bulk_discount_price)
#                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
#                 """,
#                 (category, title, price, unit, image, excerpt, description, bulk_min, bulk_price)
#             )
#             inserted += 1

#         db.commit()
#         cur.close()
#         print(f"Seed complete. Inserted {inserted} new products.")
#     except Exception as e:
#         if db:
#             db.rollback()
#         print("Seed failed:", e)
#     finally:
#         if db:
#             db.close()


# # --- Bulk pricing helper ---
# def calculate_price_from_row(row, quantity):
#     unit_price = float(row.get('price') or 0)
#     if row.get('bulk_min_quantity') and row.get('bulk_discount_price'):
#         try:
#             if int(quantity) >= int(row['bulk_min_quantity']):
#                 unit_price = float(row['bulk_discount_price'])
#         except Exception:
#             pass
#     return unit_price * int(quantity), unit_price

# # --- Product helpers ---
# def fetch_all_products(category=None, q=None):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         sql = "SELECT * FROM products"
#         params = []
#         where = []
#         if category and category.lower() not in ('all', ''):
#             where.append("category = %s")
#             params.append(category)
#         if q:
#             where.append("(title LIKE %s OR excerpt LIKE %s OR description LIKE %s)")
#             like = f"%{q}%"
#             params.extend([like, like, like])
#         if where:
#             sql += " WHERE " + " AND ".join(where)
#         sql += " ORDER BY id DESC"
#         cur.execute(sql, params)
#         return cur.fetchall()
#     finally:
#         db.close()

# def fetch_product_by_id(product_id):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute("SELECT * FROM products WHERE id = %s", (product_id,))
#         return cur.fetchone()
#     finally:
#         db.close()


# # --- Quotation / Order DB operations (existing) ---
# def insert_quotation(client_name, client_email, client_phone, grand_total, items):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute(
#             "INSERT INTO quotations (client_name, client_email, client_phone, grand_total) VALUES (%s,%s,%s,%s)",
#             (client_name, client_email, client_phone, grand_total)
#         )
#         qid = cur.lastrowid
#         for it in items:
#             cur.execute(
#                 "INSERT INTO quotation_items (quotation_id, product_id, quantity, unit_price, total_price) VALUES (%s,%s,%s,%s,%s)",
#                 (qid, it['product_id'], it['quantity'], it['unit_price'], it['total_price'])
#             )
#         db.commit()
#         return qid
#     except Exception:
#         db.rollback()
#         logger.exception("Failed to insert quotation")
#         return None
#     finally:
#         db.close()

# def insert_order(product_id, name, phone, email, quantity, address, notes):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute(
#             "INSERT INTO orders (product_id, buyer_name, buyer_phone, buyer_email, quantity, address, notes) VALUES (%s,%s,%s,%s,%s,%s,%s)",
#             (product_id, name, phone, email, quantity, address, notes)
#         )
#         oid = cur.lastrowid
#         db.commit()
#         return oid
#     except Exception:
#         db.rollback()
#         logger.exception("Failed to insert order")
#         return None
#     finally:
#         db.close()


# # --- New DB helpers for order items and checkout ---
# def insert_order_with_items(customer, event_date, event_type, guest_count, location, notes, items, contact_email, contact_phone):
#     """
#     Insert a full order and its items. `items` is a list of dicts:
#       {product_id, quantity, unit_price, total_price}
#     Returns order id or None on failure.
#     """
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute(
#             "INSERT INTO orders (buyer_name, buyer_email, buyer_phone, event_date, event_type, guest_count, location, notes, grand_total) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
#             (customer, contact_email, contact_phone, event_date, event_type, guest_count, location, notes, sum(i['total_price'] for i in items))
#         )
#         oid = cur.lastrowid
#         for it in items:
#             cur.execute(
#                 "INSERT INTO order_items (order_id, product_id, quantity, unit_price, total_price) VALUES (%s,%s,%s,%s,%s)",
#                 (oid, it['product_id'], it['quantity'], it['unit_price'], it['total_price'])
#             )
#         db.commit()
#         return oid
#     except Exception:
#         if db:
#             db.rollback()
#         logger.exception("Failed to insert order with items")
#         return None
#     finally:
#         if db:
#             db.close()


# # --- Routes ---
# @app.route('/')
# def index():
#     products = fetch_all_products()
#     featured = products[:4] if products else []
#     return render_template('index.html', title="Prime Events Solutions", featured=featured)

# @app.route('/shop')
# def shop():
#     cat = request.args.get('category')
#     q = request.args.get('q')
#     products = fetch_all_products(category=cat, q=q)
#     all_products = fetch_all_products()
#     cats = sorted({p['category'] for p in all_products if p.get('category')})
#     categories = ['all'] + cats
#     active_category = cat or 'all'
#     return render_template('shop.html', products=products, categories=categories, active_category=active_category)

# @app.route('/product/<int:product_id>')
# def product_detail(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         abort(404)
#     return render_template('product_detail.html', product=p)

# @app.route('/quote', methods=['GET', 'POST'])
# def quote():
#     products = fetch_all_products()
#     if request.method == 'GET':
#         return render_template('quote_form.html', products=products)

#     data = request.form.to_dict()
#     selections = []
#     grand_total = 0.0
#     items_for_db = []

#     for p in products:
#         qty = int(data.get(f'quantity_{p["id"]}', 0) or 0)
#         if qty > 0:
#             total, unit_price = calculate_price_from_row(p, qty)
#             selections.append({
#                 "product_id": p['id'],
#                 "title": p['title'],
#                 "quantity": qty,
#                 "unit": p.get('unit'),
#                 "unit_price": unit_price,
#                 "total": total
#             })
#             items_for_db.append({
#                 "product_id": p['id'],
#                 "quantity": qty,
#                 "unit_price": unit_price,
#                 "total_price": total
#             })
#             grand_total += total

#     client_name = data.get('client_name')
#     client_email = data.get('client_email')
#     client_phone = data.get('client_phone')
#     quotation_id = None
#     if client_name and (client_email or client_phone):
#         quotation_id = insert_quotation(client_name, client_email, client_phone, grand_total, items_for_db)

#     return render_template('quote_result.html', selections=selections, grand_total=grand_total, quotation_id=quotation_id)

# # --- Cart page (client-side cart) ---
# @app.route('/cart')
# def cart():
#     # cart is client-side; server only renders the page
#     return render_template('cart.html')

# # --- Checkout page (GET shows form; POST receives order payload) ---
# @app.route('/checkout', methods=['GET', 'POST'])
# def checkout():
#     if request.method == 'GET':
#         # Provide products for client-side price lookup if needed
#         products = fetch_all_products()
#         return render_template('checkout.html', products=products)

#     # POST: expect JSON payload from client with order details
#     data = request.get_json() or {}
#     customer = data.get('customer_name', '').strip()
#     contact_email = data.get('contact_email', '').strip()
#     contact_phone = data.get('contact_phone', '').strip()
#     event_date = data.get('event_date')
#     event_type = data.get('event_type')
#     guest_count = int(data.get('guest_count') or 0)
#     location = data.get('location', '').strip()
#     notes = data.get('notes', '').strip()
#     items = data.get('items', [])  # list of {product_id, quantity, unit_price, total_price}

#     # Basic validation
#     if not customer or not (contact_email or contact_phone) or not items:
#         return jsonify({'success': False, 'error': 'Missing required fields or empty cart'}), 400

#     order_id = insert_order_with_items(customer, event_date, event_type, guest_count, location, notes, items, contact_email, contact_phone)
#     if not order_id:
#         return jsonify({'success': False, 'error': 'Failed to create order'}), 500

#     return jsonify({'success': True, 'order_id': order_id})

# # --- Order confirmation route (server-rendered) ---
# @app.route('/order/confirmation/<int:order_id>')
# def order_confirmation(order_id):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute("SELECT * FROM orders WHERE id = %s", (order_id,))
#         order = cur.fetchone()
#         if not order:
#             abort(404)
#         cur.execute("SELECT oi.*, p.title FROM order_items oi LEFT JOIN products p ON p.id = oi.product_id WHERE oi.order_id = %s", (order_id,))
#         items = cur.fetchall()
#         return render_template('order_confirmation.html', order=order, items=items)
#     finally:
#         db.close()

# @app.route('/order/<int:product_id>', methods=['GET', 'POST'])
# def order(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         abort(404)
#     if request.method == 'GET':
#         return render_template('order_form.html', product=p)

#     data = request.form.to_dict()
#     name = (data.get('buyer_name') or '').strip()
#     phone = (data.get('buyer_phone') or '').strip()
#     email = (data.get('buyer_email') or '').strip()
#     try:
#         quantity = int(data.get('quantity') or 1)
#     except Exception:
#         quantity = 1
#     address = data.get('address') or ''
#     notes = data.get('notes') or ''

#     if not name or not phone or quantity < 1:
#         flash('Please fill required fields', 'danger')
#         return redirect(url_for('order', product_id=product_id))

#     order_id = insert_order(product_id, name, phone, email, quantity, address, notes)
#     if not order_id:
#         flash('Failed to place order. Try again later.', 'danger')
#         return redirect(url_for('order', product_id=product_id))

#     flash(f'Order placed (ID: {order_id}). We will contact you shortly.', 'success')
#     return redirect(url_for('product_detail', product_id=product_id))

# @app.route('/contact', methods=['GET','POST'])
# def contact():
#     if request.method == 'GET':
#         return render_template('contact.html')
#     name = (request.form.get('name') or '').strip()
#     email = (request.form.get('email') or '').strip()
#     phone = (request.form.get('phone') or '').strip()
#     message = (request.form.get('message') or '').strip()
#     subject = (request.form.get('subject') or 'Website contact').strip()

#     if not name or not email or not message:
#         flash('Please fill in the required fields.', 'danger')
#         return redirect(url_for('contact'))

#     logger.info("Contact form from %s <%s> phone=%s subject=%s message=%s", name, email, phone, subject, message)
#     flash('Message sent — thank you!', 'success')
#     return redirect(url_for('contact'))

# # --- Static informational pages: About, Terms, Privacy ---
# @app.route('/about')
# def about():
#     return render_template('about.html')

# @app.route('/terms')
# def terms():
#     return render_template('terms.html')

# @app.route('/privacy')
# def privacy():
#     return render_template('privacy.html')

# # --- API endpoints (optional) ---
# @app.route('/api/products')
# def api_products():
#     return jsonify(fetch_all_products())

# @app.route('/api/product/<int:product_id>')
# def api_product(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         return jsonify({'error': 'not found'}), 404
#     return jsonify(p)

# # --- Run ---
# if __name__ == '__main__':
#     app.run(debug=True, host='0.0.0.0', port=int(os.getenv('PORT', 5000)))



# from flask import Flask, render_template, request, jsonify, abort, url_for, flash, redirect
# import pymysql
# from pymysql.cursors import DictCursor
# import os
# import logging

# app = Flask(__name__)
# app.secret_key = os.getenv('FLASK_SECRET', 'dev-secret')
# logging.basicConfig(level=logging.INFO)
# logger = logging.getLogger(__name__)

# # --- DB config (use env vars in production) ---


# DB_CONFIG = {
#     "host": os.getenv("DB_HOST", "localhost"),   # try 127.0.0.1 if socket issues
#     "user": os.getenv("DB_USER", "prime_user"),
#     "password": os.getenv("DB_PASS", "StrongPass"),
#     "database": os.getenv("DB_NAME", "prime_events"),
#     "cursorclass": DictCursor,
#     "charset": "utf8mb4",
#     "autocommit": False
# }


# def get_db():
#     return pymysql.connect(**DB_CONFIG)


# # --- Product seed helper (paste near other DB helpers in app.py) ---
# PRODUCTS_SEED = [
#     ("catering","Catering Excellence",20000,"per event","catering.jpeg",
#      "Delicious menus tailored to every occasion.",
#      "Customized catering services for weddings, corporate events and private parties", None, None),

#     ("tents","Small Tent (30–50 guests)",5000,"per tent","tent_small.jpeg",
#      "Perfect for intimate gatherings.","Compact tent suitable for small family events",3,4500),

#     ("tents","Large Tent (100–300 guests)",15000,"per tent","tent_large.jpeg",
#      "Spacious and elegant.","Large tent ideal for weddings and corporate functions",2,14000),

#     ("tents","Extra-Large Tent (500+ guests)",30000,"per tent","tent_xlarge.jpeg",
#      "Massive coverage for grand events.","Extra-large tent for festivals and mega events",2,28000),

#     ("chairs","Plastic Chair",50,"per chair","chair_plastic.jpeg",
#      "Affordable and practical.","Durable plastic chairs",100,40),

#     ("chairs","Banquet Chair",150,"per chair","chair_banquet.jpeg",
#      "Elegant seating for formal occasions.","Padded banquet chairs",50,120),

#     ("chairs","VIP Chair",300,"per chair","chair_vip.jpeg",
#      "Premium seating for distinguished guests.","Luxurious VIP chairs",20,250),

#     ("public_address","Public Address Systems",8000,"per event","pa_system.jpeg",
#      "Clear sound for speeches and music.","Professional PA systems", None, None)
# ]

# def seed_products():
#     """
#     Insert seed products into the products table if they don't already exist.
#     Run once from the same venv as Flask:
#       python -c "from app import seed_products; seed_products()"
#     """
#     db = None
#     try:
#         db = get_db()
#         cur = db.cursor()
#         inserted = 0
#         for row in PRODUCTS_SEED:
#             category, title, price, unit, image, excerpt, description, bulk_min, bulk_price = row

#             # Check if product with same title already exists
#             cur.execute("SELECT id FROM products WHERE title = %s LIMIT 1", (title,))
#             if cur.fetchone():
#                 continue

#             cur.execute(
#                 """
#                 INSERT INTO products
#                 (category, title, price, unit, image, excerpt, description, bulk_min_quantity, bulk_discount_price)
#                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
#                 """,
#                 (category, title, price, unit, image, excerpt, description, bulk_min, bulk_price)
#             )
#             inserted += 1

#         db.commit()
#         cur.close()
#         print(f"Seed complete. Inserted {inserted} new products.")
#     except Exception as e:
#         if db:
#             db.rollback()
#         print("Seed failed:", e)
#     finally:
#         if db:
#             db.close()


# # --- Bulk pricing helper ---
# def calculate_price_from_row(row, quantity):
#     unit_price = float(row.get('price') or 0)
#     if row.get('bulk_min_quantity') and row.get('bulk_discount_price'):
#         try:
#             if int(quantity) >= int(row['bulk_min_quantity']):
#                 unit_price = float(row['bulk_discount_price'])
#         except Exception:
#             pass
#     return unit_price * int(quantity), unit_price

# # --- Product helpers ---
# def fetch_all_products(category=None, q=None):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         sql = "SELECT * FROM products"
#         params = []
#         where = []
#         if category and category.lower() not in ('all', ''):
#             where.append("category = %s")
#             params.append(category)
#         if q:
#             where.append("(title LIKE %s OR excerpt LIKE %s OR description LIKE %s)")
#             like = f"%{q}%"
#             params.extend([like, like, like])
#         if where:
#             sql += " WHERE " + " AND ".join(where)
#         sql += " ORDER BY id DESC"
#         cur.execute(sql, params)
#         return cur.fetchall()
#     finally:
#         db.close()

# def fetch_product_by_id(product_id):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute("SELECT * FROM products WHERE id = %s", (product_id,))
#         return cur.fetchone()
#     finally:
#         db.close()

# # --- Quotation / Order DB operations ---
# def insert_quotation(client_name, client_email, client_phone, grand_total, items):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute(
#             "INSERT INTO quotations (client_name, client_email, client_phone, grand_total) VALUES (%s,%s,%s,%s)",
#             (client_name, client_email, client_phone, grand_total)
#         )
#         qid = cur.lastrowid
#         for it in items:
#             cur.execute(
#                 "INSERT INTO quotation_items (quotation_id, product_id, quantity, unit_price, total_price) VALUES (%s,%s,%s,%s,%s)",
#                 (qid, it['product_id'], it['quantity'], it['unit_price'], it['total_price'])
#             )
#         db.commit()
#         return qid
#     except Exception:
#         db.rollback()
#         logger.exception("Failed to insert quotation")
#         return None
#     finally:
#         db.close()

# def insert_order(product_id, name, phone, email, quantity, address, notes):
#     db = get_db()
#     try:
#         cur = db.cursor()
#         cur.execute(
#             "INSERT INTO orders (product_id, buyer_name, buyer_phone, buyer_email, quantity, address, notes) VALUES (%s,%s,%s,%s,%s,%s,%s)",
#             (product_id, name, phone, email, quantity, address, notes)
#         )
#         oid = cur.lastrowid
#         db.commit()
#         return oid
#     except Exception:
#         db.rollback()
#         logger.exception("Failed to insert order")
#         return None
#     finally:
#         db.close()

# # --- Routes ---
# @app.route('/')
# def index():
#     products = fetch_all_products()
#     featured = products[:4] if products else []
#     return render_template('index.html', title="Prime Events Solutions", featured=featured)

# @app.route('/shop')
# def shop():
#     cat = request.args.get('category')
#     q = request.args.get('q')
#     products = fetch_all_products(category=cat, q=q)
#     all_products = fetch_all_products()
#     cats = sorted({p['category'] for p in all_products if p.get('category')})
#     categories = ['all'] + cats
#     active_category = cat or 'all'
#     return render_template('shop.html', products=products, categories=categories, active_category=active_category)

# @app.route('/product/<int:product_id>')
# def product_detail(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         abort(404)
#     return render_template('product_detail.html', product=p)

# @app.route('/quote', methods=['GET', 'POST'])
# def quote():
#     products = fetch_all_products()
#     if request.method == 'GET':
#         return render_template('quote_form.html', products=products)

#     data = request.form.to_dict()
#     selections = []
#     grand_total = 0.0
#     items_for_db = []

#     for p in products:
#         qty = int(data.get(f'quantity_{p["id"]}', 0) or 0)
#         if qty > 0:
#             total, unit_price = calculate_price_from_row(p, qty)
#             selections.append({
#                 "product_id": p['id'],
#                 "title": p['title'],
#                 "quantity": qty,
#                 "unit": p.get('unit'),
#                 "unit_price": unit_price,
#                 "total": total
#             })
#             items_for_db.append({
#                 "product_id": p['id'],
#                 "quantity": qty,
#                 "unit_price": unit_price,
#                 "total_price": total
#             })
#             grand_total += total

#     client_name = data.get('client_name')
#     client_email = data.get('client_email')
#     client_phone = data.get('client_phone')
#     quotation_id = None
#     if client_name and (client_email or client_phone):
#         quotation_id = insert_quotation(client_name, client_email, client_phone, grand_total, items_for_db)

#     return render_template('quote_result.html', selections=selections, grand_total=grand_total, quotation_id=quotation_id)

# @app.route('/order/<int:product_id>', methods=['GET', 'POST'])
# def order(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         abort(404)
#     if request.method == 'GET':
#         return render_template('order_form.html', product=p)

#     data = request.form.to_dict()
#     name = (data.get('buyer_name') or '').strip()
#     phone = (data.get('buyer_phone') or '').strip()
#     email = (data.get('buyer_email') or '').strip()
#     try:
#         quantity = int(data.get('quantity') or 1)
#     except Exception:
#         quantity = 1
#     address = data.get('address') or ''
#     notes = data.get('notes') or ''

#     if not name or not phone or quantity < 1:
#         flash('Please fill required fields', 'danger')
#         return redirect(url_for('order', product_id=product_id))

#     order_id = insert_order(product_id, name, phone, email, quantity, address, notes)
#     if not order_id:
#         flash('Failed to place order. Try again later.', 'danger')
#         return redirect(url_for('order', product_id=product_id))

#     flash(f'Order placed (ID: {order_id}). We will contact you shortly.', 'success')
#     return redirect(url_for('product_detail', product_id=product_id))

# @app.route('/contact', methods=['GET','POST'])
# def contact():
#     if request.method == 'GET':
#         return render_template('contact.html')
#     name = (request.form.get('name') or '').strip()
#     email = (request.form.get('email') or '').strip()
#     phone = (request.form.get('phone') or '').strip()
#     message = (request.form.get('message') or '').strip()
#     subject = (request.form.get('subject') or 'Website contact').strip()

#     if not name or not email or not message:
#         flash('Please fill in the required fields.', 'danger')
#         return redirect(url_for('contact'))

#     logger.info("Contact form from %s <%s> phone=%s subject=%s message=%s", name, email, phone, subject, message)
#     flash('Message sent — thank you!', 'success')
#     return redirect(url_for('contact'))

# # --- API endpoints (optional) ---
# @app.route('/api/products')
# def api_products():
#     return jsonify(fetch_all_products())

# @app.route('/api/product/<int:product_id>')
# def api_product(product_id):
#     p = fetch_product_by_id(product_id)
#     if not p:
#         return jsonify({'error': 'not found'}), 404
#     return jsonify(p)

# # --- Run ---
# if __name__ == '__main__':
#     app.run(debug=True, host='0.0.0.0', port=int(os.getenv('PORT', 5000)))





#  INSERT INTO products (category, title, price, unit, image, excerpt, description, bulk_min_quantity, bulk_discount_price)
# VALUES
# ('catering','Catering Excellence',20000,'per event','catering.jpeg','Delicious menus tailored to every occasion.','Customized catering services for weddings, corporate events and private parties', NULL, NULL),
# ('tents','Small Tent (30–50 guests)',5000,'per tent','tent_small.jpeg','Perfect for intimate gatherings.','Compact tent suitable for small family events',3,4500),
# ('tents','Large Tent (100–300 guests)',15000,'per tent','tent_large.jpeg','Spacious and elegant.','Large tent ideal for weddings and corporate functions',2,14000),
# ('tents','Extra-Large Tent (500+ guests)',30000,'per tent','tent_xlarge.jpeg','Massive coverage for grand events.','Extra-large tent for festivals and mega events',2,28000),
# ('chairs','Plastic Chair',50,'per chair','chair_plastic.jpeg','Affordable and practical.','Durable plastic chairs',100,40),
# ('chairs','Banquet Chair',150,'per chair','chair_banquet.jpeg','Elegant seating for formal occasions.','Padded banquet chairs',50,120),
# ('chairs','VIP Chair',300,'per chair','chair_vip.jpeg','Premium seating for distinguished guests.','Luxurious VIP chairs',20,250),
# ('public_address','Public Address Systems',8000,'per event','pa_system.jpeg','Clear sound for speeches and music.','Professional PA systems', NULL, NULL);
