import {mkdir, readFile, writeFile, copyFile, cp} from 'node:fs/promises';
await mkdir('shared-public', {recursive:true});
const reportFile = 'live-2m-2026-11-29.json';
const reportPath = 'benchmarks/kafka/' + reportFile;
const report = JSON.parse(await readFile(reportPath, 'utf8'));
const runDate = new Intl.DateTimeFormat('en-GB', {dateStyle:'long', timeZone:'UTC'}).format(new Date(report.checked_at));
const number = new Intl.NumberFormat('en-GB');
const recordedBenchmark = `<p id="recorded-benchmark" class="caption" hidden>
  <strong>Recorded Kafka benchmark · ${runDate}</strong><br>
  In the Apple M1 lab run, ClickHouse stored ${number.format(report.distinct_ids)} distinct synthetic events
  at ${number.format(report.events_per_second)} events/s end to end.
  <a href="/${reportFile}" download>Download the recorded run (JSON)</a></p>`;
await copyFile(reportPath, 'shared-public/' + reportFile);
let html = await readFile('web/atlas-dashboard.html','utf8');
html = html.replace('<!-- recorded-benchmark -->', recordedBenchmark);
html = html.replace('<head>','<head><meta name="atlas-readonly" content="true">');
html = html.replace('Fictional positions and orders, published in ClickHouse during the demo.','Shared read-only demo. Fictional data in ClickHouse; connected to the team\'s demo server.');
html = html.replace('Fictional customers who compare, buy and receive orders. Data published in ClickHouse.','Shared read-only demo. Fictional customers, purchases and deliveries, plus real public datasets; connected to the team\'s demo server.');
html = html.replace(/<div class="controls">.*?<\/div><\/section>/,'<p class="caption">The simulation is controlled from the demo server.</p></section>');
html = html.replace('<button id="manual" class="secondary">Record a manual search</button>','<button id="manual" hidden disabled>Record a manual search</button>');
await writeFile('shared-public/index.html',html);
await Promise.all(['css','js'].map(ext=>copyFile('web/atlas-dashboard.'+ext,'shared-public/atlas-dashboard.'+ext)));

await copyFile('web/atlas-map.js','shared-public/atlas-map.js');
await Promise.all(['html','css','js'].map(ext=>copyFile('web/analytics.'+ext,'shared-public/analytics.'+ext)));
await cp('web/vendor/leaflet','shared-public/vendor/leaflet',{recursive:true});

await Promise.all(['html','css','js'].map(ext=>copyFile('web/classroom.'+ext,'shared-public/classroom.'+ext)));

await copyFile('web/classroom-live.js','shared-public/classroom-live.js');
await copyFile('web/classroom-map.js','shared-public/classroom-map.js');
await copyFile('web/classroom-mobile.css','shared-public/classroom-mobile.css');
await cp('web/vendor/qrcode','shared-public/vendor/qrcode',{recursive:true});

await cp('web/assets','shared-public/assets',{recursive:true});

const guide = await readFile('web/guided-demo.html', 'utf8');
await writeFile('shared-public/guided-demo.html', guide.replace('<!-- recorded-benchmark -->', recordedBenchmark));
await Promise.all(['css','js'].map(ext=>copyFile('web/guided-demo.'+ext,'shared-public/guided-demo.'+ext)));
