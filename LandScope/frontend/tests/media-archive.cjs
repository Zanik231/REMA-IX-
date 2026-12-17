const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const code = fs.readFileSync(path.join(__dirname, '../js/catalog.js'), 'utf8');
new vm.Script(code); // Parse the complete browser script without DOM side effects.
const fragment = (start, end) => code.slice(code.indexOf(start), code.indexOf(end));
const calls = [];
const context = vm.createContext({
  URL,
  location: { origin: 'https://rema.test' },
  fetch: async (url) => {
    calls.push(url);
    const source = new URL(url, 'https://rema.test').searchParams.get('source');
    return { ok: true, json: async () => [`/media/${source}/23/123/photo-01.webp`] };
  },
});
vm.runInContext([
  fragment('const photoRequests =', 'const photoObserver ='),
  fragment('function fullSizePhoto(', 'function coverMarkup('),
  fragment('function photoUrls(', 'function photoMarkup('),
  'globalThis.mediaTest = { photoUrls, fullSizePhoto, loadListingPhotos };',
].join('\n'), context);

(async () => {
  const api = context.mediaTest;
  assert.equal(api.photoUrls({ photos: ['/media/cian/23/123/photo-01.webp'] })[0],
    'https://rema.test/media/cian/23/123/photo-01.webp');
  assert.equal(api.photoUrls({ photos: [null, {}, '', 'javascript:alert(1)', 'https://user:pass@example.test/a', '/api/private', '//evil.test/image'] }).length, 0);
  assert.equal(api.fullSizePhoto('/media/ru09/23/123/photo-01.webp'),
    'https://rema.test/media/ru09/23/123/photo-01.webp');
  const ru09 = { archivedScreenshotUrl: '/api/listing-screenshot?id=123&source=ru09' };
  const cian = { archivedScreenshotUrl: '/api/listing-screenshot?id=123&source=cian' };
  await Promise.all([api.loadListingPhotos(ru09), api.loadListingPhotos(cian)]);
  assert.equal(calls.length, 2);
  assert(calls.some(url => url.includes('source=cian')));
  assert(calls.some(url => url.includes('source=ru09')));
  assert.equal(api.photoUrls(cian)[0], 'https://rema.test/media/cian/23/123/photo-01.webp');
  await api.loadListingPhotos(cian);
  assert.equal(calls.length, 2);
  console.log('Media archive frontend: local URLs, source separation, cache and input checks passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
