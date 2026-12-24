const form = document.querySelector('[data-policy]');
const hours = form.elements.hold_hours;
const months = form.elements.advance_months;
const holdPreview = form.querySelector('[data-hold-preview]');
const calendarPreview = form.querySelector('[data-calendar-preview]');

let temporal = globalThis.Temporal;

function toggleLimit(input, limited) {
  if (!limited && !input.disabled) {
    input.dataset.previous = input.value;
    input.value = '';
  } else if (limited && input.disabled) {
    input.value = input.dataset.previous ?? input.defaultValue;
  }
  input.disabled = !limited;
  input.required = limited;
}

function update() {
  toggleLimit(hours, form.elements.hold_mode.value === 'limited');
  toggleLimit(months, form.elements.calendar_mode.value === 'limited');

  if (hours.disabled) {
    holdPreview.textContent = 'El cupo queda reservado hasta que recepción confirme el pago o cancele la pre-reserva.';
  } else if (hours.validity.valid) {
    const term = hours.valueAsNumber === 1 ? '1 hora' : hours.valueAsNumber + ' horas';
    holdPreview.textContent = 'El cupo se libera en ' + term + ' si el pago sigue pendiente.';
  } else {
    holdPreview.textContent = 'Ingresá una cantidad de horas entera y positiva.';
  }

  if (months.disabled) {
    calendarPreview.textContent = 'El calendario web queda abierto sin límite de anticipación.';
  } else if (!months.validity.valid) {
    calendarPreview.textContent = 'Ingresá 0 o más meses enteros.';
  } else if (temporal) {
    const first = temporal.PlainDate.from(form.dataset.today).with({ day: 1 });
    const checkout = first.add({ months: months.valueAsNumber + 1 });
    const format = date => date.toString().split('-').reverse().join('/');
    calendarPreview.textContent = 'Última noche disponible el ' + format(checkout.subtract({ days: 1 }))
      + '. Salida hasta el ' + format(checkout) + '.';
  } else {
    calendarPreview.textContent = 'Se habilitan el mes actual y los meses adicionales indicados.';
  }
}

form.addEventListener('input', update);
window.addEventListener('pageshow', update);
update();
if (!temporal) {
  temporal = await import('../admin/temporal.js').then(() => globalThis.Temporal).catch(() => undefined);
  update();
}
