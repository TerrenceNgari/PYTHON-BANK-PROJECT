import os
import sqlite3
from datetime import datetime
from functools import wraps

from flask import (Flask, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(32)

DATABASE = os.environ.get("DATABASE_PATH", os.path.join(os.path.dirname(__file__), "bank.db"))


@app.context_processor
def inject_now():
    return {"now": datetime.now()}


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE)
        db.row_factory = sqlite3.Row
    return db


@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT    NOT NULL,
            email     TEXT    NOT NULL UNIQUE,
            password  TEXT    NOT NULL,
            created_at TEXT   NOT NULL
        );

        CREATE TABLE IF NOT EXISTS accounts (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL UNIQUE,
            account_no TEXT    NOT NULL UNIQUE,
            balance    REAL    NOT NULL DEFAULT 0.0,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id  INTEGER NOT NULL,
            type        TEXT    NOT NULL,
            amount      REAL    NOT NULL,
            description TEXT,
            created_at  TEXT    NOT NULL,
            FOREIGN KEY (account_id) REFERENCES accounts(id)
        );
    """)
    db.commit()
    db.close()


# ---------------------------------------------------------------------------
# Auth decorator
# ---------------------------------------------------------------------------

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to access that page.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def generate_account_number():
    import random
    return "ACC" + "".join([str(random.randint(0, 9)) for _ in range(10)])


def get_account(user_id):
    db = get_db()
    return db.execute(
        "SELECT * FROM accounts WHERE user_id = ?", (user_id,)
    ).fetchone()


def record_transaction(account_id, tx_type, amount, description=""):
    db = get_db()
    db.execute(
        "INSERT INTO transactions (account_id, type, amount, description, created_at) VALUES (?, ?, ?, ?, ?)",
        (account_id, tx_type, amount, description, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    db.commit()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if not all([full_name, email, password, confirm]):
            flash("All fields are required.", "danger")
            return render_template("register.html")

        if len(password) < 8:
            flash("Password must be at least 8 characters.", "danger")
            return render_template("register.html")

        if password != confirm:
            flash("Passwords do not match.", "danger")
            return render_template("register.html")

        db = get_db()
        existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            flash("Email already registered.", "danger")
            return render_template("register.html")

        hashed = generate_password_hash(password)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = db.execute(
            "INSERT INTO users (full_name, email, password, created_at) VALUES (?, ?, ?, ?)",
            (full_name, email, hashed, now),
        )
        db.commit()
        user_id = cur.lastrowid

        acc_no = generate_account_number()
        db.execute(
            "INSERT INTO accounts (user_id, account_no, balance) VALUES (?, ?, ?)",
            (user_id, acc_no, 0.0),
        )
        db.commit()

        flash("Account created successfully! You can now log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Email and password are required.", "danger")
            return render_template("login.html")

        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

        if user is None or not check_password_hash(user["password"], password):
            flash("Invalid email or password.", "danger")
            return render_template("login.html")

        session.clear()
        session["user_id"] = user["id"]
        session["user_name"] = user["full_name"]
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    account = get_account(session["user_id"])
    db = get_db()
    transactions = db.execute(
        "SELECT * FROM transactions WHERE account_id = ? ORDER BY created_at DESC LIMIT 5",
        (account["id"],),
    ).fetchall()
    return render_template("dashboard.html", account=account, transactions=transactions)


@app.route("/deposit", methods=["GET", "POST"])
@login_required
def deposit():
    account = get_account(session["user_id"])
    if request.method == "POST":
        try:
            amount = float(request.form.get("amount", 0))
        except ValueError:
            flash("Invalid amount.", "danger")
            return render_template("deposit.html", account=account)

        if amount <= 0:
            flash("Amount must be greater than zero.", "danger")
            return render_template("deposit.html", account=account)

        db = get_db()
        db.execute(
            "UPDATE accounts SET balance = balance + ? WHERE id = ?",
            (amount, account["id"]),
        )
        db.commit()
        record_transaction(account["id"], "Deposit", amount, "Cash deposit")
        flash(f"${amount:,.2f} deposited successfully.", "success")
        return redirect(url_for("dashboard"))

    return render_template("deposit.html", account=account)


@app.route("/withdraw", methods=["GET", "POST"])
@login_required
def withdraw():
    account = get_account(session["user_id"])
    if request.method == "POST":
        try:
            amount = float(request.form.get("amount", 0))
        except ValueError:
            flash("Invalid amount.", "danger")
            return render_template("withdraw.html", account=account)

        if amount <= 0:
            flash("Amount must be greater than zero.", "danger")
            return render_template("withdraw.html", account=account)

        if amount > account["balance"]:
            flash("Insufficient funds.", "danger")
            return render_template("withdraw.html", account=account)

        db = get_db()
        db.execute(
            "UPDATE accounts SET balance = balance - ? WHERE id = ?",
            (amount, account["id"]),
        )
        db.commit()
        record_transaction(account["id"], "Withdrawal", amount, "Cash withdrawal")
        flash(f"${amount:,.2f} withdrawn successfully.", "success")
        return redirect(url_for("dashboard"))

    return render_template("withdraw.html", account=account)


@app.route("/transfer", methods=["GET", "POST"])
@login_required
def transfer():
    account = get_account(session["user_id"])
    if request.method == "POST":
        recipient_acc_no = request.form.get("account_no", "").strip()
        try:
            amount = float(request.form.get("amount", 0))
        except ValueError:
            flash("Invalid amount.", "danger")
            return render_template("transfer.html", account=account)

        if amount <= 0:
            flash("Amount must be greater than zero.", "danger")
            return render_template("transfer.html", account=account)

        if amount > account["balance"]:
            flash("Insufficient funds.", "danger")
            return render_template("transfer.html", account=account)

        db = get_db()
        recipient = db.execute(
            "SELECT * FROM accounts WHERE account_no = ?", (recipient_acc_no,)
        ).fetchone()

        if recipient is None:
            flash("Recipient account not found.", "danger")
            return render_template("transfer.html", account=account)

        if recipient["id"] == account["id"]:
            flash("Cannot transfer to your own account.", "danger")
            return render_template("transfer.html", account=account)

        db.execute(
            "UPDATE accounts SET balance = balance - ? WHERE id = ?",
            (amount, account["id"]),
        )
        db.execute(
            "UPDATE accounts SET balance = balance + ? WHERE id = ?",
            (amount, recipient["id"]),
        )
        db.commit()

        record_transaction(account["id"], "Transfer Out", amount, f"Transfer to {recipient_acc_no}")
        record_transaction(recipient["id"], "Transfer In", amount, f"Transfer from {account['account_no']}")

        flash(f"${amount:,.2f} transferred to {recipient_acc_no} successfully.", "success")
        return redirect(url_for("dashboard"))

    return render_template("transfer.html", account=account)


@app.route("/transactions")
@login_required
def transactions():
    account = get_account(session["user_id"])
    db = get_db()
    all_transactions = db.execute(
        "SELECT * FROM transactions WHERE account_id = ? ORDER BY created_at DESC",
        (account["id"],),
    ).fetchall()
    return render_template("transactions.html", account=account, transactions=all_transactions)


@app.route("/profile")
@login_required
def profile():
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    account = get_account(session["user_id"])
    return render_template("profile.html", user=user, account=account)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

# Initialise DB on every startup (safe – uses CREATE TABLE IF NOT EXISTS)
with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(debug=False, host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
