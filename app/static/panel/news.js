(() => {
  const form = document.getElementById('news-form');
  const root = document.getElementById('news-editor');
  const error = document.getElementById('news-error');
  const save = document.getElementById('save-news');
  const remove = document.getElementById('remove-news');
  const confirm = document.getElementById('news-confirm');
  const link = document.getElementById('news-link');
  const url = document.getElementById('link-url');
  const action = form.elements.namedItem('action').value;
  const max = Number(root.dataset.limit);
  let range;

  function showError(message) {
    error.textContent = message;
    error.hidden = false;
    error.focus();
  }

  const editor = new Quill(root, {
    theme: 'snow',
    placeholder: 'Escribí acá la información para quienes visitan el camping…',
    formats: ['header', 'bold', 'italic', 'underline', 'list', 'blockquote', 'link'],
    modules: {
      toolbar: {
        container: '#news-toolbar',
        handlers: {
          link(enabled) {
            if (!enabled) return this.quill.format('link', false, 'user');
            range = this.quill.getSelection(true);
            url.value = '';
            link.returnValue = '';
            link.showModal();
          },
        },
      },
    },
  });
  editor.root.setAttribute('role', 'textbox');
  editor.root.setAttribute('aria-labelledby', 'body-label');
  editor.root.setAttribute('aria-multiline', 'true');
  editor.root.setAttribute('aria-required', 'true');
  editor.root.setAttribute('aria-describedby', 'news-count');
  editor.setContents(JSON.parse(root.dataset.content));
  editor.history.clear();
  for (const control of document.querySelectorAll('#news-toolbar button')) {
    control.setAttribute('aria-label', control.title);
    if (control.classList.contains('ql-header')) control.textContent = 'H' + control.value;
  }

  link.addEventListener('close', () => {
    if (link.returnValue !== 'confirm' || !range) return;
    const href = url.value.trim();
    if (range.length) editor.formatText(range.index, range.length, 'link', href, 'user');
    else editor.insertText(range.index, href, 'link', href, 'user');
    editor.setSelection(range.index + (range.length || href.length), 0);
  });
  function count() {
    const length = [...editor.getText()].length - 1;
    const counter = document.getElementById('news-count');
    counter.textContent = length + ' / ' + max;
    counter.classList.toggle('too-long', length > max);
    return length;
  }
  editor.on('text-change', count);
  count();

  for (const field of form.querySelectorAll('input[type="file"]')) {
    const parent = field.closest('.news-upload');
    const preview = parent.querySelector('img');
    const original = preview.getAttribute('src');
    const alert = parent.querySelector('.news-file-error');
    const reset = parent.querySelector('.news-reset');
    let objectUrl;
    reset.addEventListener('click', () => {
      field.value = '';
      field.dispatchEvent(new Event('change'));
      field.focus();
    });
    field.addEventListener('change', async () => {
      const file = field.files[0];
      reset.hidden = !file;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      field.setCustomValidity('');
      alert.textContent = '';
      preview.hidden = !original;
      if (original) preview.src = original;
      else preview.removeAttribute('src');
      if (!file) return;
      function invalid(message) {
        field.setCustomValidity(message);
        alert.textContent = message;
      }
      if (file.size > 12 * 1024 * 1024) return invalid('La imagen supera los 12 MB.');
      field.setCustomValidity('Esperá mientras se comprueba la imagen.');
      const test = new Image();
      objectUrl = URL.createObjectURL(file);
      test.src = objectUrl;
      try {
        await test.decode();
      } catch {
        if (file === field.files[0]) invalid('Elegí una imagen JPG, PNG o WebP válida.');
        return;
      }
      if (file !== field.files[0]) return;
      const { width, height } = field.dataset;
      if (test.naturalWidth !== Number(width) || test.naturalHeight !== Number(height)) {
        return invalid('La imagen mide ' + test.naturalWidth + ' × ' + test.naturalHeight
          + ' px. Se necesitan ' + width + ' × ' + height + ' px.');
      }
      preview.src = objectUrl;
      preview.hidden = false;
      field.setCustomValidity('');
    });
  }

  async function send(operation) {
    if (save.disabled) return;
    const payload = operation === 'remove' ? new FormData() : new FormData(form);
    if (operation === 'remove') {
      for (const name of ['csrf_token', 'revision']) payload.set(name, form.elements.namedItem(name).value);
    }
    payload.set('action', operation);
    if (operation !== 'remove') payload.set('content', JSON.stringify(editor.getContents().ops));
    if (operation === 'remove' || operation === 'replace') payload.set('confirm', operation);
    save.disabled = true;
    if (remove) remove.disabled = true;
    error.hidden = true;
    try {
      const response = await fetch(form.getAttribute('action'), { method: 'POST', body: payload });
      const data = await response.json();
      if (response.ok && data.ok) {
        window.location.replace(form.dataset.return);
        return;
      }
      showError(data.error || 'No se pudo guardar. Verificá la publicación antes de reintentar.');
    } catch {
      showError('No se pudo comprobar el resultado. Revisá tu sesión y la publicación antes de reintentar.');
    }
    save.disabled = false;
    if (remove) remove.disabled = false;
  }

  function ask() {
    confirm.returnValue = '';
    confirm.showModal();
  }
  confirm?.addEventListener('close', () => {
    if (confirm.returnValue === 'confirm') send(remove ? 'remove' : 'replace');
  });
  remove?.addEventListener('click', ask);
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!editor.getText().trim() || count() > max) {
      showError('Escribí el texto de la novedad. El máximo es de ' + max + ' caracteres.');
      return;
    }
    if (action === 'replace') ask();
    else send(action);
  });
  document.getElementById('editor-unavailable').hidden = true;
  save.disabled = false;
  if (remove) remove.disabled = false;
})();
