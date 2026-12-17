for (const button of document.querySelectorAll('[data-action-dialog]')) {
  button.addEventListener('click', () => {
    const dialog = document.getElementById(button.dataset.actionDialog);
    const form = dialog.querySelector('form');
    form.reset();
    form.action = button.dataset.url;
    dialog.querySelector('[data-booking-summary]').textContent = button.dataset.summary;
    if (form.elements.expected_status) form.elements.expected_status.value = button.dataset.status;
    if (dialog.id === 'movement') {
      dialog.querySelector('h2').textContent = button.textContent;
      form.querySelector('[data-submit]').textContent = button.textContent;
    }
    dialog.showModal();
  });
}

for (const button of document.querySelectorAll('[data-dismiss]')) {
  button.addEventListener('click', () => button.closest('dialog').close());
}

for (const form of document.querySelectorAll('form[method="post"]')) {
  form.addEventListener('submit', (event) => {
    if (!event.submitter || event.submitter.formMethod === 'dialog') return;
    event.submitter.disabled = true;
    event.submitter.dataset.submitted = 'true';
  });
}
window.addEventListener('pageshow', () => {
  for (const button of document.querySelectorAll('[data-submitted]')) button.disabled = false;
});

const reservationForm = document.querySelector('[data-reservation-form]');
if (reservationForm) trackAvailability(reservationForm);

function trackAvailability(form) {
  const service = form.elements.namedItem('service_id');
  const arrival = form.elements.namedItem('check_in');
  const departure = form.elements.namedItem('check_out');
  const guests = form.elements.namedItem('guests');
  const message = form.querySelector('[data-reservation-availability]');
  let request;

  function notify(text, state) {
    message.textContent = text;
    message.dataset.state = state;
    message.hidden = !text;
  }

  async function update() {
    request?.abort();
    const capacity = service.selectedOptions[0]?.dataset.capacity;
    if (capacity) guests.max = capacity;
    else guests.removeAttribute('max');
    if (!service.value || !arrival.value || !departure.value || arrival.value >= departure.value) {
      notify('', '');
      return;
    }

    const current = new AbortController();
    request = current;
    const url = new URL(form.dataset.availabilityUrl, window.location.href);
    url.search = new URLSearchParams({ service_id: service.value, start_date: arrival.value, end_date: departure.value });
    notify('Consultando cupos…', 'loading');
    try {
      const response = await fetch(url, { signal: current.signal });
      if (!response.ok) throw new Error('No se pudo consultar');
      const { services } = await response.json();
      if (current.signal.aborted) return;
      const units = services[0]?.available_units ?? 0;
      if (!units) notify('No hay cupo para todas las noches. Probá con otras fechas.', 'full');
      else {
        const nights = services[0].days.length;
        const amount = (services[0].price * nights).toLocaleString('es-UY');
        notify(`${units} ${units === 1 ? 'cupo libre' : 'cupos libres'} · ${nights} ${nights === 1 ? 'noche' : 'noches'} · Total estimado ${services[0].currency} ${amount}`, 'open');
      }
    } catch {
      if (!current.signal.aborted) notify('No se pudieron consultar los cupos. Volvé a elegir las fechas para reintentar.', 'full');
    }
  }

  for (const field of [service, arrival, departure]) field.addEventListener('change', update);
  void update();
}
