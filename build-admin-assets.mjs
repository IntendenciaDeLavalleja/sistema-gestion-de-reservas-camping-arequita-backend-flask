import { copyFileSync } from 'node:fs';

copyFileSync('node_modules/flowbite/dist/flowbite.min.js', 'app/static/admin/flowbite.min.js');
copyFileSync('node_modules/temporal-polyfill/global.js', 'app/static/admin/temporal.js');
