const triggers = [...document.querySelectorAll('[data-date-picker]')];
const dialog = document.querySelector('#panel-date-dialog');
const locale = 'es-UY';

if (triggers.length && dialog?.showModal) {
  // Keep the native fields usable even if the optional browser polyfill fails to load.
  const temporal = globalThis.Temporal ?? await import('../admin/temporal.js')
    .then(() => globalThis.Temporal)
    .catch(() => undefined);
  if (temporal) initializeCalendar(temporal);
}

function initializeCalendar({ PlainDate, Now }) {
  const today = Now.plainDateISO('America/Montevideo');
  const lowerLimit = PlainDate.from('0001-01-01');
  const upperLimit = PlainDate.from('9999-12-31');
  const monthLabel = dialog.querySelector('[data-calendar-month]');
  const grid = dialog.querySelector('[data-calendar-days]');
  const previous = dialog.querySelector('[data-calendar-prev]');
  const next = dialog.querySelector('[data-calendar-next]');
  let input;
  let minimum;
  let maximum;
  let focusedDay;

  function clamp(day) {
    if (PlainDate.compare(day, minimum) < 0) return minimum;
    return PlainDate.compare(day, maximum) > 0 ? maximum : day;
  }

  function renderCalendar(moveFocus = false) {
    const month = focusedDay.with({ day: 1 });
    const monthEnd = month.with({ day: month.daysInMonth });
    const start = month.subtract({ days: month.dayOfWeek - 1 });
    const weekCount = Math.ceil((month.dayOfWeek - 1 + month.daysInMonth) / 7);
    monthLabel.textContent = month.toLocaleString(locale, { month: 'long', year: 'numeric' });
    previous.disabled = PlainDate.compare(month, minimum) <= 0;
    next.disabled = PlainDate.compare(monthEnd, maximum) >= 0;

    const rows = document.createDocumentFragment();
    let focusedButton;
    for (let row = 0; row < weekCount; row++) {
      const tr = document.createElement('tr');
      for (let column = 0; column < 7; column++) {
        const day = start.add({ days: row * 7 + column });
        const cell = document.createElement('td');
        const button = document.createElement('button');
        const serialized = day.toString();
        button.type = 'button';
        button.className = 'panel-calendar-day';
        button.textContent = day.day;
        button.dataset.day = serialized;
        if (day.month !== month.month) button.dataset.outside = '';
        button.disabled = !clamp(day).equals(day);
        button.tabIndex = day.equals(focusedDay) ? 0 : -1;
        button.setAttribute('aria-label', day.toLocaleString(locale, { dateStyle: 'full' }));
        button.setAttribute('aria-pressed', String(serialized === input.value));
        if (day.equals(today)) button.setAttribute('aria-current', 'date');
        if (button.tabIndex === 0) focusedButton = button;
        cell.append(button);
        tr.append(cell);
      }
      rows.append(tr);
    }
    grid.replaceChildren(rows);
    if (moveFocus) focusedButton?.focus();
    return focusedButton;
  }

  for (const trigger of triggers) {
    const field = document.getElementById(trigger.dataset.datePicker);
    if (!field) continue;
    trigger.addEventListener('click', () => {
      input = field;
      minimum = PlainDate.from(input.min || lowerLimit);
      maximum = PlainDate.from(input.max || upperLimit);
      focusedDay = clamp(input.value ? PlainDate.from(input.value) : today);
      const focus = renderCalendar();
      dialog.showModal();
      focus?.focus();
    });
    trigger.hidden = false;
    if (field.hasAttribute('data-date-submit')) field.form.hidden = true;

    const earlier = document.getElementById(field.dataset.dateAfter ?? '');
    if (earlier) {
      const setMinimum = () => {
        field.min = earlier.value ? PlainDate.from(earlier.value).add({ days: 1 }).toString() : '';
        if (field.value && field.min && field.value < field.min) field.value = '';
      };
      earlier.addEventListener('input', setMinimum);
      setMinimum();
    }
  }

  previous.addEventListener('click', () => {
    focusedDay = clamp(focusedDay.subtract({ months: 1 }));
    renderCalendar(true);
  });
  next.addEventListener('click', () => {
    focusedDay = clamp(focusedDay.add({ months: 1 }));
    renderCalendar(true);
  });
  grid.addEventListener('click', (event) => {
    const day = event.target.closest('button[data-day]');
    if (!day || day.disabled) return;
    input.value = day.dataset.day;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    dialog.close();
    if (input.hasAttribute('data-date-submit')) input.form.requestSubmit();
  });

  grid.addEventListener('keydown', (event) => {
    const button = event.target.closest('button[data-day]');
    if (!button) return;
    const day = PlainDate.from(button.dataset.day);
    const direction = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[event.key];
    let target;
    if (direction) target = day.add({ days: direction });
    else if (event.key === 'Home') target = day.subtract({ days: day.dayOfWeek - 1 });
    else if (event.key === 'End') target = day.add({ days: 7 - day.dayOfWeek });
    else if (event.key === 'PageUp' || event.key === 'PageDown') {
      const amount = event.key === 'PageUp' ? -1 : 1;
      target = day.add(event.shiftKey ? { years: amount } : { months: amount });
    } else return;
    event.preventDefault();
    focusedDay = clamp(target);
    renderCalendar(true);
  });
}
