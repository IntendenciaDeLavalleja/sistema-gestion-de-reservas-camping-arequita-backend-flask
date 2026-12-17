from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm
from sqlalchemy.exc import IntegrityError
from wtforms import BooleanField, EmailField, PasswordField, RadioField, StringField
from wtforms.fields.choices import SelectChoice
from wtforms.validators import DataRequired, Email, EqualTo, Length, Optional

from app.extensions import db
from app.models.user import AdminUser, TwoFactorCode
from app.utils.clock import utc_now
from app.utils.logging_helper import add_activity

from .. import admin_bp
from ..access import superuser_required


ROLES = {'admin': 'Administrador', 'superadmin': 'Superadministrador'}
ACCOUNT_FIELDS = {
    'username': 'nombre de usuario',
    'email': 'correo',
    'is_superuser': 'rol',
    'is_active': 'acceso',
}


def _strip(value):
    return value.strip() if value else value


class AdminAccountForm(FlaskForm):
    username = StringField('Nombre de usuario', filters=[_strip], validators=[
        DataRequired('Ingresá el nombre de usuario.'),
        Length(max=64, message='El nombre admite hasta 64 caracteres.'),
    ])
    email = EmailField('Correo de acceso', filters=[_strip], validators=[
        DataRequired('Ingresá el correo de acceso.'),
        Length(max=120, message='El correo admite hasta 120 caracteres.'),
        Email(message='Ingresá un correo válido.'),
    ])
    role = RadioField(
        'Rol', choices=[SelectChoice(value, label) for value, label in ROLES.items()], default='admin',
        invalid_choice_message='Elegí un rol válido.', validators=[DataRequired('Elegí el rol de la cuenta.')],
    )
    is_active = BooleanField('Permitir el acceso', default=True)
    password = PasswordField('Contraseña', validators=[
        Optional(strip_whitespace=False),
        Length(min=12, max=128, message='Usá una contraseña de 12 a 128 caracteres.'),
    ])
    password_confirmation = PasswordField('Confirmar contraseña', validators=[
        EqualTo('password', message='Las contraseñas deben coincidir.'),
    ])


@admin_bp.get('/administradores')
@superuser_required
def admin_accounts():
    accounts = db.session.scalars(db.select(AdminUser).order_by(AdminUser.username, AdminUser.id)).all()
    return render_template('admin/accounts.html', accounts=accounts, roles=ROLES)


def _save_account(form, account_id):
    actor_id, version = current_user.id, current_user.session_version
    ids = sorted({actor_id, account_id} if account_id is not None else {actor_id})
    locked = {
        user_id: db.session.get(AdminUser, user_id, with_for_update=True, populate_existing=True)
        for user_id in ids
    }
    actor = locked[actor_id]
    # Las modificaciones concurrentes bloquean las mismas cuentas en orden de ID.
    if not actor or not actor.is_active or not actor.is_superuser or actor.session_version != version:
        abort(403)
    creating = account_id is None
    account = AdminUser() if creating else locked[account_id]
    if account is None:
        abort(404)

    role = form.role.data
    values = dict(
        username=form.username.data, email=form.email.data,
        is_superuser=(role == 'superadmin'), is_active=form.is_active.data,
    )
    changed = [field for field, value in values.items() if getattr(account, field) != value]
    password = form.password.data
    if not changed and not password:
        flash('La cuenta ya tiene estos datos.', 'info')
        return redirect(url_for('admin.admin_accounts'))

    for field, value in values.items():
        setattr(account, field, value)
    if password:
        account.set_password(password)
    if creating:
        db.session.add(account)
    elif password or any(field != 'username' for field in changed):
        account.session_version += 1
        db.session.execute(
            db.update(TwoFactorCode).where(
                TwoFactorCode.user_id == account.id, TwoFactorCode.consumed_at.is_(None),
            ).values(consumed_at=utc_now())
        )

    try:
        db.session.flush()
        state = 'activa' if account.is_active else 'desactivada'
        details = f'Cuenta #{account.id} ({account.username}) · {ROLES[role]} · {state}'
        if not creating:
            changes = [ACCOUNT_FIELDS[field] for field in changed]
            if password:
                changes.append('contraseña restablecida')
            details += ' · Cambios en ' + ', '.join(changes)
        add_activity('ADMIN_ACCOUNT_CREATE' if creating else 'ADMIN_ACCOUNT_UPDATE', details, actor)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        form.form_errors.append('Ya existe una cuenta con ese correo o nombre de usuario.')
        return None

    flash('Cuenta creada.' if creating else 'Cambios guardados.', 'success')
    return redirect(url_for('admin.admin_accounts'))


def _account_form(account=None):
    form = AdminAccountForm(data={
        'username': account.username,
        'email': account.email,
        'role': 'superadmin' if account.is_superuser else 'admin',
        'is_active': account.is_active,
    } if account else None)
    if form.validate_on_submit():
        if account is None and not form.password.data:
            form.password.errors.append('Ingresá la contraseña inicial.')
        elif form.password.data and not form.password.data.strip():
            form.password.errors.append('Ingresá una contraseña que incluya caracteres distintos de espacios.')
        else:
            response = _save_account(form, account.id if account else None)
            if response is not None:
                return response
    return render_template('admin/account_form.html', form=form, account=account), (
        400 if request.method == 'POST' else 200
    )


@admin_bp.route('/administradores/nuevo', methods=['GET', 'POST'])
@superuser_required
def create_admin_account():
    return _account_form()


@admin_bp.route('/administradores/<int:account_id>/editar', methods=['GET', 'POST'])
@superuser_required
def edit_admin_account(account_id):
    if account_id == current_user.id:
        abort(403)
    return _account_form(db.get_or_404(AdminUser, account_id))
