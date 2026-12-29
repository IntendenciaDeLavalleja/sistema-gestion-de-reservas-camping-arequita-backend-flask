import { copyFileSync } from 'node:fs';

copyFileSync('node_modules/flowbite/dist/flowbite.min.js', 'app/static/admin/flowbite.min.js');
copyFileSync('node_modules/temporal-polyfill/global.js', 'app/static/admin/temporal.js');
copyFileSync('node_modules/quill/LICENSE', 'app/static/admin/quill.LICENSE.txt');
for (const asset of ['quill.js', 'quill.js.LICENSE.txt', 'quill.snow.css']) {
  copyFileSync('node_modules/quill/dist/' + asset, 'app/static/admin/' + asset);
}
