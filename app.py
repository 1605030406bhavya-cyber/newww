import os
import hashlib
import sqlite3
from datetime import datetime, date, timedelta
from decimal import Decimal

import streamlit as st

DB_PATH = "cafe.db"
CUR = "₹"
WARN = 0.8
PARENT_MAX = 5000
ADMIN_MAX = 100000

MENU = [
    ("Masala Dosa", "Meals", 45.00),
    ("Veg Biryani", "Meals", 85.00),
    ("Fried Rice", "Meals", 75.00),
    ("Veg Sandwich", "Snacks", 35.00),
    ("Samosa", "Snacks", 15.00),
    ("Tea", "Beverages", 12.00),
    ("Coffee", "Beverages", 18.00),
    ("Cold Coffee", "Beverages", 40.00),
    ("Brownie", "Desserts", 45.00),
]

CSS = """
<style>
    .stApp { background-color: #0e1117; color: #e0e6ed; }
    div[data-testid="stMetricValue"] { color: #00d4b1 !important; font-weight: bold; }
    .stButton>button { background-color: #1f293d; color: #00d4b1; border: 1px solid #00d4b1; border-radius: 4px; }
    .stButton>button:hover { background-color: #00d4b1; color: #0e1117; }
</style>
"""

def db():
    if "sqlite_conn" not in st.session_state:
        c = sqlite3.connect(DB_PATH, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON;")
        st.session_state["sqlite_conn"] = c
    return st.session_state["sqlite_conn"]

def select(sql, params=()):
    cur = db().execute(sql, params)
    rows = [dict(r) for r in cur.fetchall()]
    cur.close()
    return rows

def run(sql, params=()):
    c = db()
    cur = c.execute(sql, params)
    c.commit()
    last_id = cur.lastrowid
    cur.close()
    return last_id

def transact(fn):
    c = db()
    c.execute("BEGIN IMMEDIATE")
    try:
        res = fn(c)
        c.commit()
        return res
    except Exception:
        c.rollback()
        raise

def hash_pw(pwd, salt=None):
    salt = os.urandom(16) if not salt else bytes.fromhex(salt)
    h = hashlib.scrypt(pwd.encode(), salt=salt, n=16384, r=8, p=1)
    return f"{salt.hex()}:{h.hex()}"

def verify(pwd, stored):
    try:
        salt, _ = stored.split(":")
        return hash_pw(pwd, salt) == stored
    except Exception:
        return False

def setup():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('admin', 'staff', 'parent', 'student')),
        is_active INTEGER DEFAULT 1,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS parents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE NOT NULL,
        phone TEXT DEFAULT '',
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS students (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE NOT NULL,
        parent_id INTEGER NULL,
        student_code TEXT UNIQUE NOT NULL,
        credit_limit REAL DEFAULT 500.00,
        current_due REAL DEFAULT 0.00,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (parent_id) REFERENCES parents(id) ON DELETE SET NULL
    );
    CREATE TABLE IF NOT EXISTS menu_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        category TEXT NOT NULL,
        price REAL NOT NULL,
        is_available INTEGER DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NULL,
        staff_id INTEGER NOT NULL,
        payment_method TEXT NOT NULL CHECK(payment_method IN ('credit', 'cash')),
        total_amount REAL NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE SET NULL,
        FOREIGN KEY (staff_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        item_name TEXT NOT NULL,
        unit_price REAL NOT NULL,
        quantity INTEGER NOT NULL,
        FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
    );
    """)
    if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        run("INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
            ("admin", hash_pw("admin123"), "Administrator", "admin"))
        run("INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
            ("staff", hash_pw("staff123"), "Cafeteria Staff", "staff"))
        p_id = run("INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
                   ("parent", hash_pw("parent123"), "Parent User", "parent"))
        pr_pk = run("INSERT INTO parents (user_id, phone) VALUES (?,?)", (p_id, "9876543210"))

        for u, n, code, lim, due in [
            ("S01", "KID1", "STU-1001", 500, 130),
            ("S02", "KID2", "STU-1002", 400, 80),
            ("S03", "KID3", "STU-1003", 600, 0),
        ]:
            uid = run("INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
                      (u, hash_pw("student123"), n, "student"))
            run("INSERT INTO students (user_id, parent_id, student_code, credit_limit, current_due) VALUES (?,?,?,?,?)",
                (uid, pr_pk, code, lim, due))

        for name, cat, price in MENU:
            run("INSERT INTO menu_items (name, category, price) VALUES (?,?,?)", (name, cat, price))
    c.commit()

def money(val):
    return f"{CUR}{float(val):.2f}"

def usage(s):
    lim = float(s["credit_limit"])
    due = float(s["current_due"])
    u = (due / lim) if lim > 0 else 0.0
    return u, due, lim, max(0.0, lim - due)

def check(s):
    u, due, lim, _ = usage(s)
    pct = int(u * 100)
    if u >= 1.0:
        st.error(f"Credit Maxed Out: {pct}% used ({money(due)} / {money(lim)})")
    elif u >= WARN:
        st.warning(f"High Credit Warning: {pct}% used ({money(due)} / {money(lim)})")

def set_limit(sid, new_lim, is_admin=False):
    def txn(c):
        s = c.execute("SELECT * FROM students WHERE id=?", (sid,)).fetchone()
        if not s:
            return False, "Student record not found."
        due = float(s["current_due"])
        nl = float(new_lim)
        max_cap = ADMIN_MAX if is_admin else PARENT_MAX
        if nl < due:
            return False, f"Limit cannot be below current due balance of {money(due)}."
        if nl > max_cap:
            return False, f"Limit cannot exceed maximum cap of {money(max_cap)}."
        c.execute("UPDATE students SET credit_limit=? WHERE id=?", (nl, sid))
        return True, f"Credit limit successfully updated to {money(nl)}."
    return transact(txn)

def fmt_ts(ts):
    if not ts:
        return ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(str(ts), fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
    return str(ts)

def get_orders(sid=None, date_filter=None):
    q = """
    SELECT o.id, o.created_at, o.payment_method, o.total_amount, u.full_name as student_name, s.student_code
    FROM orders o
    LEFT JOIN students s ON o.student_id = s.id
    LEFT JOIN users u ON s.user_id = u.id
    WHERE 1=1
    """
    p = []
    if sid:
        q += " AND o.student_id = ?"
        p.append(sid)
    if date_filter:
        q += " AND date(o.created_at) = ?"
        p.append(str(date_filter))
    q += " ORDER BY o.created_at DESC"
    ords = select(q, tuple(p))
    for o in ords:
        items = select("SELECT item_name, quantity, unit_price FROM order_items WHERE order_id=?", (o["id"],))
        o["summary"] = ", ".join([f"{i['quantity']}× {i['item_name']}" for i in items])
    return ords

def login_page():
    st.title("Student Café Management System")
    st.subheader("Login Access Portal")
    with st.form("login_form"):
        u = st.text_input("Username")
        p = st.text_input("Password", type="password")
        if st.form_submit_button("Sign In"):
            res = select("SELECT * FROM users WHERE username=? AND is_active=1", (u,))
            if res and verify(p, res[0]["password_hash"]):
                st.session_state["uid"] = res[0]["id"]
                st.session_state["role"] = res[0]["role"]
                st.session_state["full_name"] = res[0]["full_name"]
                st.rerun()
            else:
                st.error("Invalid username or password.")

def logout():
    for k in ["uid", "role", "full_name"]:
        st.session_state.pop(k, None)
    st.rerun()

def student_portal():
    st.title(f"Welcome, {st.session_state['full_name']}")
    s = select("SELECT * FROM students WHERE user_id=?", (st.session_state["uid"],))[0]
    u, due, lim, rem = usage(s)
    st.markdown(f"**Student ID:** `{s['student_code']}`")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Credit Limit", money(lim))
    c2.metric("Current Due", money(due))
    c3.metric("Available", money(rem))
    c4.metric("Used %", f"{int(u*100)}%")
    st.progress(min(u, 1.0))
    check(s)
    st.subheader("Purchase History")
    ords = get_orders(sid=s["id"])
    if ords:
        st.table([{
            "Order #": o["id"],
            "Timestamp": fmt_ts(o["created_at"]),
            "Items Purchased": o["summary"],
            "Payment": o["payment_method"].upper(),
            "Total": money(o["total_amount"]),
        } for o in ords])
    else:
        st.info("No purchase history available.")

def parent_portal():
    st.title("Parent Portal")
    pr = select("SELECT * FROM parents WHERE user_id=?", (st.session_state["uid"],))[0]
    kids = select("""
        SELECT s.*, u.full_name FROM students s
        JOIN users u ON s.user_id = u.id
        WHERE s.parent_id = ?
    """, (pr["id"],))
    if not kids:
        st.warning("No students linked to this parent account.")
        return
    k_map = {f"{k['full_name']} ({k['student_code']})": k for k in kids}
    s = k_map[st.selectbox("Select Child", list(k_map.keys()))]
    u, due, lim, rem = usage(s)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Limit", money(lim))
    c2.metric("Current Due", money(due))
    c3.metric("Available", money(rem))
    c4.metric("Used %", f"{int(u*100)}%")
    check(s)
    with st.expander("Update Credit Limit"):
        st.caption(f"Set allowance limit from {money(due)} up to {money(PARENT_MAX)}.")
        nl = st.number_input("New Credit Limit", min_value=float(due), max_value=float(PARENT_MAX), value=float(lim), step=50.0)
        if st.button("Save Limit"):
            ok, msg = set_limit(s["id"], nl, is_admin=False)
            (st.success if ok else st.error)(msg)
            if ok:
                st.rerun()
    st.subheader("Itemized Purchase History")
    ords = get_orders(sid=s["id"])
    if ords:
        st.table([{
            "Order #": o["id"],
            "Date": fmt_ts(o["created_at"]),
            "Items": o["summary"],
            "Method": o["payment_method"],
            "Total": money(o["total_amount"]),
        } for o in ords])
    else:
        st.info("No purchase activity recorded.")

def staff_pos():
    st.title("Staff Point-of-Sale Portal")
    tab1, tab2, tab3 = st.tabs(["New Order", "Student Directory", "Today's Ledger"])
    with tab1:
        items = select("SELECT * FROM menu_items WHERE is_available=1")
        cats = sorted(list({i["category"] for i in items}))
        cart = {}
        for cat in cats:
            st.subheader(cat)
            c_items = [i for i in items if i["category"] == cat]
            cols = st.columns(3)
            for idx, item in enumerate(c_items):
                with cols[idx % 3]:
                    q = st.number_input(f"{item['name']} ({money(item['price'])})", min_value=0, max_value=20, key=f"pos_{item['id']}")
                    if q > 0:
                        cart[item["id"]] = (item, q)
        st.markdown("---")
        if cart:
            tot = sum(float(i["price"]) * q for i, q in cart.values())
            st.markdown(f"### Order Total: **{money(tot)}**")
            pm = st.radio("Payment Method", ["credit", "cash"])
            sid = None
            can_proceed = True
            if pm == "credit":
                stus = select("SELECT s.id, s.student_code, s.current_due, s.credit_limit, u.full_name FROM students s JOIN users u ON s.user_id=u.id WHERE u.is_active=1")
                s_map = {f"{s['full_name']} ({s['student_code']}) - Due: {money(s['current_due'])}": s for s in stus}
                st_rec = s_map[st.selectbox("Select Student", list(s_map.keys()))]
                sid = st_rec["id"]
                u, due, lim, rem = usage(st_rec)
                if (due + tot) > lim:
                    st.error(f"Transaction Declined: Order total ({money(tot)}) exceeds available credit balance of {money(rem)}.")
                    can_proceed = False
                elif u >= WARN:
                    st.warning(f"Credit Alert: Student has utilized {int(u*100)}% of allowance.")
            if st.button("Place Order", disabled=not can_proceed):
                def txn(c):
                    if pm == "credit":
                        r = c.execute("SELECT current_due, credit_limit FROM students WHERE id=?", (sid,)).fetchone()
                        if (float(r["current_due"]) + tot) > float(r["credit_limit"]):
                            raise Exception("Credit limit exceeded during transaction processing.")
                        c.execute("UPDATE students SET current_due = current_due + ? WHERE id=?", (tot, sid))
                    cur = c.execute("INSERT INTO orders (student_id, staff_id, payment_method, total_amount) VALUES (?,?,?,?)",
                                    (sid, st.session_state["uid"], pm, tot))
                    oid = cur.lastrowid
                    for item, q in cart.values():
                        c.execute("INSERT INTO order_items (order_id, item_name, unit_price, quantity) VALUES (?,?,?,?)",
                                    (oid, item["name"], item["price"], q))
                    return oid
                try:
                    oid = transact(txn)
                    st.success(f"Order #{oid} recorded successfully!")
                    st.rerun()
                except Exception as e:
                    st.error(f"Failed to place order: {e}")
    with tab2:
        stus = select("SELECT s.*, u.full_name, u.username FROM students s JOIN users u ON s.user_id=u.id")
        st.table([{
            "Code": s["student_code"],
            "Name": s["full_name"],
            "Username": s["username"],
            "Credit Limit": money(s["credit_limit"]),
            "Current Due": money(s["current_due"]),
        } for s in stus])
    with tab3:
        ords = get_orders(date_filter=date.today())
        st.metric("Orders Today", len(ords))
        st.table([{
            "Order #": o["id"],
            "Time": fmt_ts(o["created_at"])[-5:],
            "Customer": o["student_name"] or "Walk-in Cash",
            "Items": o["summary"],
            "Total": money(o["total_amount"]),
        } for o in ords])

def admin_portal():
    st.title("Administrator Executive Portal")
    t1, t2, t3 = st.tabs(["Overview & Analytics", "User Administration", "Menu Management"])
    with t1:
        today_ords = select("SELECT total_amount FROM orders WHERE date(created_at) = ?", (str(date.today()),))
        tsales = sum(float(o["total_amount"]) for o in today_ords)
        tcount = len(today_ords)
        stus = select("SELECT * FROM students")
        tdue = sum(float(s["current_due"]) for s in stus)
        at_lim = sum(1 for s in stus if s["credit_limit"] > 0 and (float(s["current_due"]) / float(s["credit_limit"])) >= WARN)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Sales Today", money(tsales))
        c2.metric("Orders Today", tcount)
        c3.metric("Total Dues", money(tdue))
        c4.metric("Near/At Limit", at_lim)
        st.subheader("14-Day Sales Trend")
        cutoff = str(date.today() - timedelta(days=14))
        d_sales = select("""
            SELECT date(created_at) as dt, SUM(total_amount) as total
            FROM orders
            WHERE date(created_at) >= ?
            GROUP BY date(created_at)
        """, (cutoff,))
        if d_sales:
            st.bar_chart({str(r["dt"]): float(r["total"]) for r in d_sales})
        st.subheader("Administrative Limit Override")
        st_list = select("SELECT s.id, s.student_code, u.full_name, s.credit_limit, s.current_due FROM students s JOIN users u ON s.user_id=u.id")
        s_map = {f"{s['full_name']} ({s['student_code']})": s for s in st_list}
        t_stu = s_map[st.selectbox("Select Student Account", list(s_map.keys()))]
        nl = st.number_input("Override Limit", min_value=float(t_stu["current_due"]), max_value=float(ADMIN_MAX), value=float(t_stu["credit_limit"]))
        if st.button("Apply Override"):
            ok, msg = set_limit(t_stu["id"], nl, is_admin=True)
            (st.success if ok else st.error)(msg)
            if ok:
                st.rerun()
    with t2:
        st.subheader("User Account Management")
        users = select("SELECT id, username, full_name, role, is_active, created_at FROM users")
        st.table(users)
        with st.expander("Create New System User"):
            with st.form("new_u_form"):
                u_name = st.text_input("Username")
                u_pass = st.text_input("Password", type="password")
                u_full = st.text_input("Full Name")
                u_role = st.selectbox("Role", ["admin", "staff", "parent", "student"])
                if st.form_submit_button("Create User"):
                    try:
                        uid = run("INSERT INTO users (username, password_hash, full_name, role) VALUES (?,?,?,?)",
                                  (u_name, hash_pw(u_pass), u_full, u_role))
                        if u_role == "parent":
                            run("INSERT INTO parents (user_id) VALUES (?)", (uid,))
                        elif u_role == "student":
                            run("INSERT INTO students (user_id, student_code) VALUES (?,?)", (uid, f"STU-{1000+uid}"))
                        st.success("User account successfully created.")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Creation failed: {e}")
    with t3:
        st.subheader("Menu Catalog Configuration")
        m_items = select("SELECT * FROM menu_items")
        st.table(m_items)
        with st.expander("Add New Menu Item"):
            with st.form("add_m_form"):
                i_name = st.text_input("Item Name")
                i_cat = st.selectbox("Category", ["Meals", "Snacks", "Beverages", "Desserts"])
                i_price = st.number_input("Price", min_value=1.0, step=1.0)
                if st.form_submit_button("Add Item"):
                    try:
                        run("INSERT INTO menu_items (name, category, price) VALUES (?,?,?)", (i_name, i_cat, i_price))
                        st.success(f"{i_name} added to catalog.")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Failed to add menu item: {e}")

PORTALS = {
    "admin": admin_portal,
    "staff": staff_pos,
    "parent": parent_portal,
    "student": student_portal,
}

def main():
    st.set_page_config(page_title="Student Cafe", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    setup()
    if "uid" not in st.session_state:
        login_page()
    else:
        role = st.session_state.get("role")
        st.sidebar.title("Café Management")
        st.sidebar.markdown(f"User: **{st.session_state['full_name']}**")
        st.sidebar.markdown(f"Role: **{role.upper()}**")
        if st.sidebar.button("Sign Out"):
            logout()
        portal_fn = PORTALS.get(role)
        if portal_fn:
            portal_fn()
        else:
            st.error("Invalid portal access role.")

if __name__ == "__main__":
    main()
