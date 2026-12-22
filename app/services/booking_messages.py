from datetime import UTC
from .reservation_service import CAMPING_TIME_ZONE


def booking_message(reservation, phone):
    """Usar el mismo texto en las dos versiones del correo."""
    confirmed = reservation.status == 'confirmado'
    deadline = reservation.expires_at.replace(tzinfo=UTC).astimezone(CAMPING_TIME_ZONE)
    venue = reservation.service.localized_name(reservation.lang)
    stay = f'{venue} · {reservation.check_in:%d/%m/%Y} – {reservation.check_out:%d/%m/%Y}'
    if reservation.total_label:
        stay += f' · {reservation.total_label}'
    if reservation.lang == 'en':
        title = 'Booking confirmed' if confirmed else 'Payment required to confirm your booking'
        instructions = (
            'We have verified your payment. See you at the campsite!' if confirmed else
            'You have 24 hours to pay and provide proof. '
            f'Call reception at {phone} to ask where to send your payment and how to provide your receipt. '
            'You can also show your receipt or pay at reception. Your place will be released '
            f'if reception does not confirm payment by {deadline:%d/%m/%Y at %H:%M} (Uruguay time).'
        )
        return 'Hello', title, stay, instructions, 'Contact'
    if reservation.lang == 'pt':
        title = 'Reserva confirmada' if confirmed else 'Pré-reserva aguardando pagamento'
        instructions = (
            'Registramos o pagamento. Esperamos você no camping!' if confirmed else
            'Você tem 24 horas para pagar e apresentar o comprovante. '
            f'Ligue para a recepção pelo número {phone} para saber onde fazer o pagamento e como enviar o comprovante. '
            'Você também pode apresentar o comprovante ou pagar na recepção. A vaga será liberada se a recepção '
            f'não confirmar o pagamento até {deadline:%d/%m/%Y às %H:%M} (horário do Uruguai).'
        )
        return 'Olá', title, stay, instructions, 'Contato'
    if reservation.lang == 'zh':
        title = '预订已确认' if confirmed else '待付款预订'
        instructions = (
            '已确认收款，期待在营地与您见面！' if confirmed else
            f'请在24小时内付款并提交凭证。请致电前台 {phone}，咨询付款方式及如何提交付款凭证。'
            f'也可在前台出示凭证或直接付款。如前台在乌拉圭时间 {deadline:%Y年%m月%d日 %H:%M} 前未确认收款，名额将自动释放。'
        )
        return '您好', title, stay, instructions, '联系方式'
    title = 'Reserva confirmada' if confirmed else 'Pre-reserva pendiente de pago'
    count = 'persona' if reservation.guests == 1 else 'personas'
    stay = f'{venue} · {reservation.check_in:%d/%m/%Y} al {reservation.check_out:%d/%m/%Y} · {reservation.guests} {count}'
    if reservation.total_label:
        stay += f' · Total estimado {reservation.total_label}'
    instructions = (
        'Registramos tu pago. ¡Te esperamos en el camping!' if confirmed else
        f'Tenés 24 horas para pagar y presentar el comprobante. El plazo vence el {deadline:%d/%m/%Y a las %H:%M} (hora de Uruguay). '
        f'Llamá a recepción al {phone} para consultar dónde realizar el pago y cómo enviar el comprobante. '
        'También podés presentar el comprobante o pagar en ventanilla. '
        'Si recepción no confirma el pago a tiempo, el cupo se libera automáticamente.'
    )
    return 'Hola', title, stay, instructions, 'Consultas'
