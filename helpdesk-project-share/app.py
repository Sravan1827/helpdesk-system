import os
import secrets
from flask import Flask, render_template, request, redirect, session, flash
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import case

app = Flask(__name__)
# Prefer an environment secret in real use, with a generated fallback for local development.
app.secret_key = os.environ.get("FLASK_SECRET_KEY", secrets.token_hex(32))

app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///helpdesk.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

STATUS_NOT_ASSIGNED = "Not Assigned"
STATUS_IN_PROGRESS = "In Progress"
STATUS_COMPLETED = "Completed"

# ---------------- MODELS ---------------- #

class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(100), unique=True)
    roll_number = db.Column(db.String(50))
    department = db.Column(db.String(50))
    password = db.Column(db.String(200))
    role = db.Column(db.String(20))


class Authority(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    department = db.Column(db.String(50))


class Ticket(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100))
    description = db.Column(db.String(300))
    category = db.Column(db.String(50))
    priority = db.Column(db.String(20))
    status = db.Column(db.String(20))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    resolved_at = db.Column(db.DateTime)

    student_id = db.Column(db.Integer, db.ForeignKey('student.id'))
    authority_id = db.Column(db.Integer, db.ForeignKey('authority.id'))

    notification_sent = db.Column(db.Boolean, default=False)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.String(200))
    user_id = db.Column(db.Integer, db.ForeignKey('student.id'))
    is_read = db.Column(db.Boolean, default=False)


class Feedback(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.String(300))
    student_id = db.Column(db.Integer, db.ForeignKey('student.id'))
    ticket_id = db.Column(db.Integer, db.ForeignKey('ticket.id'))


def normalize_ticket_status(status, authority_id=None, resolved_at=None):
    # Fold older labels into the current three-state workflow used by the UI.
    if resolved_at or status in {STATUS_COMPLETED, "Resolved"}:
        return STATUS_COMPLETED

    if authority_id:
        return STATUS_IN_PROGRESS

    return STATUS_NOT_ASSIGNED


# ---------------- DB INIT ---------------- #

with app.app_context():
    db.create_all()

    # Allow local/demo admin credentials to be configured without hardcoding them in source.
    admin_email = os.environ.get("HELPDESK_ADMIN_EMAIL", "admin@gmail.com")
    admin_password = os.environ.get("HELPDESK_ADMIN_PASSWORD", "admin123")

    if not Student.query.filter_by(email=admin_email).first():
        db.session.add(Student(
            name="Admin",
            email=admin_email,
            roll_number="ADMIN001",
            department="Admin",
            password=generate_password_hash(admin_password),
            role="admin"
        ))

    # Keep the standard authority list available even when the database already has older seed data.
    default_authorities = [
        ("IT Support", "Technical"),
        ("Network Admin", "Network"),
        ("Transport Manager", "Transport"),
        ("Hostel Warden", "Hostel"),
        ("Canteen Manager", "Canteen"),
        ("Security Officer", "Security"),
        ("Management Office", "Management"),
    ]

    existing_departments = {authority.department for authority in Authority.query.all()}

    for name, department in default_authorities:
        if department not in existing_departments:
            # Add only missing departments so we do not duplicate authorities on later runs.
            db.session.add(Authority(name=name, department=department))

    # Normalize older stored statuses so existing tickets follow the current workflow.
    for ticket in Ticket.query.all():
        ticket.status = normalize_ticket_status(ticket.status, ticket.authority_id, ticket.resolved_at)

    db.session.commit()


# ---------------- PRIORITY ---------------- #

def get_priority(desc):
    desc = desc.lower()

    if any(w in desc for w in ["urgent", "down", "not working", "crash"]):
        return "High"
    elif any(w in desc for w in ["slow", "issue", "problem"]):
        return "Medium"
    return "Low"


# ---------------- SORT ---------------- #

def get_sorted_query(query):
    status_order = case(
        (Ticket.status == STATUS_COMPLETED, 2),
        else_=1
    )

    priority_order = case(
        (Ticket.priority == "High", 1),
        (Ticket.priority == "Medium", 2),
        else_=3
    )

    return query.order_by(status_order, priority_order)


# ---------------- ROUTES ---------------- #

@app.route('/', methods=['GET', 'POST'])
# Added a direct /login route so auth links from the register page work correctly.
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        user = Student.query.filter_by(email=request.form['email']).first()

        if user and check_password_hash(user.password, request.form['password']):
            session['user_id'] = user.id
            session['role'] = user.role

            return redirect('/admin' if user.role == "admin" else '/dashboard')

        flash("Invalid credentials")

    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        if Student.query.filter_by(email=request.form['email']).first():
            flash("User already exists")
            return redirect('/register')

        db.session.add(Student(
            name=request.form['name'],
            email=request.form['email'],
            roll_number=request.form['roll'],
            department=request.form['dept'],
            password=generate_password_hash(request.form['password']),
            role="student"
        ))

        db.session.commit()
        flash("Registered successfully")
        return redirect('/')

    return render_template('register.html')


@app.route('/dashboard')
def dashboard():
    if not session.get('user_id'):
        return redirect('/')

    user = Student.query.get(session['user_id'])
    # Build a small lookup so templates can show authority names instead of raw ids.
    authority_lookup = {authority.id: authority.name for authority in Authority.query.all()}

    tickets = get_sorted_query(
        Ticket.query.filter_by(student_id=session['user_id'])
    ).all()

    notifications = Notification.query.filter_by(
        user_id=session['user_id'], is_read=False
    ).all()

    for n in notifications:
        n.is_read = True
    db.session.commit()

    return render_template('dashboard.html', tickets=tickets, notifications=notifications, user=user, authority_lookup=authority_lookup)


# 🔥 NEW FEATURE: EDIT PROFILE
@app.route('/edit_profile', methods=['GET', 'POST'])
def edit_profile():
    if not session.get('user_id'):
        return redirect('/')

    user = Student.query.get(session['user_id'])

    if request.method == 'POST':
        user.name = request.form['name']
        user.roll_number = request.form['roll']
        user.department = request.form['dept']

        db.session.commit()
        flash("Profile updated successfully")

        return redirect('/dashboard')

    return render_template('edit_profile.html', user=user)


@app.route('/admin')
def admin_panel():
    if not session.get('user_id') or session.get('role') != 'admin':
        return redirect('/')

    search = request.args.get('search')
    # Reuse authority names in the list view so admins do not see only numeric ids.
    authority_lookup = {authority.id: authority.name for authority in Authority.query.all()}

    if search:
        search = search.strip()

    query = Ticket.query.join(Student)

    if search:
        query = query.filter(
            (Student.name.ilike(f"%{search}%")) |
            (Student.roll_number.ilike(f"%{search}%")) |
            (Student.department.ilike(f"%{search}%"))
        )

    tickets = get_sorted_query(query).all()

    return render_template('admin.html', tickets=tickets, search=search, authority_lookup=authority_lookup)


@app.route('/create', methods=['GET', 'POST'])
def create_ticket():
    if not session.get('user_id'):
        return redirect('/')

    if request.method == 'POST':
        desc = request.form['description']

        db.session.add(Ticket(
            title=request.form['title'],
            description=desc,
            category=request.form['category'],
            priority=get_priority(desc),
            student_id=session['user_id'],
            # New tickets begin unassigned until an admin routes them to an authority.
            authority_id=None,
            status=STATUS_NOT_ASSIGNED
        ))

        db.session.commit()
        flash("Ticket created successfully")

        return redirect('/dashboard')

    return render_template('create_ticket.html')


@app.route('/ticket/<int:id>', methods=['GET', 'POST'])
def view_ticket(id):
    if not session.get('user_id'):
        return redirect('/')

    ticket = Ticket.query.get(id)

    if not ticket:
        flash("Ticket not found")
        return redirect('/dashboard')

    if session.get('role') != 'admin' and ticket.student_id != session['user_id']:
        flash("Unauthorized access")
        return redirect('/dashboard')

    student = Student.query.get(ticket.student_id)
    authorities = Authority.query.all()
    feedbacks = Feedback.query.filter_by(ticket_id=id).all()

    if request.method == 'POST' and session.get('role') == 'admin':
        # Remember the old status so reopening a completed ticket can clear resolved state cleanly.
        previous_status = ticket.status
        selected_authority = request.form.get('authority_id')
        selected_status = request.form.get('status')

        # Allow admins to leave a ticket unassigned until the right authority is chosen.
        ticket.authority_id = int(selected_authority) if selected_authority else None
        ticket.status = normalize_ticket_status(selected_status, ticket.authority_id)

        # Keep the workflow strict: a ticket must be assigned before it can be completed.
        if selected_status == STATUS_COMPLETED and not ticket.authority_id:
            flash("Assign an authority before marking the ticket completed")
            return redirect(f'/ticket/{id}')

        # Only stamp resolution time and notify the student the first time the ticket is completed.
        if selected_status == STATUS_COMPLETED:
            ticket.status = STATUS_COMPLETED

        if ticket.status == STATUS_COMPLETED and not ticket.notification_sent:
            ticket.resolved_at = datetime.utcnow()

            db.session.add(Notification(
                message=f"{ticket.title} resolved",
                user_id=ticket.student_id
            ))

            ticket.notification_sent = True
        # If an admin reopens the ticket, remove the resolved markers so the workflow stays accurate.
        elif previous_status == STATUS_COMPLETED and ticket.status != STATUS_COMPLETED:
            ticket.resolved_at = None
            ticket.notification_sent = False

        db.session.commit()
        flash("Updated successfully")

    return render_template('view_ticket.html',
                           ticket=ticket,
                           student=student,
                           authorities=authorities,
                           feedbacks=feedbacks)


@app.route('/feedback/<int:id>', methods=['GET', 'POST'])
def feedback(id):
    # Feedback is only available to signed-in students.
    if not session.get('user_id'):
        return redirect('/')

    ticket = Ticket.query.get(id)

    if not ticket or normalize_ticket_status(ticket.status, ticket.authority_id, ticket.resolved_at) != STATUS_COMPLETED:
        flash("Cannot give feedback yet")
        return redirect('/dashboard')

    # Prevent one student from submitting feedback on someone else's ticket.
    if ticket.student_id != session['user_id']:
        flash("Unauthorized access")
        return redirect('/dashboard')

    existing = Feedback.query.filter_by(
        ticket_id=id,
        student_id=session['user_id']
    ).first()

    if existing:
        flash("Feedback already submitted")
        return redirect('/dashboard')

    if request.method == 'POST':
        db.session.add(Feedback(
            message=request.form['message'],
            student_id=session['user_id'],
            ticket_id=id
        ))
        db.session.commit()

        flash("Feedback submitted successfully")
        return redirect('/dashboard')

    return render_template('feedback.html', id=id)


@app.route('/logout')
def logout():
    session.clear()
    flash("Logged out successfully")
    return redirect('/')


if __name__ == '__main__':
    app.run(debug=True)
