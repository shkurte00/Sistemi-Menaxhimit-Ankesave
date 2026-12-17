from io import BytesIO
from io import StringIO
import csv

from flask import Flask, render_template, request, redirect, url_for, session, jsonify, send_file
import mysql.connector
import bcrypt
import os
import smtplib
import secrets
from datetime import datetime, timedelta
from email.message import EmailMessage
from html import escape
from werkzeug.utils import secure_filename
from flask import send_from_directory
from authlib.integrations.flask_client import OAuth
from authlib.integrations.base_client import OAuthError
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

def load_environment_file(filename='.env'):
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
    if not os.path.isfile(env_path):
        return

    with open(env_path, 'r', encoding='utf-8') as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            os.environ.setdefault(key.strip(), value.strip())

load_environment_file()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY')
if not app.secret_key:
    raise RuntimeError('Set SECRET_KEY in the environment or .env file.')
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.getenv('COOKIE_SECURE', 'false').lower() == 'true',
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

oauth = OAuth(app)
oauth.register(
    'google',
    client_id=os.getenv('GOOGLE_CLIENT_ID'),
    client_secret=os.getenv('GOOGLE_CLIENT_SECRET'),
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={'scope': 'openid email profile'}
)
oauth.register(
    'facebook',
    client_id=os.getenv('FACEBOOK_CLIENT_ID'),
    client_secret=os.getenv('FACEBOOK_CLIENT_SECRET'),
    api_base_url='https://graph.facebook.com/',
    access_token_url='https://graph.facebook.com/oauth/access_token',
    authorize_url='https://www.facebook.com/dialog/oauth',
    client_kwargs={'scope': 'email public_profile'}
)
oauth.register(
    'github',
    client_id=os.getenv('GITHUB_CLIENT_ID'),
    client_secret=os.getenv('GITHUB_CLIENT_SECRET'),
    api_base_url='https://api.github.com/',
    access_token_url='https://github.com/login/oauth/access_token',
    authorize_url='https://github.com/login/oauth/authorize',
    client_kwargs={'scope': 'read:user user:email'}
)

VALID_STATUSES = ('Në pritje', 'Në shqyrtim', 'Zgjidhur', 'Refuzuar')
VALID_PRIORITIES = ('E ulët', 'Mesatare', 'E lartë')
ALLOWED_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg', 'gif', 'txt', 'doc', 'docx'}
login_failures = {}
schema_initialized = False

def configured_oauth_providers():
    provider_credentials = {
        'google': ('GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET'),
        'facebook': ('FACEBOOK_CLIENT_ID', 'FACEBOOK_CLIENT_SECRET'),
        'github': ('GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET')
    }
    return [
        name
        for name, (client_id_key, client_secret_key) in provider_credentials.items()
        if os.getenv(client_id_key) and os.getenv(client_secret_key)
    ]

def oauth_provider_options():
    configured = set(configured_oauth_providers())
    providers = [
        {'name': 'google', 'label': 'Google / Gmail', 'icon': 'google'},
        {'name': 'facebook', 'label': 'Facebook', 'icon': 'facebook-f'},
        {'name': 'github', 'label': 'GitHub', 'icon': 'github'}
    ]
    for provider in providers:
        provider['enabled'] = provider['name'] in configured
    return providers

def get_db_connection():
    global schema_initialized
    connection = mysql.connector.connect(
        host=os.getenv('MYSQL_HOST', 'localhost'),
        user=os.getenv('MYSQL_USER', 'root'),
        password=os.getenv('MYSQL_PASSWORD'),
        database=os.getenv('MYSQL_DATABASE', 'complaint_db')
    )
    if not schema_initialized:
        cursor = connection.cursor()
        cursor.execute("SHOW COLUMNS FROM users")
        user_columns = {row[0] for row in cursor.fetchall()}
        if 'password' in user_columns:
            cursor.execute("ALTER TABLE users MODIFY COLUMN password VARCHAR(255) NULL")
        if 'email_verified' not in user_columns:
            cursor.execute("""
                ALTER TABLE users
                ADD COLUMN email_verified BOOLEAN NOT NULL DEFAULT FALSE
            """)
            cursor.execute("UPDATE users SET email_verified = TRUE")
        if 'email_verified_at' not in user_columns:
            cursor.execute("ALTER TABLE users ADD COLUMN email_verified_at DATETIME NULL")
        if 'phone' not in user_columns:
            cursor.execute("ALTER TABLE users ADD COLUMN phone VARCHAR(30) NULL")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS email_verification_tokens (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                token_hash VARCHAR(255) NOT NULL,
                expires_at DATETIME NOT NULL,
                used_at DATETIME NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS oauth_accounts (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                provider VARCHAR(32) NOT NULL,
                provider_user_id VARCHAR(255) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY unique_provider_account (provider, provider_user_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("SHOW COLUMNS FROM complaints")
        complaint_columns = {row[0] for row in cursor.fetchall()}
        if 'assigned_admin_id' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN assigned_admin_id INT NULL")
        if 'due_at' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN due_at DATETIME NULL")
        if 'resolution_notes' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN resolution_notes TEXT NULL")
        if 'resolved_by_user_id' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN resolved_by_user_id INT NULL")
        if 'resolved_at' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN resolved_at DATETIME NULL")
        if 'closed_at' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN closed_at DATETIME NULL")
        if 'reopen_reason' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN reopen_reason VARCHAR(255) NULL")
        if 'tracking_token' not in complaint_columns:
            cursor.execute("ALTER TABLE complaints ADD COLUMN tracking_token VARCHAR(32) NULL")
            cursor.execute("""
                UPDATE complaints
                SET tracking_token = LOWER(HEX(RANDOM_BYTES(12)))
                WHERE tracking_token IS NULL
            """)
            cursor.execute("""
                ALTER TABLE complaints
                MODIFY COLUMN tracking_token VARCHAR(32) NOT NULL,
                ADD UNIQUE INDEX unique_complaint_tracking_token (tracking_token)
            """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                token_hash VARCHAR(255) NOT NULL,
                expires_at DATETIME NOT NULL,
                used_at DATETIME NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS complaint_comments (
                id INT AUTO_INCREMENT PRIMARY KEY,
                complaint_id INT NOT NULL,
                user_id INT NOT NULL,
                comment TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (complaint_id) REFERENCES complaints(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS complaint_attachments (
                id INT AUTO_INCREMENT PRIMARY KEY,
                complaint_id INT NOT NULL,
                uploaded_by INT NOT NULL,
                original_name VARCHAR(255) NOT NULL,
                stored_name VARCHAR(255) NOT NULL,
                size INT UNSIGNED NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (complaint_id) REFERENCES complaints(id) ON DELETE CASCADE,
                FOREIGN KEY (uploaded_by) REFERENCES users(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS complaint_ratings (
                id INT AUTO_INCREMENT PRIMARY KEY,
                complaint_id INT NOT NULL,
                user_id INT NOT NULL,
                rating TINYINT UNSIGNED NOT NULL,
                feedback TEXT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY unique_complaint_rating (complaint_id),
                FOREIGN KEY (complaint_id) REFERENCES complaints(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                CONSTRAINT valid_complaint_rating CHECK (rating BETWEEN 1 AND 5)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                title VARCHAR(150) NOT NULL,
                message VARCHAR(500) NOT NULL,
                link VARCHAR(255) NULL,
                is_read BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                INDEX idx_notifications_user_read (user_id, is_read, created_at)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NULL,
                action VARCHAR(100) NOT NULL,
                entity_type VARCHAR(50) NOT NULL,
                entity_id INT NULL,
                details TEXT NULL,
                ip_address VARCHAR(45) NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL,
                INDEX idx_audit_created (created_at)
            )
        """)
        connection.commit()
        cursor.close()
        schema_initialized = True
    return connection

def create_notification(cursor, user_id, title, message, link=''):
    cursor.execute("""
        INSERT INTO notifications (user_id, title, message, link)
        VALUES (%s, %s, %s, %s)
    """, (user_id, title, message, link or None))

def record_audit(cursor, action, entity_type, entity_id=None, details='', user_id=None):
    cursor.execute("""
        INSERT INTO audit_logs (
            user_id, action, entity_type, entity_id, details, ip_address
        ) VALUES (%s, %s, %s, %s, %s, %s)
    """, (
        user_id if user_id is not None else session.get('user_id'),
        action,
        entity_type,
        entity_id,
        details,
        request.remote_addr
    ))

def create_due_notifications(cursor):
    cursor.execute("""
        SELECT c.id, c.user_id, c.assigned_admin_id, c.due_at
        FROM complaints c
        WHERE c.status NOT IN ('Zgjidhur', 'Refuzuar')
          AND c.due_at IS NOT NULL
          AND c.due_at < NOW()
    """)
    overdue = cursor.fetchall()
    for complaint in overdue:
        message = f"Ankesa #{complaint['id']} ka kaluar afatin e zgjidhjes."
        recipients = {
            complaint['user_id'],
            complaint['assigned_admin_id']
        }
        for user_id in recipients:
            if user_id:
                cursor.execute("""
                    SELECT 1
                    FROM notifications
                    WHERE user_id = %s
                      AND title = 'Afati i ankesës ka skaduar'
                      AND message = %s
                      AND created_at >= DATE_SUB(NOW(), INTERVAL 24 HOUR)
                    LIMIT 1
                """, (user_id, message))
                if cursor.fetchone():
                    continue
                create_notification(
                    cursor,
                    user_id,
                    'Afati i ankesës ka skaduar',
                    message,
                    url_for('admin_dashboard' if user_id == complaint['assigned_admin_id'] else 'index')
                )
    return len(overdue)

def get_oauth_user(provider, token):
    if provider == 'google':
        user_info = token.get('userinfo')
        if not user_info:
            user_info = oauth.google.userinfo()
        if not user_info.get('email') or not user_info.get('sub'):
            raise ValueError('Google nuk dha identitet të vlefshëm.')
        if user_info.get('email_verified') is False:
            raise ValueError('Email-i Google nuk është verifikuar.')
        return {
            'id': str(user_info['sub']),
            'email': user_info['email'].strip().lower(),
            'name': (user_info.get('name') or user_info['email']).strip()
        }

    if provider == 'facebook':
        user_info = oauth.facebook.get('me?fields=id,name,email').json()
        provider_label = 'Facebook'
    else:
        user_info = oauth.github.get('user').json()
        provider_label = 'GitHub'
        if not user_info.get('email'):
            emails = oauth.github.get('user/emails').json()
            verified_email = next(
                (
                    item['email']
                    for item in emails
                    if item.get('verified') and item.get('primary')
                ),
                None
            )
            user_info['email'] = verified_email

    if not user_info.get('email') or not user_info.get('id'):
        raise ValueError(f'{provider_label} nuk dha email dhe identitet të vlefshëm.')
    return {
        'id': str(user_info['id']),
        'email': user_info['email'].strip().lower(),
        'name': (user_info.get('name') or user_info['email']).strip()
    }

def login_oauth_user(provider, oauth_user):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT u.id, u.full_name, u.role
        FROM oauth_accounts oa
        JOIN users u ON u.id = oa.user_id
        WHERE oa.provider = %s AND oa.provider_user_id = %s
    """, (provider, oauth_user['id']))
    user = cursor.fetchone()

    if not user:
        cursor.execute("SELECT id, full_name, role FROM users WHERE email = %s", (oauth_user['email'],))
        user = cursor.fetchone()
        if not user:
            cursor.execute(
                """
                INSERT INTO users (
                    full_name, email, password, role, email_verified, email_verified_at
                ) VALUES (%s, %s, NULL, 'client', TRUE, NOW())
                """,
                (oauth_user['name'], oauth_user['email'])
            )
            user = {
                'id': cursor.lastrowid,
                'full_name': oauth_user['name'],
                'role': 'client'
            }
        cursor.execute("""
            INSERT INTO oauth_accounts (user_id, provider, provider_user_id)
            VALUES (%s, %s, %s)
        """, (user['id'], provider, oauth_user['id']))
        conn.commit()

    cursor.close()
    conn.close()
    session.clear()
    session['user_id'] = user['id']
    session['full_name'] = user['full_name']
    session['role'] = user['role']
    session.permanent = True

def build_system_pdf(stats, users, categories, complaints, history, comments, attachments):
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=1 * cm,
        leftMargin=1 * cm,
        topMargin=1 * cm,
        bottomMargin=1 * cm,
        title='Raporti i Sistemit'
    )
    styles = getSampleStyleSheet()
    def pdf_cell(value, font_size=7):
        style = styles['BodyText']
        style.fontSize = font_size
        style.leading = font_size + 1
        return Paragraph(escape(str(value or '')), style)

    story = [
        Paragraph('Raporti i Sistemit', styles['Title']),
        Paragraph(
            f"Gjeneruar më {datetime.now().strftime('%d/%m/%Y %H:%M')}",
            styles['Normal']
        ),
        Spacer(1, 0.4 * cm),
        Paragraph('Përmbledhja', styles['Heading2'])
    ]

    summary_data = [
        ['Totali i ankesave', 'Në pritje', 'Në shqyrtim', 'Të zgjidhura', 'Të refuzuara'],
        [
            str(stats.get('total') or 0),
            str(stats.get('pending') or 0),
            str(stats.get('reviewing') or 0),
            str(stats.get('resolved') or 0),
            str(stats.get('rejected') or 0)
        ]
    ]
    story.append(Table(summary_data, repeatRows=1, style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0ea5e9')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold')
    ])))

    story.extend([Spacer(1, 0.5 * cm), Paragraph('Përdoruesit', styles['Heading2'])])
    user_rows = [['ID', 'Emri', 'Email', 'Roli', 'Data']]
    for user in users:
        created_at = user['created_at']
        user_rows.append([
            str(user['id']),
            pdf_cell(user['full_name']),
            pdf_cell(user['email']),
            pdf_cell(user['role']),
            pdf_cell(created_at.strftime('%d/%m/%Y') if hasattr(created_at, 'strftime') else created_at)
        ])
    story.append(LongTable(user_rows, repeatRows=1, colWidths=[1 * cm, 5 * cm, 7 * cm, 3 * cm, 3 * cm], style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#334155')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold')
    ])))

    story.extend([Spacer(1, 0.5 * cm), Paragraph('Kategoritë', styles['Heading2'])])
    category_rows = [['ID', 'Emri', 'Përshkrimi']]
    for category in categories:
        category_rows.append([
            str(category['id']),
            pdf_cell(category['name']),
            pdf_cell(category.get('description'))
        ])
    story.append(LongTable(category_rows, repeatRows=1, colWidths=[1 * cm, 6 * cm, 18 * cm], style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#334155')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold')
    ])))

    story.extend([Spacer(1, 0.5 * cm), Paragraph('Ankesat', styles['Heading2'])])
    complaint_rows = [[
        'ID', 'Klienti', 'Titulli', 'Kategoria', 'Forma', 'Prioriteti', 'Statusi',
        'Data', 'Afati', 'Administratori', 'Përshkrimi', 'Përgjigjja'
    ]]
    for complaint in complaints:
        created_at = complaint['created_at']
        due_at = complaint.get('due_at')
        complaint_rows.append([
            str(complaint['id']),
            pdf_cell(complaint['full_name']),
            pdf_cell(complaint['title']),
            pdf_cell(complaint['category_name']),
            pdf_cell(complaint['complaint_type']),
            pdf_cell(complaint['priority']),
            pdf_cell(complaint['status']),
            pdf_cell(created_at.strftime('%d/%m/%Y') if hasattr(created_at, 'strftime') else created_at),
            pdf_cell(due_at.strftime('%d/%m/%Y %H:%M') if hasattr(due_at, 'strftime') else due_at),
            pdf_cell(complaint['assigned_admin_name']),
            pdf_cell(complaint['description']),
            pdf_cell(complaint.get('admin_response'))
        ])
    story.append(LongTable(
        complaint_rows,
        repeatRows=1,
        colWidths=[0.7 * cm, 1.6 * cm, 2.5 * cm, 1.8 * cm, 1.4 * cm, 1.4 * cm, 1.7 * cm,
                   1.5 * cm, 1.8 * cm, 1.8 * cm, 4.2 * cm, 4.2 * cm],
        style=TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#334155')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, -1), 7)
        ])
    ))

    story.extend([Spacer(1, 0.5 * cm), Paragraph('Historiku i statusit', styles['Heading2'])])
    history_rows = [['Ankesa', 'Statusi', 'Data', 'Ndryshuar nga']]
    for item in history:
        history_rows.append([
            str(item['complaint_id']),
            pdf_cell(item['status']),
            pdf_cell(item['created_at']),
            pdf_cell(item['changed_by_name'])
        ])
    story.append(LongTable(history_rows, repeatRows=1, colWidths=[2 * cm, 5 * cm, 5 * cm, 8 * cm], style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#334155')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold')
    ])))

    story.extend([Spacer(1, 0.5 * cm), Paragraph('Komentet', styles['Heading2'])])
    comment_rows = [['Ankesa', 'Përdoruesi', 'Roli', 'Data', 'Komenti']]
    for item in comments:
        comment_rows.append([
            str(item['complaint_id']),
            pdf_cell(item['full_name']),
            pdf_cell(item['role']),
            pdf_cell(item['created_at']),
            pdf_cell(item['comment'])
        ])
    story.append(LongTable(comment_rows, repeatRows=1, colWidths=[2 * cm, 5 * cm, 3 * cm, 5 * cm, 12 * cm], style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#334155')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold')
    ])))

    story.extend([Spacer(1, 0.5 * cm), Paragraph('Bashkëngjitjet', styles['Heading2'])])
    attachment_rows = [['Ankesa', 'Skedari', 'Ngarkuar nga', 'Madhësia', 'Data']]
    for item in attachments:
        attachment_rows.append([
            str(item['complaint_id']),
            pdf_cell(item['original_name']),
            pdf_cell(item['uploaded_by_name']),
            pdf_cell(f"{item['size']} bytes"),
            pdf_cell(item['created_at'])
        ])
    story.append(LongTable(attachment_rows, repeatRows=1, colWidths=[2 * cm, 8 * cm, 6 * cm, 4 * cm, 5 * cm], style=TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#334155')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold')
    ])))
    document.build(story)
    buffer.seek(0)
    return buffer

def send_complaint_email(complaint_id, client_name, client_email, category_name,
                         complaint_type, priority, description, tracking_url=''):
    sender = os.getenv('GMAIL_ADDRESS', '').strip()
    app_password = os.getenv('GMAIL_APP_PASSWORD', '').strip()
    recipient = os.getenv('ADMIN_EMAIL', sender).strip()

    if not sender or not app_password or not recipient:
        app.logger.warning(
            'Njoftimi me email nuk u dërgua: konfiguro GMAIL_ADDRESS, '
            'GMAIL_APP_PASSWORD dhe ADMIN_EMAIL.'
        )
        return False, 'Email-i nuk është konfiguruar.'

    urgent_label = 'PO' if priority == 'E lartë' else 'JO'
    created_at = datetime.now().strftime('%d/%m/%Y %H:%M')
    subject = (
        f"[URGJENTE] Ankesa #{complaint_id} - {category_name}"
        if priority == 'E lartë'
        else f"Ankesa #{complaint_id} - {category_name}"
    )

    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = recipient
    if client_email:
        message['Reply-To'] = client_email

    plain_text = (
        f"U pranua një ankesë e re.\n\n"
        f"ID: #{complaint_id}\n"
        f"Ankuesi: {client_name}\n"
        f"Email i ankuesit: {client_email or 'Nuk është dhënë'}\n"
        f"Kategoria: {category_name}\n"
        f"Forma: {complaint_type}\n"
        f"Urgjente: {urgent_label}\n"
        f"Prioriteti: {priority}\n"
        f"Ora: {created_at}\n"
        f"Statusi: Në pritje\n\n"
        f"Mesazhi:\n{description}"
        + (f"\n\nNdjekja publike: {tracking_url}" if tracking_url else '')
    )

    html_body = f"""
    <h2>Ankesë e re #{escape(str(complaint_id))}</h2>
    <table cellpadding="6">
      <tr><td><strong>Ankuesi</strong></td><td>{escape(client_name)}</td></tr>
      <tr><td><strong>Email</strong></td><td>{escape(client_email or 'Nuk është dhënë')}</td></tr>
      <tr><td><strong>Kategoria</strong></td><td>{escape(category_name)}</td></tr>
      <tr><td><strong>Forma</strong></td><td>{escape(complaint_type)}</td></tr>
      <tr><td><strong>Prioriteti</strong></td><td>{escape(priority)}</td></tr>
      <tr><td><strong>Urgjente</strong></td><td>{urgent_label}</td></tr>
      <tr><td><strong>Ora</strong></td><td>{escape(created_at)}</td></tr>
      <tr><td><strong>Statusi</strong></td><td>Në pritje</td></tr>
      {f'<tr><td><strong>Ndjekja publike</strong></td><td>{escape(tracking_url)}</td></tr>' if tracking_url else ''}
    </table>
    <h3>Mesazhi</h3>
    <p>{escape(description).replace(chr(10), '<br>')}</p>
    """

    message.set_content(plain_text)
    message.add_alternative(html_body, subtype='html')

    try:
        with smtplib.SMTP(os.getenv('SMTP_HOST', 'smtp.gmail.com'),
                          int(os.getenv('SMTP_PORT', '587'))) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(sender, app_password)
            smtp.send_message(message)
        return True, 'Email-i u dërgua.'
    except (smtplib.SMTPException, OSError, ValueError) as error:
        app.logger.error('Gabim në dërgimin e email-it: %s', error)
        return False, 'Email-i nuk u dërgua.'

def send_reset_email(recipient, reset_url):
    sender = os.getenv('GMAIL_ADDRESS', '').strip()
    app_password = os.getenv('GMAIL_APP_PASSWORD', '').strip()
    if not sender or not app_password:
        app.logger.warning('Resetimi i fjalëkalimit nuk u dërgua: SMTP nuk është konfiguruar.')
        return False

    message = EmailMessage()
    message['Subject'] = 'Resetimi i fjalëkalimit'
    message['From'] = sender
    message['To'] = recipient
    message.set_content(
        "Për të ndryshuar fjalëkalimin, hapni këtë lidhje brenda 30 minutash:\n"
        f"{reset_url}\n\nNëse nuk e kërkuat ju këtë veprim, injorojeni këtë email."
    )
    try:
        with smtplib.SMTP(os.getenv('SMTP_HOST', 'smtp.gmail.com'),
                          int(os.getenv('SMTP_PORT', '587'))) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(sender, app_password)
            smtp.send_message(message)
        return True
    except (smtplib.SMTPException, OSError, ValueError) as error:
        app.logger.error('Gabim në dërgimin e reset email-it: %s', error)
        return False

def send_status_email(complaint_id, recipient, status, admin_response=''):
    sender = os.getenv('GMAIL_ADDRESS', '').strip()
    app_password = os.getenv('GMAIL_APP_PASSWORD', '').strip()
    if not sender or not app_password or not recipient:
        return False

    message = EmailMessage()
    message['Subject'] = f"Ankesa #{complaint_id} u përditësua"
    message['From'] = sender
    message['To'] = recipient
    plain_text = (
        f"Statusi i ankesës #{complaint_id} është: {status}.\n"
    )
    if admin_response:
        plain_text += f"\nPërgjigjja e administratorit:\n{admin_response}\n"

    message.set_content(plain_text)
    try:
        with smtplib.SMTP(os.getenv('SMTP_HOST', 'smtp.gmail.com'),
                          int(os.getenv('SMTP_PORT', '587'))) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(sender, app_password)
            smtp.send_message(message)
        return True
    except (smtplib.SMTPException, OSError, ValueError) as error:
        app.logger.error('Gabim në dërgimin e njoftimit të statusit: %s', error)
        return False

def send_verification_email(recipient, verification_url):
    sender = os.getenv('GMAIL_ADDRESS', '').strip()
    app_password = os.getenv('GMAIL_APP_PASSWORD', '').strip()
    if not sender or not app_password:
        app.logger.warning('Verifikimi i email-it nuk u dërgua: SMTP nuk është konfiguruar.')
        return False

    message = EmailMessage()
    message['Subject'] = 'Verifikoni adresën tuaj të email-it'
    message['From'] = sender
    message['To'] = recipient
    message.set_content(
        "Për të aktivizuar llogarinë, hapni këtë lidhje brenda 24 orësh:\n"
        f"{verification_url}\n\nNëse nuk e krijuat këtë llogari, ignoroni këtë email."
    )
    try:
        with smtplib.SMTP(os.getenv('SMTP_HOST', 'smtp.gmail.com'),
                          int(os.getenv('SMTP_PORT', '587'))) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(sender, app_password)
            smtp.send_message(message)
        return True
    except (smtplib.SMTPException, OSError, ValueError) as error:
        app.logger.error('Gabim në dërgimin e email-it të verifikimit: %s', error)
        return False

@app.route('/')
def index():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template('index.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').encode('utf-8')

        failures = login_failures.get(email)
        if failures and failures['count'] >= 5:
            retry_at = failures['retry_at']
            if datetime.now() < retry_at:
                error = "Llogaria është bllokuar për disa minuta për shkak të shumë provave të dështuara."
                return render_template(
                    'login.html',
                    error=error,
                    oauth_providers=oauth_provider_options()
                )
            login_failures.pop(email, None)

        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        cursor.close()
        conn.close()

        if user and user['password'] and bcrypt.checkpw(password, user['password'].encode('utf-8')):
            if not user.get('email_verified'):
                error = "Verifikoni email-in para se të hyni në sistem."
                return render_template(
                    'login.html',
                    error=error,
                    oauth_providers=oauth_provider_options()
                )
            login_failures.pop(email, None)
            session['user_id'] = user['id']
            session['full_name'] = user['full_name']
            session['role'] = user['role']
            session.permanent = True
            return redirect(url_for('admin_dashboard' if user['role'] == 'admin' else 'index'))
        else:
            record = login_failures.setdefault(email, {'count': 0, 'retry_at': datetime.now()})
            record['count'] += 1
            if record['count'] >= 5:
                record['retry_at'] = datetime.now() + timedelta(minutes=10)
            error = "Email-i ose fjalëkalimi është i pasaktë."

    return render_template(
        'login.html',
        error=error,
        oauth_providers=oauth_provider_options()
    )

@app.route('/oauth/<provider>')
def oauth_login(provider):
    if provider not in configured_oauth_providers():
        return "Ky metoda hyrjeje nuk është konfiguruar.", 503
    client = oauth.create_client(provider)
    redirect_uri = url_for('oauth_callback', provider=provider, _external=True)
    return client.authorize_redirect(redirect_uri)

@app.route('/oauth/<provider>/callback')
def oauth_callback(provider):
    if provider not in configured_oauth_providers():
        return "Ky metoda hyrjeje nuk është konfiguruar.", 503
    try:
        client = oauth.create_client(provider)
        token = client.authorize_access_token()
        oauth_user = get_oauth_user(provider, token)
        login_oauth_user(provider, oauth_user)
    except (OAuthError, ValueError, KeyError) as error:
        app.logger.warning('Hyrja OAuth dështoi: %s', error)
        return render_template(
            'login.html',
            error=str(error),
            oauth_providers=oauth_provider_options()
        ), 401

    return redirect(url_for('admin_dashboard' if session.get('role') == 'admin' else 'index'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    error = None
    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').encode('utf-8')

        if len(full_name) < 2:
            error = "Emri i plotë duhet të ketë të paktën 2 karaktere."
        elif '@' not in email or '.' not in email:
            error = "Email-i i dhënë nuk është i vlefshëm."
        elif len(password) < 8:
            error = "Fjalëkalimi duhet të ketë të paktën 8 karaktere."

        if error:
            return render_template(
                'register.html',
                error=error,
                oauth_providers=oauth_provider_options()
            )

        hashed = bcrypt.hashpw(password, bcrypt.gensalt()).decode('utf-8')
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id FROM users WHERE email = %s", (email,))
        if cursor.fetchone():
            error = "Ky email ekziston tashmë!"
        else:
            cursor.execute(
                """
                INSERT INTO users (
                    full_name, email, password, role, email_verified
                ) VALUES (%s, %s, %s, 'client', FALSE)
                """,
                (full_name, email, hashed)
            )
            user_id = cursor.lastrowid
            token = secrets.token_urlsafe(32)
            token_hash = bcrypt.hashpw(token.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
            cursor.execute("""
                INSERT INTO email_verification_tokens (user_id, token_hash, expires_at)
                VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL 24 HOUR))
            """, (user_id, token_hash))
            conn.commit()
            cursor.close()
            conn.close()
            verification_url = url_for('verify_email', token=token, _external=True)
            send_verification_email(email, verification_url)
            return render_template(
                'login.html',
                message='Llogaria u krijua. Kontrolloni email-in për ta verifikuar.',
                oauth_providers=oauth_provider_options()
            )
        cursor.close()
        conn.close()

    return render_template(
        'register.html',
        error=error,
        oauth_providers=oauth_provider_options()
    )

@app.route('/verify-email/<token>')
def verify_email(token):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT id, user_id, token_hash
        FROM email_verification_tokens
        WHERE expires_at > NOW() AND used_at IS NULL
    """)
    valid_user_id = None
    valid_token_id = None
    for record in cursor.fetchall():
        if bcrypt.checkpw(token.encode('utf-8'), record['token_hash'].encode('utf-8')):
            valid_user_id = record['user_id']
            valid_token_id = record['id']
            break

    if not valid_user_id:
        cursor.close()
        conn.close()
        return render_template(
            'login.html',
            error='Lidhja e verifikimit është e pavlefshme ose ka skaduar.',
            oauth_providers=oauth_provider_options()
        ), 400

    cursor.execute("""
        UPDATE users
        SET email_verified = TRUE, email_verified_at = NOW()
        WHERE id = %s
    """, (valid_user_id,))
    cursor.execute("""
        UPDATE email_verification_tokens
        SET used_at = NOW()
        WHERE id = %s
    """, (valid_token_id,))
    conn.commit()
    cursor.close()
    conn.close()
    return render_template(
        'login.html',
        message='Email-i u verifikua me sukses. Tani mund të hyni.',
        oauth_providers=oauth_provider_options()
    )

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/profile', methods=['GET', 'POST'])
def profile():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    error = None
    message = None
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        phone = request.form.get('phone', '').strip()
        current_password = request.form.get('current_password', '').encode('utf-8')
        new_password = request.form.get('new_password', '').encode('utf-8')

        cursor.execute(
            "SELECT full_name, email, phone, password FROM users WHERE id = %s",
            (session['user_id'],)
        )
        user = cursor.fetchone()
        if len(full_name) < 2:
            error = 'Emri duhet të ketë të paktën 2 karaktere.'
        elif phone and (len(phone) < 7 or not phone.replace('+', '').replace(' ', '').isdigit()):
            error = 'Numri i telefonit nuk është i vlefshëm.'
        elif new_password and len(new_password) < 8:
            error = 'Fjalëkalimi i ri duhet të ketë të paktën 8 karaktere.'
        elif new_password and user['password'] and not bcrypt.checkpw(
            current_password,
            user['password'].encode('utf-8')
        ):
            error = 'Fjalëkalimi aktual është i pasaktë ose fjalëkalimi i ri është shumë i shkurtër.'
        else:
            updates = ['full_name = %s', 'phone = %s']
            params = [full_name, phone or None]
            if new_password:
                updates.append('password = %s')
                params.append(bcrypt.hashpw(new_password, bcrypt.gensalt()).decode('utf-8'))
            params.append(session['user_id'])
            cursor.execute(
                "UPDATE users SET " + ", ".join(updates) + " WHERE id = %s",
                tuple(params)
            )
            record_audit(
                cursor,
                'UPDATE_PROFILE',
                'user',
                session['user_id'],
                'Profili u përditësua'
            )
            conn.commit()
            session['full_name'] = full_name
            message = 'Profili u përditësua me sukses.'

    cursor.execute(
        "SELECT full_name, email, phone, role, email_verified, created_at FROM users WHERE id = %s",
        (session['user_id'],)
    )
    user = cursor.fetchone()
    cursor.close()
    conn.close()
    return render_template('profile.html', user=user, error=error, message=message)

@app.route('/complaints/new', methods=['GET', 'POST'])
def create_complaint_page():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    error = None
    if request.method == 'POST':
        complaint_type = (request.form.get('complaint_type') or 'Online').strip()
        category_name = (request.form.get('category') or 'Tjetër').strip()
        priority = (request.form.get('priority') or 'Mesatare').strip()
        description = (request.form.get('description') or '').strip()

        if len(description) < 10:
            error = "Përshkrimi duhet të ketë të paktën 10 karaktere."
        elif priority not in VALID_PRIORITIES:
            error = "Niveli i urgjencës nuk është i vlefshëm."
        else:
            title = f"[{category_name}] Ankesë {complaint_type}"
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)

            cursor.execute(
                "SELECT id FROM categories WHERE LOWER(name) = LOWER(%s) LIMIT 1",
                (category_name,)
            )
            category_row = cursor.fetchone()
            if not category_row:
                cursor.execute("SELECT id FROM categories ORDER BY id ASC LIMIT 1")
                category_row = cursor.fetchone()
            category_id = category_row['id'] if category_row else 1

            sla_hours = 24 if priority == 'E lartë' else 72 if priority == 'Mesatare' else 168
            due_at = datetime.now() + timedelta(hours=sla_hours)
            tracking_token = secrets.token_urlsafe(18)
            cursor.execute("""
                INSERT INTO complaints (
                    user_id, category_id, complaint_type, title, description,
                    status, priority, due_at, tracking_token
                )
                VALUES (%s, %s, %s, %s, %s, 'Në pritje', %s, %s, %s)
            """, (
                session['user_id'], category_id, complaint_type, title, description,
                priority, due_at.strftime('%Y-%m-%d %H:%M:%S'),
                tracking_token
            ))
            complaint_id = cursor.lastrowid
            cursor.execute("""
                INSERT INTO complaint_status_history (complaint_id, status, changed_by)
                VALUES (%s, 'Në pritje', %s)
            """, (complaint_id, session['user_id']))
            cursor.execute("SELECT id FROM users WHERE role = 'admin'")
            for admin in cursor.fetchall():
                create_notification(
                    cursor,
                    admin['id'],
                    'Ankesë e re',
                    f"U regjistrua ankesa #{complaint_id}.",
                    url_for('admin_dashboard')
                )
            record_audit(
                cursor,
                'CREATE',
                'complaint',
                complaint_id,
                f"Kategoria: {category_name}; Prioriteti: {priority}"
            )

            uploaded_files = request.files.getlist('attachments')
            for uploaded in uploaded_files:
                if not uploaded or not uploaded.filename or not allowed_attachment(uploaded.filename):
                    continue
                original_name = secure_filename(uploaded.filename)
                stored_name = f"{secrets.token_hex(16)}_{original_name}"
                file_path = os.path.join(app.config['UPLOAD_FOLDER'], stored_name)
                uploaded.save(file_path)
                size = os.path.getsize(file_path)
                cursor.execute("""
                    INSERT INTO complaint_attachments (
                        complaint_id, uploaded_by, original_name, stored_name, size
                    ) VALUES (%s, %s, %s, %s, %s)
                """, (complaint_id, session['user_id'], original_name, stored_name, size))

            conn.commit()
            cursor.execute("SELECT full_name, email FROM users WHERE id = %s", (session['user_id'],))
            client = cursor.fetchone()
            cursor.close()
            conn.close()

            send_complaint_email(
                complaint_id,
                client['full_name'] if client else session.get('full_name', 'Klient'),
                client['email'] if client else '',
                category_name,
                complaint_type,
                priority,
                description,
                url_for('track_complaint', tracking_token=tracking_token, _external=True)
            )
            return redirect(url_for('index'))

    cursor = None
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT name FROM categories ORDER BY name ASC")
    categories = cursor.fetchall()
    cursor.close()
    conn.close()
    return render_template('create_complaint.html', categories=categories, error=error)

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    message = None
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id, email FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        if user:
            token = secrets.token_urlsafe(32)
            token_hash = bcrypt.hashpw(token.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
            cursor.execute("""
                INSERT INTO password_reset_tokens (user_id, token_hash, expires_at)
                VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL 30 MINUTE))
            """, (user['id'], token_hash))
            conn.commit()
            reset_url = url_for('reset_password', token=token, _external=True)
            send_reset_email(user['email'], reset_url)
        cursor.close()
        conn.close()
        message = "Nëse email-i ekziston, ju është dërguar një lidhje resetimi."
    return render_template('forgot_password.html', message=message)

@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    error = None
    if request.method == 'POST':
        password = request.form.get('password', '').encode('utf-8')
        if len(password) < 8:
            error = "Fjalëkalimi duhet të ketë të paktën 8 karaktere."
        else:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT id, user_id, token_hash
                FROM password_reset_tokens
                WHERE expires_at > NOW() AND used_at IS NULL
            """)
            valid_user_id = None
            for record in cursor.fetchall():
                if bcrypt.checkpw(token.encode('utf-8'), record['token_hash'].encode('utf-8')):
                    valid_user_id = record['user_id']
                    break
            if not valid_user_id:
                cursor.close()
                conn.close()
                error = "Lidhja është e pavlefshme ose ka skaduar."
            else:
                hashed = bcrypt.hashpw(password, bcrypt.gensalt()).decode('utf-8')
                cursor.execute("UPDATE users SET password = %s WHERE id = %s",
                               (hashed, valid_user_id))
                cursor.execute("""
                    UPDATE password_reset_tokens
                    SET used_at = NOW()
                    WHERE user_id = %s AND used_at IS NULL
                """, (valid_user_id,))
                conn.commit()
                cursor.close()
                conn.close()
                return redirect(url_for('login'))
    return render_template('reset_password.html', error=error)

@app.route('/api/complaints', methods=['GET'])
def get_complaints():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    query_base = """
        SELECT c.id, c.title, c.description, c.status, c.priority,
               COALESCE(cat.name, 'Tjetër') AS category_name,
               COALESCE(c.complaint_type, 'Online') AS complaint_type,
               COALESCE(c.admin_response, '') AS admin_response,
               c.assigned_admin_id, c.due_at,
               c.tracking_token,
               DATE_FORMAT(c.created_at, '%d/%m/%Y') AS created_date,
               DATE_FORMAT(c.created_at, '%H:%i') AS created_time,
               u.full_name, u.id AS user_id
        FROM complaints c
        JOIN users u ON c.user_id = u.id
        LEFT JOIN categories cat ON c.category_id = cat.id
    """

    if session.get('role') == 'admin':
        cursor.execute(query_base + " ORDER BY c.id DESC")
    else:
        cursor.execute(
            query_base + " WHERE c.user_id = %s ORDER BY c.id DESC",
            (session['user_id'],)
        )

    complaints = cursor.fetchall()
    cursor.close()
    conn.close()
    return jsonify(complaints)

@app.route('/api/complaints', methods=['POST'])
def create_complaint():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    category_name = (data.get('category') or 'Tjetër').strip()
    complaint_type = (data.get('complaint_type') or 'Online').strip()
    priority = (data.get('priority') or 'Mesatare').strip()
    description = (data.get('description') or '').strip()

    if len(description) < 10:
        return jsonify({'error': 'Përshkrimi duhet të ketë të paktën 10 karaktere.'}), 400
    if priority not in VALID_PRIORITIES:
        return jsonify({'error': 'Niveli i urgjencës nuk është i vlefshëm.'}), 400

    title = f"[{category_name}] Ankesë {complaint_type}"

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    cursor.execute("SELECT id FROM categories WHERE LOWER(name) = LOWER(%s) LIMIT 1", (category_name,))
    cat_row = cursor.fetchone()
    if not cat_row:
        cursor.execute("SELECT id FROM categories ORDER BY id ASC LIMIT 1")
        cat_row = cursor.fetchone()

    category_id = cat_row['id'] if cat_row else 1
    sla_hours = 24 if priority == 'E lartë' else 72 if priority == 'Mesatare' else 168
    due_at = datetime.now() + timedelta(hours=sla_hours)
    tracking_token = secrets.token_urlsafe(18)

    cursor.execute("""
        INSERT INTO complaints (
            user_id, category_id, complaint_type, title, description,
            status, priority, due_at, tracking_token
        )
        VALUES (%s, %s, %s, %s, %s, 'Në pritje', %s, %s, %s)
    """, (session['user_id'], category_id, complaint_type, title, description, priority,
          due_at.strftime('%Y-%m-%d %H:%M:%S'), tracking_token))
    complaint_id = cursor.lastrowid
    cursor.execute("""
        INSERT INTO complaint_status_history (complaint_id, status, changed_by)
        VALUES (%s, 'Në pritje', %s)
    """, (complaint_id, session['user_id']))
    cursor.execute("SELECT id FROM users WHERE role = 'admin'")
    for admin in cursor.fetchall():
        create_notification(
            cursor,
            admin['id'],
            'Ankesë e re',
            f"U regjistrua ankesa #{complaint_id}.",
            url_for('admin_dashboard')
        )
    record_audit(
        cursor,
        'CREATE',
        'complaint',
        complaint_id,
        f"Kategoria: {category_name}; Prioriteti: {priority}"
    )
    conn.commit()

    cursor.execute("SELECT full_name, email FROM users WHERE id = %s", (session['user_id'],))
    client = cursor.fetchone()
    client_name = client['full_name'] if client else session.get('full_name', 'Klient')
    client_email = client['email'] if client else ''

    cursor.close()
    conn.close()
    email_sent, email_message = send_complaint_email(
        complaint_id,
        client_name,
        client_email,
        category_name,
        complaint_type,
        priority,
        description,
        url_for('track_complaint', tracking_token=tracking_token, _external=True)
    )

    return jsonify({
        'success': True,
        'complaint_id': complaint_id,
        'tracking_url': url_for('track_complaint', tracking_token=tracking_token, _external=True),
        'email_sent': email_sent,
        'email_message': email_message
    }), 201

@app.route('/admin')
def admin_dashboard():
    if session.get('role') != 'admin':
        return redirect(url_for('login'))

    selected_user_id = request.args.get('user_id', type=int)
    selected_status = request.args.get('status', '').strip()
    selected_category = request.args.get('category', '').strip()
    selected_priority = request.args.get('priority', '').strip()
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    cursor.execute("""
        SELECT COUNT(*) AS total,
               SUM(status = 'Në pritje') AS pending,
               SUM(status = 'Në shqyrtim') AS reviewing,
               SUM(status = 'Zgjidhur') AS resolved,
               SUM(status = 'Refuzuar') AS rejected
        FROM complaints
    """)
    stats = cursor.fetchone()
    create_due_notifications(cursor)
    conn.commit()

    cursor.execute("""
        SELECT DISTINCT u.id, u.full_name, COUNT(c.id) AS total_complaints
        FROM users u
        JOIN complaints c ON c.user_id = u.id
        GROUP BY u.id, u.full_name
        ORDER BY u.full_name ASC
    """)
    clients = cursor.fetchall()

    cursor.execute("SELECT name FROM categories ORDER BY name ASC")
    categories = cursor.fetchall()
    cursor.execute("SELECT id, full_name FROM users WHERE role = 'admin' ORDER BY full_name ASC")
    admins = cursor.fetchall()

    cursor.execute("""
        SELECT DATE_FORMAT(created_at, '%Y-%m') AS month_key,
               COUNT(*) AS total
        FROM complaints
        WHERE created_at >= DATE_SUB(CURDATE(), INTERVAL 6 MONTH)
        GROUP BY month_key
        ORDER BY month_key ASC
    """)
    monthly_stats = cursor.fetchall()
    cursor.execute("""
        SELECT COALESCE(cat.name, 'Tjetër') AS category_name,
               COUNT(*) AS total
        FROM complaints c
        LEFT JOIN categories cat ON c.category_id = cat.id
        GROUP BY category_name
        ORDER BY total DESC
    """)
    category_stats = cursor.fetchall()

    base_sql = """
        SELECT c.id, c.title, c.description, c.status, c.priority,
               COALESCE(cat.name, 'Tjetër') AS category_name,
               COALESCE(c.complaint_type, 'Online') AS complaint_type,
               COALESCE(c.admin_response, '') AS admin_response,
               c.assigned_admin_id, c.due_at,
               c.tracking_token,
               DATE_FORMAT(c.created_at, '%d/%m/%Y') AS created_date,
               DATE_FORMAT(c.created_at, '%H:%i') AS created_time,
               u.full_name,
               COALESCE(ad.full_name, 'Pa caktuar') AS assigned_admin_name
        FROM complaints c
        JOIN users u ON c.user_id = u.id
        LEFT JOIN categories cat ON c.category_id = cat.id
        LEFT JOIN users ad ON c.assigned_admin_id = ad.id
    """

    conditions = []
    params = []
    if selected_user_id:
        conditions.append("c.user_id = %s")
        params.append(selected_user_id)
    if selected_status in VALID_STATUSES:
        conditions.append("c.status = %s")
        params.append(selected_status)
    if selected_category:
        conditions.append("cat.name = %s")
        params.append(selected_category)
    if selected_priority in VALID_PRIORITIES:
        conditions.append("c.priority = %s")
        params.append(selected_priority)

    if conditions:
        cursor.execute(base_sql + " WHERE " + " AND ".join(conditions) + " ORDER BY c.id DESC", tuple(params))
    else:
        cursor.execute(base_sql + " ORDER BY c.id DESC")

    complaints = cursor.fetchall()
    cursor.close()
    conn.close()

    return render_template(
        'admin.html',
        complaints=complaints,
        clients=clients,
        selected_user_id=selected_user_id,
        selected_status=selected_status,
        selected_category=selected_category,
        selected_priority=selected_priority,
        stats=stats,
        statuses=VALID_STATUSES,
        priorities=VALID_PRIORITIES,
        categories=categories,
        admins=admins,
        monthly_stats=monthly_stats,
        category_stats=category_stats
    )

@app.route('/admin/export/pdf')
def export_admin_pdf():
    if session.get('role') != 'admin':
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT COUNT(*) AS total,
               SUM(status = 'Në pritje') AS pending,
               SUM(status = 'Në shqyrtim') AS reviewing,
               SUM(status = 'Zgjidhur') AS resolved,
               SUM(status = 'Refuzuar') AS rejected
        FROM complaints
    """)
    stats = cursor.fetchone()
    cursor.execute("""
        SELECT id, full_name, email, role, created_at
        FROM users
        ORDER BY id ASC
    """)
    users = cursor.fetchall()
    cursor.execute("SELECT id, name, description FROM categories ORDER BY name ASC")
    categories = cursor.fetchall()
    cursor.execute("""
        SELECT c.id, c.title, c.description, c.status, c.priority,
               COALESCE(c.admin_response, '') AS admin_response,
               COALESCE(c.complaint_type, 'Online') AS complaint_type,
               COALESCE(cat.name, 'Tjetër') AS category_name,
               c.created_at, c.due_at, c.resolution_notes,
               c.resolved_at, c.closed_at, c.reopen_reason,
               u.full_name, COALESCE(ad.full_name, 'Pa caktuar') AS assigned_admin_name
        FROM complaints c
        JOIN users u ON c.user_id = u.id
        LEFT JOIN categories cat ON c.category_id = cat.id
        LEFT JOIN users ad ON c.assigned_admin_id = ad.id
        ORDER BY c.id DESC
    """)
    complaints = cursor.fetchall()
    cursor.execute("""
        SELECT h.complaint_id, h.status,
               DATE_FORMAT(h.created_at, '%d/%m/%Y %H:%i') AS created_at,
               COALESCE(u.full_name, 'Sistemi') AS changed_by_name
        FROM complaint_status_history h
        LEFT JOIN users u ON h.changed_by = u.id
        ORDER BY h.complaint_id ASC, h.created_at ASC, h.id ASC
    """)
    history = cursor.fetchall()
    cursor.execute("""
        SELECT cc.complaint_id, cc.comment,
               DATE_FORMAT(cc.created_at, '%d/%m/%Y %H:%i') AS created_at,
               u.full_name, u.role
        FROM complaint_comments cc
        JOIN users u ON cc.user_id = u.id
        ORDER BY cc.complaint_id ASC, cc.created_at ASC, cc.id ASC
    """)
    comments = cursor.fetchall()
    cursor.execute("""
        SELECT ca.complaint_id, ca.original_name, ca.size,
               DATE_FORMAT(ca.created_at, '%d/%m/%Y %H:%i') AS created_at,
               u.full_name AS uploaded_by_name
        FROM complaint_attachments ca
        JOIN users u ON ca.uploaded_by = u.id
        ORDER BY ca.complaint_id ASC, ca.created_at ASC, ca.id ASC
    """)
    attachments = cursor.fetchall()
    cursor.close()
    conn.close()

    pdf_buffer = build_system_pdf(
        stats, users, categories, complaints, history, comments, attachments
    )
    return send_file(
        pdf_buffer,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f"raporti-sistemit-{datetime.now().strftime('%Y%m%d-%H%M')}.pdf"
    )

@app.route('/admin/export/csv')
def export_admin_csv():
    if session.get('role') != 'admin':
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT c.id, u.full_name, u.email,
               COALESCE(cat.name, 'Tjetër') AS category_name,
               COALESCE(c.complaint_type, 'Online') AS complaint_type,
               c.title, c.description, c.priority, c.status,
               COALESCE(c.admin_response, '') AS admin_response,
               c.created_at, c.due_at,
               COALESCE(ad.full_name, 'Pa caktuar') AS assigned_admin_name
        FROM complaints c
        JOIN users u ON c.user_id = u.id
        LEFT JOIN categories cat ON c.category_id = cat.id
        LEFT JOIN users ad ON c.assigned_admin_id = ad.id
        ORDER BY c.id DESC
    """)
    complaints = cursor.fetchall()
    cursor.close()
    conn.close()

    output = StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=[
        'ID', 'Klienti', 'Email', 'Kategoria', 'Forma', 'Titulli',
        'Përshkrimi', 'Prioriteti', 'Statusi', 'Përgjigjja',
        'Krijuar', 'Afati', 'Administratori'
    ])
    writer.writeheader()
    for complaint in complaints:
        writer.writerow({
            'ID': complaint['id'],
            'Klienti': complaint['full_name'],
            'Email': complaint['email'],
            'Kategoria': complaint['category_name'],
            'Forma': complaint['complaint_type'],
            'Titulli': complaint['title'],
            'Përshkrimi': complaint['description'],
            'Prioriteti': complaint['priority'],
            'Statusi': complaint['status'],
            'Përgjigjja': complaint['admin_response'],
            'Krijuar': complaint['created_at'],
            'Afati': complaint['due_at'] or '',
            'Administratori': complaint['assigned_admin_name']
        })
    output.seek(0)
    return send_file(
        BytesIO(output.getvalue().encode('utf-8-sig')),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f"ankesat-{datetime.now().strftime('%Y%m%d-%H%M')}.csv"
    )

@app.route('/admin/audit-log')
def audit_log():
    if session.get('role') != 'admin':
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT al.id, al.action, al.entity_type, al.entity_id,
               al.details, al.ip_address,
               DATE_FORMAT(al.created_at, '%d/%m/%Y %H:%i') AS created_at,
               COALESCE(u.full_name, 'Sistemi') AS user_name
        FROM audit_logs al
        LEFT JOIN users u ON al.user_id = u.id
        ORDER BY al.created_at DESC, al.id DESC
        LIMIT 500
    """)
    logs = cursor.fetchall()
    cursor.close()
    conn.close()
    return render_template('audit_log.html', logs=logs)

@app.route('/track')
def track_lookup():
    return render_template('track_complaint.html', complaint=None)

@app.route('/track/<tracking_token>')
def track_complaint(tracking_token):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT c.id, c.title, c.description, c.status, c.priority,
               COALESCE(cat.name, 'Tjetër') AS category_name,
               COALESCE(c.complaint_type, 'Online') AS complaint_type,
               c.created_at, c.due_at,
               COALESCE(c.admin_response, '') AS admin_response
        FROM complaints c
        LEFT JOIN categories cat ON c.category_id = cat.id
        WHERE c.tracking_token = %s
    """, (tracking_token,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return render_template('track_complaint.html', complaint=None), 404

    cursor.execute("""
        SELECT h.status,
               DATE_FORMAT(h.created_at, '%d/%m/%Y %H:%i') AS created_at
        FROM complaint_status_history h
        WHERE h.complaint_id = %s
        ORDER BY h.created_at ASC, h.id ASC
    """, (complaint['id'],))
    history = cursor.fetchall()
    cursor.close()
    conn.close()
    return render_template(
        'track_complaint.html',
        complaint=complaint,
        history=history,
        tracking_token=tracking_token
    )

@app.route('/api/complaints/<int:complaint_id>/rating', methods=['GET', 'POST'])
def complaint_rating(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT user_id, status FROM complaints WHERE id = %s",
        (complaint_id,)
    )
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403

    if request.method == 'GET':
        cursor.execute("""
            SELECT rating, feedback
            FROM complaint_ratings
            WHERE complaint_id = %s AND user_id = %s
        """, (complaint_id, session['user_id']))
        rating = cursor.fetchone()
        cursor.close()
        conn.close()
        return jsonify(rating or {})

    if complaint['status'] != 'Zgjidhur':
        cursor.close()
        conn.close()
        return jsonify({'error': 'Vlerësimi lejohet vetëm pas zgjidhjes.'}), 409

    data = request.get_json(silent=True) or {}
    rating = data.get('rating')
    feedback = (data.get('feedback') or '').strip()
    if not isinstance(rating, int) or rating < 1 or rating > 5:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Vlerësimi duhet të jetë nga 1 deri në 5.'}), 400
    if len(feedback) > 1000:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Komenti i vlerësimit është shumë i gjatë.'}), 400

    cursor.execute("""
        INSERT INTO complaint_ratings (complaint_id, user_id, rating, feedback)
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE rating = VALUES(rating), feedback = VALUES(feedback)
    """, (complaint_id, session['user_id'], rating, feedback or None))
    record_audit(
        cursor,
        'RATE',
        'complaint',
        complaint_id,
        f'Vlerësimi: {rating}/5'
    )
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({'success': True, 'rating': rating})

@app.route('/api/notifications', methods=['GET'])
def get_notifications():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT id, title, message, link, is_read,
               DATE_FORMAT(created_at, '%d/%m/%Y %H:%i') AS created_at
        FROM notifications
        WHERE user_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT 50
    """, (session['user_id'],))
    notifications = cursor.fetchall()
    cursor.execute("""
        SELECT COUNT(*) AS unread_count
        FROM notifications
        WHERE user_id = %s AND is_read = FALSE
    """, (session['user_id'],))
    unread_count = cursor.fetchone()['unread_count']
    cursor.close()
    conn.close()
    return jsonify({'notifications': notifications, 'unread_count': unread_count})

@app.route('/api/notifications/<int:notification_id>/read', methods=['POST'])
def mark_notification_read(notification_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE notifications
        SET is_read = TRUE
        WHERE id = %s AND user_id = %s
    """, (notification_id, session['user_id']))
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({'success': True})

@app.route('/api/complaints/<int:complaint_id>/comment', methods=['POST'])
def save_complaint_comment(complaint_id):
    if session.get('role') != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403

    data = request.get_json(silent=True) or {}
    comment = (data.get('comment') or '').strip()
    if not comment:
        return jsonify({'error': 'Komenti nuk mund të jetë bosh.'}), 400
    if len(comment) > 2000:
        return jsonify({'error': 'Komenti është shumë i gjatë.'}), 400

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE complaints SET admin_response = %s WHERE id = %s", (comment, complaint_id))
    cursor.execute("""
        INSERT INTO complaint_comments (complaint_id, user_id, comment)
        VALUES (%s, %s, %s)
    """, (complaint_id, session['user_id'], comment))
    cursor.execute("SELECT user_id FROM complaints WHERE id = %s", (complaint_id,))
    owner = cursor.fetchone()
    if owner:
        create_notification(
            cursor,
            owner['user_id'],
            'Përgjigje e re',
            f"Administratorët shtuan një përgjigje në ankesen #{complaint_id}.",
            url_for('index')
        )
    record_audit(cursor, 'COMMENT', 'complaint', complaint_id, 'U shtua përgjigje administratori')
    conn.commit()
    cursor.close()
    conn.close()

    return jsonify({'success': True, 'comment': comment})

@app.route('/api/complaints/<int:complaint_id>/comments', methods=['GET'])
def get_complaint_comments(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id FROM complaints WHERE id = %s", (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if session.get('role') != 'admin' and complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403

    cursor.execute("""
        SELECT cc.comment, cc.created_at,
               u.full_name, u.role
        FROM complaint_comments cc
        JOIN users u ON cc.user_id = u.id
        WHERE cc.complaint_id = %s
        ORDER BY cc.created_at ASC, cc.id ASC
    """, (complaint_id,))
    comments = cursor.fetchall()
    cursor.close()
    conn.close()
    for comment in comments:
        comment['created_at'] = comment['created_at'].strftime('%d/%m/%Y %H:%M')
    return jsonify(comments)

@app.route('/resolve/<int:id>', methods=['POST'])
def resolve_complaint(id):
    if session.get('role') != 'admin':
        return redirect(url_for('login'))
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT c.status, c.admin_response, c.user_id, u.email
        FROM complaints c
        JOIN users u ON c.user_id = u.id
        WHERE c.id = %s
    """, (id,))
    complaint = cursor.fetchone()
    if complaint and complaint['status'] != 'Zgjidhur':
        cursor.execute("UPDATE complaints SET status = 'Zgjidhur' WHERE id = %s", (id,))
        cursor.execute("""
            INSERT INTO complaint_status_history (complaint_id, status, changed_by)
            VALUES (%s, 'Zgjidhur', %s)
        """, (id, session['user_id']))
        create_notification(
            cursor,
            complaint['user_id'],
            'Ankesa u zgjidh',
            f"Ankesa #{id} u shënua si e zgjidhur.",
            url_for('index')
        )
        record_audit(cursor, 'RESOLVE', 'complaint', id, 'Statusi u ndryshua në Zgjidhur')
    conn.commit()
    cursor.close()
    conn.close()
    if complaint and complaint['status'] != 'Zgjidhur':
        send_status_email(id, complaint['email'], 'Zgjidhur', complaint['admin_response'] or '')
    return redirect(url_for('admin_dashboard'))

@app.route('/api/complaints/<int:complaint_id>/history', methods=['GET'])
def get_complaint_history(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id FROM complaints WHERE id = %s", (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if session.get('role') != 'admin' and complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403

    cursor.execute("""
        SELECT h.status,
               DATE_FORMAT(h.created_at, '%d/%m/%Y %H:%i') AS created_at,
               COALESCE(u.full_name, 'Sistemi') AS changed_by_name
        FROM complaint_status_history h
        LEFT JOIN users u ON h.changed_by = u.id
        WHERE h.complaint_id = %s
        ORDER BY h.created_at ASC, h.id ASC
    """, (complaint_id,))
    history = cursor.fetchall()
    cursor.close()
    conn.close()
    return jsonify(history)

@app.route('/api/complaints/<int:complaint_id>/status', methods=['POST'])
def update_complaint_status(complaint_id):
    if session.get('role') != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403

    data = request.get_json(silent=True) or {}
    status = (data.get('status') or '').strip()
    if status not in VALID_STATUSES:
        return jsonify({'error': 'Statusi nuk është i vlefshëm.'}), 400

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT c.status, c.admin_response, c.user_id, u.email
        FROM complaints c
        JOIN users u ON c.user_id = u.id
        WHERE c.id = %s
    """, (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404

    if complaint['status'] != status:
        cursor.execute("UPDATE complaints SET status = %s WHERE id = %s", (status, complaint_id))
        cursor.execute("""
            INSERT INTO complaint_status_history (complaint_id, status, changed_by)
            VALUES (%s, %s, %s)
        """, (complaint_id, status, session['user_id']))
        create_notification(
            cursor,
            complaint['user_id'],
            'Statusi u përditësua',
            f"Ankesa #{complaint_id} tani ka statusin: {status}.",
            url_for('index')
        )
        record_audit(
            cursor,
            'UPDATE_STATUS',
            'complaint',
            complaint_id,
            f"{complaint['status']} -> {status}"
        )
    conn.commit()
    cursor.close()
    conn.close()
    send_status_email(complaint_id, complaint['email'], status, complaint['admin_response'] or '')
    return jsonify({'success': True, 'status': status})

@app.route('/api/complaints/<int:complaint_id>/assignment', methods=['POST'])
def update_complaint_assignment(complaint_id):
    if session.get('role') != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403

    data = request.get_json(silent=True) or {}
    admin_id = data.get('assigned_admin_id')
    due_at = (data.get('due_at') or '').strip()

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id FROM users WHERE role = 'admin'")
    admin_ids = {str(row['id']) for row in cursor.fetchall()}

    updates = []
    params = []
    if admin_id is not None:
        if str(admin_id) == '' or str(admin_id) == '0':
            updates.append("assigned_admin_id = NULL")
        elif str(admin_id) in admin_ids:
            updates.append("assigned_admin_id = %s")
            params.append(int(admin_id))
        else:
            cursor.close()
            conn.close()
            return jsonify({'error': 'Administratori nuk është i vlefshëm.'}), 400

    if due_at:
        try:
            parsed_due = datetime.strptime(due_at, '%Y-%m-%dT%H:%M')
        except ValueError:
            cursor.close()
            conn.close()
            return jsonify({'error': 'Afati nuk është i vlefshëm.'}), 400
        updates.append("due_at = %s")
        params.append(parsed_due.strftime('%Y-%m-%d %H:%M:%S'))

    if not updates:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Nuk u dhanë ndryshime.'}), 400

    params.append(complaint_id)
    cursor.execute(
        "UPDATE complaints SET " + ", ".join(updates) + " WHERE id = %s",
        tuple(params)
    )
    cursor.execute("""
        SELECT user_id
        FROM complaints
        WHERE id = %s
    """, (complaint_id,))
    owner = cursor.fetchone()
    if owner:
        create_notification(
            cursor,
            owner['user_id'],
            'Ankesa u përditësua',
            f"U ndryshua caktimi ose afati i ankesës #{complaint_id}.",
            url_for('index')
        )
    if admin_id:
        create_notification(
            cursor,
            int(admin_id),
            'Ankesë e caktuar',
            f"Ju u caktua ankesa #{complaint_id}.",
            url_for('admin_dashboard')
        )
    record_audit(cursor, 'ASSIGN', 'complaint', complaint_id, 'U përditësua caktimi ose afati')
    conn.commit()

    cursor.execute("""
        SELECT u.email
        FROM complaints c
        JOIN users u ON c.user_id = u.id
        WHERE c.id = %s
    """, (complaint_id,))
    owner = cursor.fetchone()
    cursor.close()
    conn.close()

    if owner:
        send_status_email(
            complaint_id,
            owner['email'],
            'Ankesa u ricaktua ose afati u përditësua.'
        )
    return jsonify({'success': True})

@app.route('/api/complaints/<int:complaint_id>/comments', methods=['POST'])
def add_complaint_comment(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    comment = (data.get('comment') or '').strip()
    if not comment:
        return jsonify({'error': 'Komenti nuk mund të jetë bosh.'}), 400
    if len(comment) > 2000:
        return jsonify({'error': 'Komenti është shumë i gjatë.'}), 400

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id FROM complaints WHERE id = %s", (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if session.get('role') != 'admin' and complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403

    cursor.execute("""
        INSERT INTO complaint_comments (complaint_id, user_id, comment)
        VALUES (%s, %s, %s)
    """, (complaint_id, session['user_id'], comment))
    if session.get('role') != 'admin':
        cursor.execute("SELECT id FROM users WHERE role = 'admin'")
        for admin in cursor.fetchall():
            create_notification(
                cursor,
                admin['id'],
                'Koment i ri',
                f"Klienti shtoi një koment në ankesen #{complaint_id}.",
                url_for('admin_dashboard')
            )
    record_audit(cursor, 'COMMENT', 'complaint', complaint_id, 'U shtua koment')
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({'success': True, 'comment': comment}), 201

@app.route('/api/complaints/<int:complaint_id>', methods=['PUT'])
def update_owned_complaint(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    description = (data.get('description') or '').strip()
    priority = (data.get('priority') or '').strip()
    if len(description) < 10:
        return jsonify({'error': 'Përshkrimi duhet të ketë të paktën 10 karaktere.'}), 400
    if priority not in VALID_PRIORITIES:
        return jsonify({'error': 'Prioriteti nuk është i vlefshëm.'}), 400

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id, status FROM complaints WHERE id = %s", (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403
    if complaint['status'] != 'Në pritje':
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk mund të modifikohet pasi ka filluar trajtimi.'}), 409

    cursor.execute("UPDATE complaints SET description = %s, priority = %s WHERE id = %s",
                   (description, priority, complaint_id))
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({'success': True})

def allowed_attachment(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

@app.route('/api/complaints/<int:complaint_id>/attachments', methods=['GET'])
def get_complaint_attachments(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id FROM complaints WHERE id = %s", (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if session.get('role') != 'admin' and complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403

    cursor.execute("""
        SELECT id, original_name, size, created_at
        FROM complaint_attachments
        WHERE complaint_id = %s
        ORDER BY created_at DESC
    """, (complaint_id,))
    attachments = cursor.fetchall()
    cursor.close()
    conn.close()
    for attachment in attachments:
        attachment['created_at'] = attachment['created_at'].strftime('%d/%m/%Y %H:%M')
    return jsonify(attachments)

@app.route('/api/complaints/<int:complaint_id>/attachments', methods=['POST'])
def upload_complaint_attachment(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename:
        return jsonify({'error': 'Zgjidhni një skedar.'}), 400
    if not allowed_attachment(uploaded.filename):
        return jsonify({'error': 'Lloji i skedarit nuk lejohet.'}), 400

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id FROM complaints WHERE id = %s", (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if session.get('role') != 'admin' and complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403

    original_name = secure_filename(uploaded.filename)
    stored_name = f"{secrets.token_hex(16)}_{original_name}"
    file_path = os.path.join(app.config['UPLOAD_FOLDER'], stored_name)
    uploaded.save(file_path)
    size = os.path.getsize(file_path)

    cursor.execute("""
        INSERT INTO complaint_attachments (
            complaint_id, uploaded_by, original_name, stored_name, size
        ) VALUES (%s, %s, %s, %s, %s)
    """, (complaint_id, session['user_id'], original_name, stored_name, size))
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({'success': True, 'filename': original_name}), 201

@app.route('/api/attachments/<int:attachment_id>', methods=['GET'])
def download_attachment(attachment_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT ca.stored_name, ca.original_name, c.user_id
        FROM complaint_attachments ca
        JOIN complaints c ON ca.complaint_id = c.id
        WHERE ca.id = %s
    """, (attachment_id,))
    attachment = cursor.fetchone()
    cursor.close()
    conn.close()
    if not attachment:
        return jsonify({'error': 'Skedari nuk u gjet.'}), 404
    if session.get('role') != 'admin' and attachment['user_id'] != session['user_id']:
        return jsonify({'error': 'Forbidden'}), 403
    return send_from_directory(
        app.config['UPLOAD_FOLDER'],
        attachment['stored_name'],
        as_attachment=True,
        download_name=attachment['original_name']
    )

@app.route('/api/complaints/<int:complaint_id>', methods=['DELETE'])
def delete_owned_complaint(complaint_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT user_id, status FROM complaints WHERE id = %s", (complaint_id,))
    complaint = cursor.fetchone()
    if not complaint:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk u gjet.'}), 404
    if complaint['user_id'] != session['user_id']:
        cursor.close()
        conn.close()
        return jsonify({'error': 'Forbidden'}), 403
    if complaint['status'] != 'Në pritje':
        cursor.close()
        conn.close()
        return jsonify({'error': 'Ankesa nuk mund të fshihet pasi ka filluar trajtimi.'}), 409

    cursor.execute("DELETE FROM complaints WHERE id = %s", (complaint_id,))
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({'success': True})

@app.route('/delete/<int:id>', methods=['POST'])
def delete_complaint(id):
    if session.get('role') != 'admin':
        return redirect(url_for('login'))
    conn = get_db_connection()
    cursor = conn.cursor()
    record_audit(cursor, 'DELETE', 'complaint', id, 'Ankesa u fshi nga administratori')
    cursor.execute("DELETE FROM complaints WHERE id = %s", (id,))
    conn.commit()
    cursor.close()
    conn.close()
    return redirect(url_for('admin_dashboard'))

if __name__ == '__main__':
    app.run(debug=os.getenv('FLASK_DEBUG', 'false').lower() == 'true')
