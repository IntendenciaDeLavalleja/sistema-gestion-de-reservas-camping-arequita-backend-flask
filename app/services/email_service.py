import smtplib
import ssl
from flask_mail import Connection, Message
from flask import current_app, render_template
from app.extensions import db, mail
from app.models.camping import PreReservation
from app.services.booking_messages import booking_message
from threading import Thread

def send_async_email(app, msg):
    with app.app_context():
        try:
            mail.send(msg)
        except Exception as e:
            print(f"Error al enviar correo electrónico: {e}")

def send_email(subject, recipients, text_body, html_body, attachments=None):
    msg = Message(subject, recipients=recipients)
    msg.body = text_body
    msg.html = html_body
    
    if attachments:
        for att in attachments:
            msg.attach(
                att['filename'],
                att['content_type'],
                att['data']
            )
    
    # Send asynchronously to not block the server
    Thread(target=send_async_email, args=(current_app._get_current_object(), msg)).start()

def send_2fa_email(to_email, code):
    subject = "[Sistema de Reservas Camping Arequita] Código de Verificación"
    
    html_body = render_template(
        'emails/2fa_code.html',
        code=code
    )
    
    send_email(
        subject=subject,
        recipients=[to_email],
        text_body=f"Tu código de verificación es: {code}. Expira en 10 minutos.",
        html_body=html_body
    )


class ReservationConnection(Connection):
    """Acotar la espera del SMTP antes de informar el resultado a recepción."""

    def configure_host(self):
        options = dict(host=self.mail.server, port=self.mail.port, timeout=6)
        if self.mail.use_ssl:
            host = smtplib.SMTP_SSL(**options, context=ssl.create_default_context())
        else:
            host = smtplib.SMTP(**options)
        try:
            if self.mail.use_tls:
                host.starttls(context=ssl.create_default_context())
            if self.mail.username and self.mail.password:
                host.login(self.mail.username, self.mail.password)
            return host
        except Exception:
            host.close()
            raise


def send_camping_pre_reservation_email(reservation):
    """La reserva ya está guardada. Un fallo de correo nunca debe duplicarla."""
    booking_id, status = reservation.id, reservation.status
    sent = False
    try:
        phone = current_app.config['PAYMENT_PHONE']
        inbox = current_app.config.get('PAYMENT_EMAIL')
        greeting, title, stay, instructions, contact = booking_message(reservation, phone, inbox)
        message = Message(
            f'[Camping Arequita] {title} · {reservation.code}',
            recipients=[reservation.email], reply_to=inbox or None,
            body=f'{title} · {reservation.code}\n{stay}\n\n{instructions}\n\n{contact} · {phone}',
            html=render_template('emails/camping_pre_reservation.html', reservation=reservation, title=title,
                                 stay=stay, instructions=instructions, phone=phone,
                                 greeting=greeting, contact=contact),
        )
        # Liberar la conexión SQL durante la espera del servicio de correo.
        db.session.rollback()
        with ReservationConnection(current_app.extensions['mail']) as connection:
            connection.send(message)
        sent = True
    except Exception:
        current_app.logger.exception('Falló el correo de reserva %s', booking_id)
    try:
        # Una confirmación simultánea tiene su propio aviso y no debe sobrescribirse.
        db.session.execute(db.update(PreReservation).where(
            PreReservation.id == booking_id, PreReservation.status == status,
        ).values(email_state='sent' if sent else 'failed'))
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('No se pudo registrar el envío para la reserva %s', booking_id)
    return sent
