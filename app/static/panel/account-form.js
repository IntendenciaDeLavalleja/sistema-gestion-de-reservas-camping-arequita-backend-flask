const toggle = document.querySelector('#password-toggle');
const fields = [...document.querySelectorAll('#password, #password_confirmation')];

if (toggle && fields.length) {
  toggle.hidden = false;
  toggle.addEventListener('click', () => {
    const show = toggle.getAttribute('aria-pressed') === 'false';
    for (const field of fields) {
      field.type = show ? 'text' : 'password';
    }
    toggle.setAttribute('aria-pressed', String(show));
  });
}
