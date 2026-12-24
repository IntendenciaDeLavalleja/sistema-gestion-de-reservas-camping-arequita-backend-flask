from app.utils.clock import camping_datetime


def booking_message(reservation, phone):
    """Usar el mismo texto en las dos versiones del correo."""
    confirmed = reservation.status in ('confirmado', 'confirmed')
    deadline = camping_datetime(reservation.payment_deadline) if reservation.payment_deadline else None
    hours = reservation.hold_hours
    venue = reservation.service.localized_name(reservation.lang)
    stay = f'{venue} · {reservation.check_in:%d/%m/%Y} – {reservation.check_out:%d/%m/%Y}'
    if reservation.total_label:
        stay += f' · {reservation.total_label}'
    if reservation.lang == 'en':
        title = 'Booking confirmed' if confirmed else 'Payment required to confirm your booking'
        term = '1 hour' if hours == 1 else f'{hours} hours'
        timing = (
            (f'You have {term} to pay and provide proof. ' if hours else '') +
            f'Your place will be released if reception does not confirm payment by {deadline:%d/%m/%Y at %H:%M} (Uruguay time). '
            if deadline else 'Your hold does not expire automatically. Payment is still required to confirm your booking. '
        )
        instructions = (
            'We have verified your payment. See you at the campsite!' if confirmed else
            timing +
            f'Call reception at {phone} to ask where to send your payment and how to provide your receipt. '
            'You can also show your receipt or pay at reception.'
        )
        return 'Hello', title, stay, instructions, 'Contact'
    if reservation.lang == 'pt':
        title = 'Reserva confirmada' if confirmed else 'Pré-reserva aguardando pagamento'
        term = '1 hora' if hours == 1 else f'{hours} horas'
        timing = (
            (f'Você tem {term} para pagar e apresentar o comprovante. ' if hours else '') +
            f'A vaga será liberada se a recepção não confirmar o pagamento até {deadline:%d/%m/%Y às %H:%M} (horário do Uruguai). '
            if deadline else 'Sua pré-reserva não expira automaticamente. A confirmação depende do pagamento. '
        )
        instructions = (
            'Registramos o pagamento. Esperamos você no camping!' if confirmed else
            timing +
            f'Ligue para a recepção pelo número {phone} para saber onde fazer o pagamento e como enviar o comprovante. '
            'Você também pode apresentar o comprovante ou pagar na recepção.'
        )
        return 'Olá', title, stay, instructions, 'Contato'
    if reservation.lang == 'zh':
        title = '预订已确认' if confirmed else '待付款预订'
        timing = (
            (f'请在{hours}小时内付款并提交凭证。' if hours else '') +
            f'如前台在乌拉圭时间 {deadline:%Y年%m月%d日 %H:%M} 前未确认收款，名额将自动释放。'
            if deadline else '您的预订申请不会自动过期。付款后方可确认预订。'
        )
        instructions = (
            '已确认收款，期待在营地与您见面！' if confirmed else
            timing + f'请致电前台 {phone}，咨询付款方式及如何提交付款凭证。也可在前台出示凭证或直接付款。'
        )
        return '您好', title, stay, instructions, '联系方式'
    title = 'Reserva confirmada' if confirmed else 'Pre-reserva pendiente de pago'
    count = 'persona' if reservation.guests == 1 else 'personas'
    stay = f'{venue} · {reservation.check_in:%d/%m/%Y} al {reservation.check_out:%d/%m/%Y} · {reservation.guests} {count}'
    if reservation.total_label:
        stay += f' · Total estimado {reservation.total_label}'
    term = '1 hora' if hours == 1 else f'{hours} horas'
    timing = (
        (f'Tenés {term} para pagar y presentar el comprobante. ' if hours else '') +
        f'El plazo vence el {deadline:%d/%m/%Y a las %H:%M} (hora de Uruguay). '
        'Si recepción no confirma el pago a tiempo, el cupo se libera automáticamente. '
        if deadline else 'Tu pre-reserva no vence automáticamente. Para confirmarla, todavía tenés que pagar. '
    )
    instructions = (
        'Registramos tu pago. ¡Te esperamos en el camping!' if confirmed else
        timing +
        f'Llamá a recepción al {phone} para consultar dónde realizar el pago y cómo enviar el comprobante. '
        'También podés presentar el comprobante o pagar en ventanilla.'
    )
    return 'Hola', title, stay, instructions, 'Consultas'
