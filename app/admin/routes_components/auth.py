from flask import render_template, request, redirect, url_for, flash, session
from flask_login import login_user, logout_user, login_required, current_user
from app.extensions import db, limiter
from app.models.user import AdminUser, TwoFactorCode
from app.services.email_service import send_2fa_email
from app.utils.logging_helper import log_activity
from .. import admin_bp
from app.utils.clock import utc_now
import secrets
import random


def _render_login():
    first = random.randint(1, 10)
    second = random.randint(1, 10)
    session['captcha_result'] = first + second
    return render_template('admin/login.html', captcha_question=f'¿Cuánto es {first} + {second}?')


@admin_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit("5 per minute")
def login():
    if request.method == 'GET':
        if current_user.is_authenticated:
            return redirect(url_for('admin.dashboard'))
        return _render_login()

    # Manejar POST
    email = request.form.get('email')
    password = request.form.get('password')
    captcha_answer = request.form.get('captcha')
    
    # Verificar Captcha
    stored_captcha = session.get('captcha_result')
    if captcha_answer is None or str(captcha_answer) != str(stored_captcha):
        session.pop('captcha_result', None)
        log_activity("ADMIN_LOGIN_CAPTCHA_FAIL", "Captcha incorrecto.")
        flash('Captcha incorrecto. Intenta de nuevo.', 'error')
        return _render_login()

    session.pop('captcha_result', None)

    user = AdminUser.query.filter_by(email=email).first()
    if user and user.is_active and user.check_password(password):
        session['2fa_user_id'] = user.get_id()
        code = ''.join([secrets.choice('0123456789') for _ in range(6)])
        tf_code = TwoFactorCode(user_id=user.id, code=code)
        db.session.add(tf_code)
        db.session.commit()
        send_2fa_email(user.email, code)
        log_activity("ADMIN_LOGIN_STEP1_SUCCESS", "Código 2FA solicitado.", user)
        return redirect(url_for('admin.verify_2fa'))
    
    log_activity("ADMIN_LOGIN_FAIL", "Credenciales inválidas.", user)
    flash('Usuario o contraseña incorrectos', 'error')
    return _render_login()

@admin_bp.route('/verify-2fa', methods=['GET', 'POST'])
@limiter.limit("5 per minute")
def verify_2fa():
    if '2fa_user_id' not in session:
        return redirect(url_for('admin.login'))
        
    if request.method == 'POST':
        code = request.form.get('code')
        challenge_id = session['2fa_user_id']
        user = AdminUser.from_session_id(challenge_id, lock=True)
        
        if not user:
            session.pop('2fa_user_id', None)
            return redirect(url_for('admin.login'))
            
        tf_code = TwoFactorCode.query.filter_by(user_id=user.id, consumed_at=None)\
            .order_by(TwoFactorCode.created_at.desc()).first()
            
        if tf_code and tf_code.verify_code(code):
            tf_code.consumed_at = utc_now()
            db.session.commit()
            session.pop('2fa_user_id', None)
            if AdminUser.from_session_id(challenge_id) is None or not login_user(user):
                return redirect(url_for('admin.login'))
            log_activity("ADMIN_LOGIN_2FA_SUCCESS", "Sesión iniciada.", user)
            return redirect(url_for('admin.dashboard'))
        else:
            log_activity("ADMIN_LOGIN_2FA_FAIL", "Código 2FA inválido o vencido.", user)
            flash('Código inválido o expirado', 'error')
            
    return render_template('admin/2fa.html')

@admin_bp.route('/logout')
@login_required
def logout():
    log_activity("ADMIN_LOGOUT", "Cierre de sesión.")
    logout_user()
    session.pop('reservation_search', None)
    session.pop('search_key', None)
    return redirect(url_for('admin.login'))
