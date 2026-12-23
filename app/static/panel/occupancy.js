// La fecha visible pertenece siempre al último conteo que respondió el servidor.
let live = document.getElementById('occupancy-live');
const status = document.getElementById('occupancy-status');
let loading = false;

function resumeAfterFocus() {
  setTimeout(updateOccupancy, 0);
}

async function updateOccupancy() {
  if (loading || document.hidden) return;
  loading = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(location.href, { cache: 'no-store', signal: controller.signal });
    if (response.redirected || response.status === 401) {
      status.textContent = 'No se pudo renovar la consulta. Volvé a ingresar al panel.';
      return;
    }
    if (!response.ok) throw new Error();
    const next = new DOMParser().parseFromString(await response.text(), 'text/html')
      .getElementById('occupancy-live');
    if (!next) throw new Error();
    if (next.isEqualNode(live)) {
      status.textContent = '';
      return;
    }
    if (live.contains(document.activeElement)) {
      status.textContent = 'Actualización pendiente. El conteo se renovará al salir del detalle.';
      live.addEventListener('focusout', resumeAfterFocus, { once: true });
      return;
    }
    const oldCount = live.querySelector('#occupancy-total').textContent;
    const count = next.querySelector('#occupancy-total').textContent;
    const previousScroll = live.querySelector('.panel-data-region')?.scrollTop ?? 0;
    live.replaceWith(next);
    live = next;
    if (previousScroll) live.querySelector('.panel-data-region')?.scrollTo(0, previousScroll);
    status.textContent = oldCount === count ? '' : 'Personas dentro del camping: ' + count;
  } catch {
    status.textContent = 'Sin actualización. Se conserva el último conteo. Revisá la conexión.';
  } finally {
    clearTimeout(timeout);
    loading = false;
  }
}

setInterval(updateOccupancy, 60000);
document.addEventListener('visibilitychange', updateOccupancy);
window.addEventListener('pageshow', event => { if (event.persisted) updateOccupancy(); });
