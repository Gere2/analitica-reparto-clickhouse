import {mkdir, readFile, writeFile, copyFile, cp} from 'node:fs/promises';
await mkdir('shared-public', {recursive:true});
let html = await readFile('web/atlas-dashboard.html','utf8');
html = html.replace('<head>','<head><meta name="atlas-readonly" content="true">');
html = html.replace('Fictional positions and orders, published in ClickHouse during the demo.','Shared read-only demo. Fictional data in ClickHouse; connected to the team\'s demo server.');
html = html.replace('Fictional customers who compare, buy and receive orders. Data published in ClickHouse.','Shared read-only demo. Fictional customers, purchases and deliveries, plus real public datasets; connected to the team\'s demo server.');
html = html.replace(/<div class="controls">.*?<\/div><\/section>/,'<p class="caption">The simulation is controlled from the demo server.</p></section>');
html = html.replace('<button id="manual" class="secondary">Record a manual search</button>','<button id="manual" hidden disabled>Record a manual search</button>');
await writeFile('shared-public/index.html',html);
await Promise.all(['css','js'].map(ext=>copyFile('web/atlas-dashboard.'+ext,'shared-public/atlas-dashboard.'+ext)));

await copyFile('web/atlas-map.js','shared-public/atlas-map.js');
await copyFile('web/gps-guide.js','shared-public/gps-guide.js');
await Promise.all(['js','css'].map(ext=>copyFile('web/gps-demo.'+ext,'shared-public/gps-demo.'+ext)));
await Promise.all(['html','css','js'].map(ext=>copyFile('web/analytics.'+ext,'shared-public/analytics.'+ext)));
await cp('web/vendor/leaflet','shared-public/vendor/leaflet',{recursive:true});

await Promise.all(['html','css','js'].map(ext=>copyFile('web/classroom.'+ext,'shared-public/classroom.'+ext)));

await copyFile('web/classroom-live.js','shared-public/classroom-live.js');
await copyFile('web/classroom-map.js','shared-public/classroom-map.js');
await copyFile('web/classroom-mobile.css','shared-public/classroom-mobile.css');
await cp('web/vendor/qrcode','shared-public/vendor/qrcode',{recursive:true});

await cp('web/assets','shared-public/assets',{recursive:true});

await Promise.all(['html','css','js'].map(ext=>copyFile('web/guided-demo.'+ext,'shared-public/guided-demo.'+ext)));

// Independent of the live API, so the script remains usable while the host is offline.
for (const name of ['ensayo.html','presentacion.html']) {
  await copyFile('web/' + name, 'shared-public/' + name);
}

// The host controls and local generator are deliberately excluded from this build.
for (const ext of ['css', 'js']) {
  await copyFile('web/shared-availability.' + ext, 'shared-public/shared-availability.' + ext);
}
for (const page of ['index.html', 'guided-demo.html']) {
  const path = 'shared-public/' + page;
  const source = await readFile(path, 'utf8');
  await writeFile(path, source.replace('</head>',
    '<link rel="stylesheet" href="/shared-availability.css"><script defer src="/shared-availability.js"></script></head>'));
}
