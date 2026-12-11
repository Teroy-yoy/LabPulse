
import os
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import (
    Flask, abort, g, render_template, request,
    redirect, session, url_for, flash
)
from werkzeug.security import check_password_hash

app = Flask(__name__)
ISSUE_STATUSES = ("Reported", "Under Repair", "Resolved", "Closed")
ISSUE_TRANSITIONS = {
    "Reported": ISSUE_STATUSES,
    "Under Repair": ISSUE_STATUSES,
    "Resolved": ISSUE_STATUSES,
    "Closed": ("Closed", "Reported", "Under Repair"),
}


def is_valid_issue_transition(current, target):
    return target in ISSUE_TRANSITIONS.get(current, ())

app.config["SECRET_KEY"] = os.environ.get("LABPULSE_SECRET_KEY")

if not app.config["SECRET_KEY"]:
    raise RuntimeError(
        "LABPULSE_SECRET_KEY is not set. Set it in the environment "
        "before starting LabPulse."
    )

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("LABPULSE_COOKIE_SECURE") == "1",
    MAX_CONTENT_LENGTH=64 * 1024,
)
trusted_hosts = os.environ.get("LABPULSE_TRUSTED_HOSTS", "").strip()
if trusted_hosts:
    app.config["TRUSTED_HOSTS"] = [host.strip() for host in trusted_hosts.split(",") if host.strip()]


DATABASE = Path(os.environ.get(
    "LABPULSE_DATABASE", Path(__file__).resolve().parent / "labpulse.db"
))


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


@app.context_processor
def inject_csrf_token():
    token = session.get("csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return {"csrf_token": token}


@app.before_request
def protect_state_changing_requests():
    if request.method != "POST":
        return None

    expected_token = session.get("csrf_token")
    submitted_token = request.form.get("csrf_token")

    if (
        not expected_token
        or not submitted_token
        or not secrets.compare_digest(submitted_token, expected_token)
    ):
        abort(400, description="Invalid or missing CSRF token.")

    return None


# ==================================================
# DATABASE
# ==================================================

def get_database():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@app.before_request
def load_authenticated_user():
    if request.endpoint in ("static", "login"):
        g.user = None
        return None

    user_id = session.get("user_id")
    if user_id is None:
        return redirect(url_for("login", next=request.path))

    db = get_database()
    try:
        user = db.execute(
            "SELECT id, username, role, active FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    finally:
        db.close()
    if user is None or not user["active"]:
        session.clear()
        return redirect(url_for("login"))
    g.user = user

    admin_endpoints = {"add_equipment", "edit_equipment", "delete_equipment"}
    staff_endpoints = {"report_issue", "edit_issue", "update_issue"}
    if request.endpoint in admin_endpoints and user["role"] != "admin":
        abort(403)
    if request.endpoint in staff_endpoints and user["role"] not in ("admin", "technician"):
        abort(403)
    if request.endpoint == "delete_issue" and user["role"] != "admin":
        abort(403)
    if request.endpoint == "repair_detail" and request.method == "POST" and user["role"] not in ("admin", "technician"):
        abort(403)
    if request.endpoint == "edit_issue" and user["role"] not in ("admin", "technician"):
        abort(403)
    return None


@app.context_processor
def inject_authenticated_user():
    return {"current_user": getattr(g, "user", None)}


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_database()
        try:
            user = db.execute(
                "SELECT id, password_hash, active FROM users WHERE username = ? COLLATE NOCASE",
                (username,),
            ).fetchone()
        finally:
            db.close()
        if user is None or not user["active"] or not check_password_hash(user["password_hash"], password):
            flash("Invalid username or password.", "error")
            return render_template("login.html"), 401
        session.clear()
        session["user_id"] = user["id"]
        return redirect(url_for("home"))
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


def get_table_columns(db, table):
    return {
        row["name"]
        for row in db.execute(
            f'PRAGMA table_info("{table}")'
        ).fetchall()
    }


def get_issue_text_column(db):
    columns = get_table_columns(db, "issues")

    if "description" in columns:
        return "description"

    if "problem" in columns:
        return "problem"

    raise RuntimeError(
        "The issues table has no description or problem column."
    )


def get_issue_text_expression(db):
    columns = get_table_columns(db, "issues")

    if "description" in columns and "problem" in columns:
        return """
            COALESCE(
                NULLIF(issues.description, ''),
                issues.problem
            )
        """

    if "description" in columns:
        return "issues.description"

    if "problem" in columns:
        return "issues.problem"

    raise RuntimeError("Issue description column not found.")


def ensure_repair_columns():
    db = get_database()

    try:
        columns = get_table_columns(db, "repairs")

        required = {
            "technician": "TEXT",
            "repair_action": "TEXT",
            "repair_notes": "TEXT",
            "started_at": "TEXT",
            "resolved_at": "TEXT"
        }

        for column, data_type in required.items():
            if column not in columns:
                db.execute(
                    f'ALTER TABLE repairs ADD COLUMN "{column}" {data_type}'
                )

        if "notes" in columns and "repair_notes" not in columns:
            db.execute("""
                UPDATE repairs
                SET repair_notes = notes
                WHERE repair_notes IS NULL OR repair_notes = ''
            """)

        # Legacy repair tables may only have ``notes`` or date-only values.
        # Keep the original values and copy legacy notes only when needed.
        db.commit()

    finally:
        db.close()


# ==================================================
# ISSUE RECORD HELPER
# ==================================================

def get_issue_record(db, issue_id):

    text_expression = get_issue_text_expression(db)
    columns = get_table_columns(db, "issues")

    reported_select = (
        "issues.reported_at"
        if "reported_at" in columns
        else "NULL AS reported_at"
    )

    return db.execute(f"""
        SELECT
            issues.id,
            issues.equipment_id,
            issues.status,
            {reported_select},
            {text_expression} AS problem,
            {text_expression} AS description,
            equipment.asset_code,
            equipment.name AS name,
            equipment.name AS equipment_name,
            equipment.room,
            reporter.username AS reported_by_username,
            updater.username AS updated_by_username
        FROM issues
        LEFT JOIN equipment
            ON issues.equipment_id = equipment.id
        LEFT JOIN users AS reporter ON reporter.id = issues.reported_by_user_id
        LEFT JOIN users AS updater ON updater.id = issues.updated_by_user_id
        WHERE issues.id = ?
    """, (issue_id,)).fetchone()


# ==================================================
# EQUIPMENT STATUS SYNCHRONIZATION
# ==================================================

def synchronize_equipment_status(db, equipment_id):

    unresolved = db.execute("""
        SELECT COUNT(*) AS total
        FROM issues
        WHERE equipment_id = ?
        AND status NOT IN ('Resolved', 'Closed')
    """, (equipment_id,)).fetchone()["total"]

    under_repair = db.execute("""
        SELECT COUNT(*) AS total
        FROM issues
        WHERE equipment_id = ?
        AND status = 'Under Repair'
    """, (equipment_id,)).fetchone()["total"]

    equipment = db.execute("""
        SELECT status
        FROM equipment
        WHERE id = ?
    """, (equipment_id,)).fetchone()

    if equipment is None:
        return

    current_status = equipment["status"]

    if current_status == "Limited":
        # Limited is a manually assigned equipment state and has priority.
        return

    if under_repair > 0:
        if current_status in ("Operational", "Under Repair"):
            db.execute("""
                UPDATE equipment
                SET status = 'Under Repair'
                WHERE id = ?
            """, (equipment_id,))

    elif unresolved == 0 and current_status == "Under Repair":
        db.execute("""
            UPDATE equipment
            SET status = 'Operational'
            WHERE id = ?
        """, (equipment_id,))


# ==================================================
# DASHBOARD
# ==================================================

@app.route("/")
def home():

    db = get_database()

    try:
        equipment_count = db.execute("""
            SELECT COUNT(*) AS total FROM equipment
        """).fetchone()["total"]

        operational_count = db.execute("""
            SELECT COUNT(*) AS total
            FROM equipment
            WHERE status = 'Operational'
        """).fetchone()["total"]

        repair_count = db.execute("""
            SELECT COUNT(*) AS total
            FROM equipment
            WHERE status = 'Under Repair'
        """).fetchone()["total"]

        issue_count = db.execute("""
            SELECT COUNT(*) AS total FROM issues
        """).fetchone()["total"]

        open_issues = db.execute("""
            SELECT COUNT(*) AS total
            FROM issues
            WHERE status NOT IN ('Resolved', 'Closed')
        """).fetchone()["total"]

        resolved_issues = db.execute("""
            SELECT COUNT(*) AS total
            FROM issues
            WHERE status IN ('Resolved', 'Closed')
        """).fetchone()["total"]

        text_expression = get_issue_text_expression(db)

        recent_issues = db.execute(f"""
            SELECT
                issues.id,
                issues.status,
                {text_expression} AS problem,
                {text_expression} AS description,
                equipment.asset_code,
                equipment.name AS name,
                equipment.name AS equipment_name,
                equipment.room
            FROM issues
            LEFT JOIN equipment
                ON issues.equipment_id = equipment.id
            ORDER BY issues.id DESC
            LIMIT 5
        """).fetchall()

    finally:
        db.close()

    return render_template(
        "index.html",
        equipment_count=equipment_count,
        operational_count=operational_count,
        repair_count=repair_count,
        issue_count=issue_count,
        open_issues=open_issues,
        resolved_issues=resolved_issues,
        recent_issues=recent_issues
    )


# ==================================================
# EQUIPMENT REGISTRY
# ==================================================

@app.route("/equipment")
def equipment_list():

    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "").strip()
    condition_filter = request.args.get("condition", "").strip()

    query = """SELECT equipment.*,
        created_user.username AS created_by_username,
        updated_user.username AS updated_by_username
        FROM equipment
        LEFT JOIN users AS created_user ON created_user.id = equipment.created_by_user_id
        LEFT JOIN users AS updated_user ON updated_user.id = equipment.updated_by_user_id
        WHERE 1=1"""
    parameters = []

    if search:
        query += """
            AND (
                asset_code LIKE ?
                OR name LIKE ?
                OR room LIKE ?
                OR status LIKE ?
            )
        """
        term = f"%{search}%"
        parameters.extend([term] * 4)

    if status_filter:
        query += " AND status = ?"
        parameters.append(status_filter)

    if condition_filter:
        query += ' AND "condition" = ?'
        parameters.append(condition_filter)

    query += " ORDER BY equipment.id DESC"

    db = get_database()

    try:
        equipment = db.execute(query, parameters).fetchall()

    finally:
        db.close()

    return render_template(
        "equipment.html",
        equipment=equipment,
        search=search,
        status_filter=status_filter,
        condition_filter=condition_filter,
        selected_status=status_filter,
        selected_condition=condition_filter
    )


# ==================================================
# ADD EQUIPMENT
# ==================================================

@app.route("/equipment/add", methods=["GET", "POST"])
def add_equipment():

    if request.method == "POST":

        asset_code = request.form.get(
            "asset_code", ""
        ).strip().upper()

        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        room = request.form.get("room", "").strip()
        status = request.form.get("status", "Operational").strip()
        condition = request.form.get("condition", "Good").strip()

        if not asset_code or not name or not room:
            flash(
                "Asset code, name, and room are required.",
                "error"
            )
            return redirect(url_for("add_equipment"))

        if (len(asset_code) > 40 or len(name) > 120 or len(category) > 100
                or len(room) > 120):
            flash("Equipment fields exceed their maximum lengths.", "error")
            return redirect(url_for("add_equipment"))

        if status not in ("Operational", "Limited", "Under Repair"):
            flash("Invalid equipment status.", "error")
            return redirect(url_for("add_equipment"))

        if condition not in ("Good", "Needs Repair", "Damaged"):
            flash("Invalid equipment condition.", "error")
            return redirect(url_for("add_equipment"))

        db = get_database()

        try:
            columns = get_table_columns(db, "equipment")

            fields = [
                "asset_code", "name", "room",
                "status", "condition", "created_by_user_id", "updated_by_user_id"
            ]

            values = [
                asset_code, name, room,
                status, condition, g.user["id"], g.user["id"]
            ]

            if "category" in columns:
                fields.insert(2, "category")
                values.insert(2, category)

            placeholders = ", ".join(["?"] * len(fields))
            field_names = ", ".join(
                f'"{field}"' for field in fields
            )

            db.execute(
                f"INSERT INTO equipment ({field_names}) VALUES ({placeholders})",
                values
            )

            db.commit()
            flash("Equipment added successfully.", "success")

        except sqlite3.IntegrityError:
            flash("That asset code already exists.", "error")

        finally:
            db.close()

        return redirect(url_for("equipment_list"))

    return render_template("add_equipment.html")


# ==================================================
# EDIT EQUIPMENT
# ==================================================

@app.route(
    "/equipment/edit/<int:equipment_id>",
    methods=["GET", "POST"]
)
def edit_equipment(equipment_id):

    db = get_database()

    try:
        equipment = db.execute("""
            SELECT * FROM equipment WHERE id = ?
        """, (equipment_id,)).fetchone()

        if equipment is None:
            flash("Equipment not found.", "error")
            return redirect(url_for("equipment_list"))

        if request.method == "POST":

            asset_code = request.form.get(
                "asset_code", ""
            ).strip().upper()

            name = request.form.get("name", "").strip()
            category = request.form.get("category", "").strip()
            room = request.form.get("room", "").strip()
            status = request.form.get("status", "Operational").strip()
            condition = request.form.get("condition", "Good").strip()

            if not asset_code or not name or not room:
                flash("Asset code, name, and room are required.", "error")
                return redirect(
                    url_for("edit_equipment", equipment_id=equipment_id)
                )

            if (len(asset_code) > 40 or len(name) > 120 or len(category) > 100
                    or len(room) > 120):
                flash("Equipment fields exceed their maximum lengths.", "error")
                return redirect(
                    url_for("edit_equipment", equipment_id=equipment_id)
                )

            if status not in ("Operational", "Limited", "Under Repair"):
                flash("Invalid equipment status.", "error")
                return redirect(
                    url_for("edit_equipment", equipment_id=equipment_id)
                )

            if condition not in ("Good", "Needs Repair", "Damaged"):
                flash("Invalid equipment condition.", "error")
                return redirect(
                    url_for("edit_equipment", equipment_id=equipment_id)
                )

            duplicate = db.execute("""
                SELECT id FROM equipment
                WHERE asset_code = ? AND id != ?
            """, (asset_code, equipment_id)).fetchone()

            if duplicate:
                flash("That asset code is already in use.", "error")
                return redirect(
                    url_for("edit_equipment", equipment_id=equipment_id)
                )

            columns = get_table_columns(db, "equipment")

            fields = [
                "asset_code", "name", "room",
                "status", "condition", "updated_by_user_id"
            ]

            values = [
                asset_code, name, room,
                status, condition, g.user["id"]
            ]

            if "category" in columns:
                fields.insert(2, "category")
                values.insert(2, category)

            assignments = ", ".join(
                f'"{field}" = ?' for field in fields
            )

            db.execute(
                f"UPDATE equipment SET {assignments} WHERE id = ?",
                values + [equipment_id]
            )

            synchronize_equipment_status(db, equipment_id)

            db.commit()
            flash("Equipment updated successfully.", "success")

            return redirect(url_for("equipment_list"))

        return render_template(
            "edit_equipment.html",
            equipment=equipment,
            item=equipment
        )

    finally:
        db.close()


# ==================================================
# DELETE EQUIPMENT
# ==================================================

@app.route(
    "/equipment/delete/<int:equipment_id>",
    methods=["POST"]
)
def delete_equipment(equipment_id):

    db = get_database()

    try:
        equipment = db.execute("""
            SELECT id FROM equipment WHERE id = ?
        """, (equipment_id,)).fetchone()

        if equipment is None:
            flash("Equipment not found.", "error")
            return redirect(url_for("equipment_list"))

        issue_count = db.execute("""
            SELECT COUNT(*) AS total
            FROM issues
            WHERE equipment_id = ?
        """, (equipment_id,)).fetchone()["total"]

        if issue_count > 0:
            flash(
                "Deletion blocked: This equipment has maintenance history.",
                "error"
            )
            return redirect(url_for("equipment_list"))

        db.execute("""
            DELETE FROM equipment WHERE id = ?
        """, (equipment_id,))

        db.commit()
        flash("Equipment deleted successfully.", "success")

    finally:
        db.close()

    return redirect(url_for("equipment_list"))


# ==================================================
# REPORT AN ISSUE
# ==================================================

@app.route("/issues/report", methods=["GET", "POST"])
def report_issue():

    if request.method == "POST":

        equipment_id = request.form.get("equipment_id")

        description = request.form.get(
            "description",
            request.form.get("problem", "")
        ).strip()

        if not equipment_id or not description:
            flash("Select equipment and describe the issue.", "error")
            return redirect(url_for("report_issue"))

        if len(description) > 500:
            flash("Description cannot exceed 500 characters.", "error")
            return redirect(url_for("report_issue"))

        db = get_database()

        try:
            selected = db.execute("""
                SELECT id FROM equipment WHERE id = ?
            """, (equipment_id,)).fetchone()

            if selected is None:
                flash("Please select valid equipment.", "error")
                return redirect(url_for("report_issue"))

            text_column = get_issue_text_column(db)

            db.execute(f"""
                INSERT INTO issues
                (equipment_id, "{text_column}", status, reported_by_user_id, updated_by_user_id)
                VALUES (?, ?, 'Reported', ?, ?)
            """, (equipment_id, description, g.user["id"], g.user["id"]))

            synchronize_equipment_status(db, equipment_id)

            db.commit()
            flash("Issue reported successfully.", "success")

        finally:
            db.close()

        return redirect(url_for("manage_issues"))

    db = get_database()

    try:
        equipment = db.execute("""
            SELECT * FROM equipment ORDER BY asset_code
        """).fetchall()

    finally:
        db.close()

    return render_template(
        "report_issue.html",
        equipment=equipment
    )


# ==================================================
# ISSUE MANAGEMENT: SEARCH AND FILTER
# ==================================================

@app.route("/issues")
def manage_issues():

    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "").strip()

    allowed_statuses = (
        "Reported", "Under Repair", "Resolved", "Closed"
    )

    if status_filter not in allowed_statuses:
        status_filter = ""

    db = get_database()

    try:
        text_expression = get_issue_text_expression(db)

        query = f"""
            SELECT
                issues.id,
                issues.equipment_id,
                issues.status,
                {text_expression} AS problem,
                {text_expression} AS description,
                equipment.asset_code,
                equipment.name AS name,
                equipment.name AS equipment_name,
                equipment.room,
                (
                    SELECT COUNT(*)
                    FROM repair_events
                    WHERE repair_events.issue_id = issues.id
                ) AS repair_count
            FROM issues
            LEFT JOIN equipment
                ON issues.equipment_id = equipment.id
            WHERE 1=1
        """

        parameters = []

        if search:
            query += f"""
                AND (
                    equipment.asset_code LIKE ?
                    OR equipment.name LIKE ?
                    OR equipment.room LIKE ?
                    OR {text_expression} LIKE ?
                )
            """

            term = f"%{search}%"
            parameters.extend([term] * 4)

        if status_filter:
            query += " AND issues.status = ?"
            parameters.append(status_filter)

        query += " ORDER BY issues.id DESC"

        issues = db.execute(query, parameters).fetchall()

    finally:
        db.close()

    return render_template(
        "issues.html",
        issues=issues,
        search=search,
        status_filter=status_filter,
        selected_status=status_filter
    )


# ==================================================
# VIEW ISSUE DETAILS
# ==================================================

@app.route("/issues/<int:issue_id>")
def issue_detail(issue_id):

    db = get_database()

    try:
        issue = get_issue_record(db, issue_id)

        if issue is None:
            flash("Issue not found.", "error")
            return redirect(url_for("manage_issues"))

        repairs = db.execute("""
            SELECT repair_events.*, users.username AS created_by_username
            FROM repair_events
            LEFT JOIN users ON users.id = repair_events.created_by_user_id
            WHERE issue_id = ?
            ORDER BY repair_events.id DESC
        """, (issue_id,)).fetchall()

    finally:
        db.close()

    return render_template(
        "issue_detail.html",
        issue=issue,
        repairs=repairs
    )


# ==================================================
# EDIT ISSUE
# ==================================================

@app.route(
    "/issues/<int:issue_id>/edit",
    methods=["GET", "POST"]
)
def edit_issue(issue_id):

    db = get_database()

    try:
        issue = get_issue_record(db, issue_id)

        if issue is None:
            flash("Issue not found.", "error")
            return redirect(url_for("manage_issues"))

        equipment = db.execute("""
            SELECT id, asset_code, name, room
            FROM equipment
            ORDER BY asset_code
        """).fetchall()

        repair_count = db.execute("""
            SELECT COUNT(*) AS total
            FROM repair_events
            WHERE issue_id = ?
        """, (issue_id,)).fetchone()["total"]

        form_data = {
            "equipment_id": str(issue["equipment_id"]),
            "problem": issue["problem"] or "",
            "status": issue["status"]
        }

        error = None

        if request.method == "POST":

            form_data = {
                "equipment_id": request.form.get(
                    "equipment_id", ""
                ).strip(),
                "problem": request.form.get(
                    "problem", ""
                ).strip(),
                "status": request.form.get(
                    "status", ""
                ).strip()
            }

            try:
                new_equipment_id = int(form_data["equipment_id"])
            except (ValueError, TypeError):
                new_equipment_id = None

            allowed_statuses = ISSUE_STATUSES

            selected = None

            if new_equipment_id:
                selected = db.execute("""
                    SELECT id FROM equipment WHERE id = ?
                """, (new_equipment_id,)).fetchone()

            if selected is None:
                error = "Please select valid equipment."

            elif not form_data["problem"]:
                error = "Please enter the issue description."

            elif len(form_data["problem"]) > 500:
                error = "Description cannot exceed 500 characters."

            elif not is_valid_issue_transition(issue["status"], form_data["status"]):
                error = "Please select a valid status."

            elif (
                repair_count > 0
                and new_equipment_id != issue["equipment_id"]
            ):
                error = (
                    "Equipment cannot be changed because this issue "
                    "has repair history."
                )

            else:
                text_column = get_issue_text_column(db)

                old_equipment_id = issue["equipment_id"]

                db.execute(f"""
                    UPDATE issues
                    SET equipment_id = ?,
                        "{text_column}" = ?,
                        status = ?,
                        updated_by_user_id = ?
                    WHERE id = ?
                """, (
                    new_equipment_id,
                    form_data["problem"],
                    form_data["status"],
                    g.user["id"],
                    issue_id
                ))

                synchronize_equipment_status(
                    db, old_equipment_id
                )

                if new_equipment_id != old_equipment_id:
                    synchronize_equipment_status(
                        db, new_equipment_id
                    )

                db.commit()

                flash("Issue updated successfully.", "success")

                return redirect(
                    url_for("issue_detail", issue_id=issue_id)
                )

        return render_template(
            "edit_issue.html",
            issue=issue,
            equipment=equipment,
            repair_count=repair_count,
            form_data=form_data,
            error=error
        )

    finally:
        db.close()


# ==================================================
# PROTECTED ISSUE DELETION
# ==================================================

@app.route(
    "/issues/<int:issue_id>/delete",
    methods=["POST"]
)
def delete_issue(issue_id):

    db = get_database()

    try:
        issue = db.execute("""
            SELECT id, equipment_id
            FROM issues
            WHERE id = ?
        """, (issue_id,)).fetchone()

        if issue is None:
            flash("Issue not found.", "error")
            return redirect(url_for("manage_issues"))

        repair_count = db.execute("""
            SELECT COUNT(*) AS total
            FROM repair_events
            WHERE issue_id = ?
        """, (issue_id,)).fetchone()["total"]

        if repair_count > 0:
            flash(
                "Deletion blocked: This issue has repair history.",
                "error"
            )
            return redirect(
                url_for("issue_detail", issue_id=issue_id)
            )

        equipment_id = issue["equipment_id"]

        db.execute("""
            DELETE FROM issues WHERE id = ?
        """, (issue_id,))

        synchronize_equipment_status(db, equipment_id)

        db.commit()
        flash("Issue deleted successfully.", "success")

    finally:
        db.close()

    return redirect(url_for("manage_issues"))


# ==================================================
# UPDATE ISSUE STATUS
# ==================================================

@app.route(
    "/issues/update/<int:issue_id>",
    methods=["POST"]
)
def update_issue(issue_id):

    allowed_statuses = ISSUE_STATUSES

    status = request.form.get("status", "").strip()

    if status not in allowed_statuses:
        flash("Invalid issue status.", "error")
        return redirect(url_for("manage_issues"))

    db = get_database()

    try:
        issue = db.execute("""
            SELECT equipment_id, status
            FROM issues
            WHERE id = ?
        """, (issue_id,)).fetchone()

        if issue is None:
            flash("Issue not found.", "error")
            return redirect(url_for("manage_issues"))

        if not is_valid_issue_transition(issue["status"], status):
            flash("Invalid issue status transition.", "error")
            return redirect(url_for("manage_issues"))

        db.execute("""
            UPDATE issues
            SET status = ?, updated_by_user_id = ?
            WHERE id = ?
        """, (status, g.user["id"], issue_id))

        synchronize_equipment_status(
            db, issue["equipment_id"]
        )

        db.commit()
        flash("Issue status updated successfully.", "success")

    finally:
        db.close()

    return redirect(url_for("manage_issues"))


# ==================================================
# REPAIR TRACKING
# ==================================================

@app.route(
    "/issues/repair/<int:issue_id>",
    methods=["GET", "POST"]
)
def repair_detail(issue_id):

    db = get_database()

    try:
        issue = get_issue_record(db, issue_id)

        if issue is None:
            flash("Issue not found.", "error")
            return redirect(url_for("manage_issues"))

        repair_events = db.execute("""
            SELECT repair_events.*, users.username AS created_by_username
            FROM repair_events
            LEFT JOIN users ON users.id = repair_events.created_by_user_id
            WHERE issue_id = ?
            ORDER BY id DESC
        """, (issue_id,)).fetchall()

        error = None

        if request.method == "POST":

            technician = request.form.get(
                "technician", ""
            ).strip()

            repair_action = request.form.get(
                "repair_action", ""
            ).strip()

            repair_notes = request.form.get(
                "repair_notes", ""
            ).strip()

            started_at = request.form.get(
                "started_at", ""
            ).strip()

            resolved_at = request.form.get(
                "resolved_at", ""
            ).strip()

            status = request.form.get(
                "status", "Under Repair"
            ).strip()

            allowed_statuses = (
                "Reported", "Under Repair", "Resolved"
            )

            if status not in ISSUE_STATUSES or not is_valid_issue_transition(issue["status"], status):
                error = "Invalid issue status."

            elif not technician or not repair_action:
                error = (
                    "Technician name and repair action are required."
                )

            elif len(technician) > 100:
                error = "Technician name cannot exceed 100 characters."

            elif len(repair_action) > 1000:
                error = "Repair action cannot exceed 1000 characters."

            elif len(repair_notes) > 2000:
                error = "Additional notes cannot exceed 2000 characters."

            elif started_at or resolved_at:
                try:
                    started_datetime = (
                        datetime.fromisoformat(started_at)
                        if started_at
                        else None
                    )
                    resolved_datetime = (
                        datetime.fromisoformat(resolved_at)
                        if resolved_at
                        else None
                    )
                except ValueError:
                    error = "Repair dates must use a valid date and time."
                else:
                    if resolved_datetime and not started_datetime:
                        error = "Enter a start date and time before the resolved date and time."
                    elif (
                        resolved_datetime
                        and started_datetime
                        and resolved_datetime < started_datetime
                    ):
                        error = "Resolved date and time cannot be before the start date and time."

            if error is None:

                db.execute("""
                    INSERT INTO repair_events (
                        issue_id, technician, repair_action, repair_notes,
                        started_at, resolved_at, created_by_user_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    issue_id, technician, repair_action, repair_notes,
                    started_at or None, resolved_at or None, g.user["id"]
                ))

                db.execute("""
                    UPDATE issues
                    SET status = ?, updated_by_user_id = ?
                    WHERE id = ?
                """, (status, g.user["id"], issue_id))

                synchronize_equipment_status(
                    db, issue["equipment_id"]
                )

                db.commit()

                flash(
                    "Repair record saved successfully!",
                    "success"
                )

                return redirect(
                    url_for(
                        "repair_detail",
                        issue_id=issue_id
                    )
                )

        if error:
            flash(error, "error")

        repair_events = db.execute("""
            SELECT repair_events.*, users.username AS created_by_username
            FROM repair_events
            LEFT JOIN users ON users.id = repair_events.created_by_user_id
            WHERE issue_id = ?
            ORDER BY id DESC
        """, (issue_id,)).fetchall()

        return render_template(
            "repair_detail.html",
            issue=issue,
            repair_events=repair_events,
            error=error
        )

    finally:
        db.close()


# ==================================================
# INITIALIZE REPAIR TABLE COMPATIBILITY
# ==================================================

# Schema changes are performed explicitly by init_db.py, never on app import.


# ==================================================
# START LOCAL APPLICATION
# ==================================================

if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
