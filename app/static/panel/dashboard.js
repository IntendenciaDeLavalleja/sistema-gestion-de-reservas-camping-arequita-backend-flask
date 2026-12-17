// Actualizar solo los cupos y los movimientos para no cerrar el calendario ni perder el foco.
let board = document.getElementById('live-board');
const status = document.getElementById('board-status');
let loading = false;

async function refreshBoard() {
  if (document.hidden || loading || document.querySelector('dialog[open]')) return;
  loading = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(location.href, { cache: 'no-store', signal: controller.signal });
    if (response.redirected) {
      status.textContent = 'Tu sesión terminó. Recargá la página para volver a ingresar.';
      return;
    }
    if (!response.ok) throw new Error();
    const current = new DOMParser().parseFromString(await response.text(), 'text/html');
    const next = current.getElementById('live-board');
    if (!next) throw new Error();
    if (next.dataset.date !== board.dataset.date) {
      status.textContent = 'Cambió el día. Recargá la página para ver la fecha de hoy.';
      return;
    }
    if (!next.isEqualNode(board)) {
      if (board.contains(document.activeElement)) {
        status.textContent = 'Hay novedades. Al salir del tablero se actualizarán los cupos.';
        board.addEventListener('focusout', () => setTimeout(refreshBoard, 0), { once: true });
        return;
      }
      board.replaceWith(next);
      board = next;
      status.textContent = 'Cupos y movimientos actualizados.';
    } else {
      status.textContent = '';
    }
  } catch {
    status.textContent = 'No pudimos actualizar los cupos. Comprobá la conexión antes de reservar.';
  } finally {
    clearTimeout(timeout);
    loading = false;
  }
}

setInterval(refreshBoard, 30000);
document.addEventListener('visibilitychange', refreshBoard);
window.addEventListener('pageshow', event => { if (event.persisted) refreshBoard(); });
