
import os
from datetime import date
from io import BytesIO
from uuid import uuid4

import qrcode
from qrcode.image.svg import SvgPathFillImage
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, send_file
from werkzeug.utils import secure_filename

app = Flask(__name__)

COMPANY_NAME = "KYTECH"

app.config["UPLOAD_FOLDER"] = "uploads/employee_photos"
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
os.makedirs("database", exist_ok=True)

DATABASE = "database/employees.db"


# Connect to database
def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


# Create employee table
def create_table():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id TEXT UNIQUE,
            name TEXT NOT NULL,
            designation TEXT NOT NULL,
            department TEXT NOT NULL,
            joining_date TEXT NOT NULL,
            photo TEXT NOT NULL
        )
    """)

    conn.commit()
    conn.close()


# Home page
@app.route("/")
def home():
    conn = get_db()
    employees = conn.execute(
        "SELECT * FROM employees ORDER BY id DESC"
    ).fetchall()
    conn.close()

    return render_template(
        "index.html",
        company=COMPANY_NAME,
        employees=employees
    )


# Add employee page
@app.route("/add-employee", methods=["GET", "POST"])
def add_employee():

    if request.method == "POST":

        name = request.form["name"]
        designation = request.form["designation"]
        department = request.form["department"]
        joining_date = request.form["joining_date"]

        photo = request.files["photo"]

        if not photo or not photo.filename:
            return "Employee photo is required", 400

        allowed_extensions = {".jpg", ".jpeg", ".png"}
        extension = os.path.splitext(photo.filename)[1].lower()

        if extension not in allowed_extensions:
            return "Only JPG, JPEG and PNG images are allowed", 400

        filename = secure_filename(photo.filename)

        if not filename:
            return "Invalid filename", 400

        employee_id = None
        photo_path = None

        conn = get_db()

        try:
            cursor = conn.execute("""
                INSERT INTO employees
                (employee_id, name, designation,
                 department, joining_date, photo)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                "PENDING",
                name,
                designation,
                department,
                joining_date,
                "pending"
            ))

            base_id = f"KYT{cursor.lastrowid:04d}"
            employee_id = base_id
            suffix = 1
            while conn.execute(
                "SELECT 1 FROM employees WHERE employee_id = ?", (employee_id,)
            ).fetchone():
                employee_id = f"{base_id}-{suffix}"
                suffix += 1

            filename = f"{employee_id}_{filename}"
            photo.save(
                os.path.join(app.config["UPLOAD_FOLDER"], filename)
            )

            photo_path = filename

            conn.execute("""
                UPDATE employees
                SET employee_id = ?, photo = ?
                WHERE id = ?
            """, (employee_id, photo_path, cursor.lastrowid))

            conn.commit()

        except Exception:
            conn.rollback()
            raise

        finally:
            conn.close()

        return redirect(url_for(
            "view_id_card",
            employee_id=employee_id
        ))

    return render_template(
        "add_employee.html",
        company=COMPANY_NAME
    )


# Display employee ID card
@app.route("/id-card/<employee_id>")
def view_id_card(employee_id):

    conn = get_db()

    employee = conn.execute(
        "SELECT * FROM employees WHERE employee_id = ?",
        (employee_id,)
    ).fetchone()

    conn.close()

    if employee is None:
        return "Employee not found", 404

    return render_template(
        "id_card.html",
        company=COMPANY_NAME,
        employee=employee
    )


@app.route("/employees/<int:record_id>/edit", methods=["GET", "POST"])
def edit_employee(record_id):
    conn = get_db()
    try:
        employee = conn.execute(
            "SELECT * FROM employees WHERE id = ?", (record_id,)
        ).fetchone()
        if employee is None:
            return "Employee not found", 404

        fields = dict(employee)
        if request.method == "GET":
            return render_template("edit_employee.html", employee=fields, company=COMPANY_NAME)

        for field in ("employee_id", "name", "designation", "joining_date"):
            fields[field] = request.form.get(field, "").strip()

        def invalid(message, status=400):
            return render_template(
                "edit_employee.html", employee=fields, company=COMPANY_NAME, error=message
            ), status

        employee_id = fields["employee_id"]
        if not 1 <= len(employee_id) <= 48 or not all(
            char.isascii() and (char.isalnum() or char in "-_") for char in employee_id
        ) or not any(char.isalnum() for char in employee_id):
            return invalid("Use 1 to 48 letters, digits, hyphens, or underscores for the employee ID.")
        if not all(1 <= len(fields[key]) <= 70 for key in ("name", "designation")):
            return invalid("Enter a name and designation of up to 70 characters each.")
        try:
            fields["joining_date"] = date.fromisoformat(fields["joining_date"]).isoformat()
        except ValueError:
            return invalid("Enter a valid joining date.")

        photo = request.files.get("photo")
        new_path = None
        if photo and photo.filename:
            safe_name = secure_filename(photo.filename)
            extension = os.path.splitext(safe_name)[1].lower()
            if extension not in {".jpg", ".jpeg", ".png"}:
                return invalid("Choose a JPG, JPEG, or PNG photo.")
            fields["photo"] = f"{uuid4().hex}{extension}"
            new_path = os.path.join(app.config["UPLOAD_FOLDER"], fields["photo"])

        try:
            conn.execute(
                """UPDATE employees
                   SET employee_id = ?, name = ?, designation = ?, joining_date = ?,
                       photo = COALESCE(?, photo)
                   WHERE id = ?""",
                (employee_id, fields["name"], fields["designation"], fields["joining_date"],
                 fields["photo"] if new_path else None, record_id),
            )
            if new_path:
                photo.save(new_path)
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            return invalid("That employee ID is already in use.", 409)
        except Exception:
            conn.rollback()
            if new_path and os.path.isfile(new_path):
                os.unlink(new_path)
            raise

        return redirect(url_for("view_id_card", employee_id=employee_id))
    finally:
        conn.close()


@app.get("/id-card/<employee_id>/qr")
def employee_qr(employee_id):
    conn = get_db()
    try:
        employee = conn.execute(
            "SELECT employee_id FROM employees WHERE employee_id = ?", (employee_id,)
        ).fetchone()
    finally:
        conn.close()
    if employee is None:
        return "Employee not found", 404

    image = qrcode.make(employee["employee_id"], image_factory=SvgPathFillImage)
    buffer = BytesIO()
    image.save(buffer)
    buffer.seek(0)
    return send_file(buffer, mimetype="image/svg+xml")


# Serve uploaded employee photos
@app.route("/uploads/<filename>")
def uploaded_photo(filename):
    from flask import send_from_directory

    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        filename
    )


if __name__ == "__main__":
    create_table()
    app.run(host="0.0.0.0", port=5000, debug=True)

