// ytg: growth notes on YouTube pages. It reads the page you are on and YouTube's public
// feeds for that channel, and sends nothing anywhere else. Self-check: node extension/ytg.js
// Runs in the page's own world (manifest "world": "MAIN") to ask the player for the video's
// details. YouTube enforces Trusted Types, so the panel is built with textContent only.
const HOOK = /\?|\b(how|why|what|when|who|which|vs|versus|truth|secret|mistake|never|stop|before|without|kyu|kyun|kyon|kaise|kya|sach|galti)\b|क्यों|कैसे|क्या|सच|गलती/i;
const FEEDS = {'long video': 'UULF', 'Short': 'UUSH', 'live stream': 'UULV'};

// The same checklists as `ytg.py title` and `ytg.py video`: rules of thumb, not predictions.
function titleCheck(t) {
  const words = t.trim().split(/\s+/), n = [...t].length;
  const caps = words.filter(w => w.length > 2 && w === w.toUpperCase() && w !== w.toLowerCase()).length;
  return [
    [n >= 20 && n <= 60, `Keep it 20 to 60 characters. This is ${n}; search and phones cut titles near 60.`],
    [words.length >= 4 && words.length <= 12, `Use 4 to 12 words. This has ${words.length}.`],
    [/\d/.test(t), 'Add a specific number: a count, a year, an amount.'],
    [HOOK.test(t), 'Open a question or a contrast (how, why, vs, the mistake) so there is a reason to click.'],
    [caps <= 2 && t.split('!').length <= 2, 'Drop the shouting: two all-caps words and one exclamation mark at most.'],
    [!/^\s*(ep(isode)?|part)\s*\.?\s*\d+/i.test(t), 'Do not open with an episode or part number. Lead with the hook and put the number last.'],
    [t.split('#').length <= 3, 'Keep hashtags out of the title (two at most); they push the hook out of view.'],
  ];
}

function seoCheck(v) {
  const kw = (v.tags[0] || '').toLowerCase(), d = v.desc;
  const hashtags = (d.match(/#[^\s#]+/g) || []).length;
  const checks = [
    [d.length >= 200, `Write a description of 200 characters or more. This has ${d.length}.`],
    [hashtags >= 1 && hashtags <= 5, 'Use 1 to 5 hashtags in the description.'],
    [v.tags.length > 0 && v.tags.join('').length <= 500, 'Add a few tags and stay under 500 characters. YouTube says tags matter little, mostly for misspellings.'],
  ];
  if (kw) checks.push([v.title.toLowerCase().includes(kw), `Put '${kw}' (the first tag) in the title.`],
                      [d.slice(0, 200).toLowerCase().includes(kw), `Put '${kw}' in the first two lines of the description.`]);
  if (v.long) checks.push([(d.match(/^\s*\d{1,2}:\d{2}/gm) || []).length >= 3, 'Add chapters: three or more timestamps, the first at 0:00.'],
                          [v.ownCaptions, 'Upload your own captions; auto captions are not indexed as well.']);
  return checks;
}

const score = checks => Math.round(100 * checks.filter(c => c[0]).length / checks.length);
const median = xs => { const s = [...xs].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const ENT = {amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", '#39': "'"};

// A regex, not DOMParser: parseFromString is blocked by Trusted Types on youtube.com.
function parseFeed(xml) {
  const pick = (e, re) => (e.match(re) || [])[1] || '';
  return xml.split('<entry>').slice(1).map(e => ({
    id: pick(e, /<yt:videoId>([^<]+)/),
    title: pick(e, /<title>([^<]*)/).replace(/&(amp|lt|gt|quot|apos|#39);/g, (_, k) => ENT[k]),
    at: Date.parse(pick(e, /<published>([^<]+)/)),
    views: +pick(e, /<media:statistics views="(\d+)"/),
  }));
}

// Views against the middle of the channel's other uploads of the same format; null under 3 others.
// ponytail: the feed holds only the newest 15, and young videos pull the middle down. `ytg.py outliers` reads 50.
function outlier(views, others) {
  const m = others.length >= 3 ? median(others) : 0;
  return m ? views / m : null;
}

const compact = n => new Intl.NumberFormat('en', {notation: 'compact', maximumFractionDigits: 1}).format(n);
const times = x => (x >= 10 ? Math.round(x) : x.toFixed(1)) + 'x';
function age(h) {
  const d = h / 24;
  return h < 48 ? [Math.max(1, Math.round(h)), 'hours'] : d < 60 ? [Math.round(d), 'days'] : d < 730 ? [Math.round(d / 30.4), 'months'] : [Math.round(d / 365), 'years'];
}
function verdict(x, fmt) {
  if (x === null) return `Too few recent ${fmt}s on this channel to say what is usual.`;
  if (x >= 2) return `Running at ${times(x)} this channel's usual ${fmt}.`;
  if (x >= 0.5) return `About usual for this channel's ${fmt}s (${times(x)}).`;
  return `Under this channel's usual ${fmt} (${times(x)}).`;
}

if (typeof document === 'undefined') {            // node: the self-check
  const assert = require('assert');
  const good = titleCheck('Why 3 banks reject your UPI payment'), bad = titleCheck('EP 12 WOW AMAZING INSANE!!');
  assert.strictEqual(score(good), 100);
  assert.deepStrictEqual(bad.map(c => c[0]), [true, true, true, false, false, false, true]);
  const xml = '<feed><entry><yt:videoId>a1</yt:videoId><title>Tom &amp; Jerry &#39;s</title><published>2026-12-15T14:00:07+00:00</published>'
    + '<media:statistics views="606378"/></entry><entry><yt:videoId>b2</yt:videoId><title>x</title></entry></feed>';
  const f = parseFeed(xml);
  assert.deepStrictEqual([f.length, f[0].id, f[0].title, f[0].views, f[1].views], [2, 'a1', "Tom & Jerry 's", 606378, 0]);
  assert.strictEqual(f[0].at, Date.UTC(2026, 11, 15, 14, 0, 7));
  assert.strictEqual(median([5, 1, 3]), 3); assert.strictEqual(median([4, 1, 3, 2]), 2.5);
  assert.strictEqual(outlier(900, [100, 300, 500]), 3); assert.strictEqual(outlier(900, [100, 300]), null);
  assert.strictEqual(outlier(900, [0, 0, 0]), null);
  const seo = seoCheck({title: 'UPI limit explained', desc: '0:00 a\n1:10 b\n2:30 c #upi', tags: ['upi limit'], long: true, ownCaptions: false});
  assert.deepStrictEqual(seo.map(c => c[0]), [false, true, true, true, false, true, false]);
  assert.strictEqual(seoCheck({title: 't', desc: '', tags: [], long: false}).length, 3);
  assert.deepStrictEqual([age(5), age(72), age(24 * 90), age(24 * 800)], [[5, 'hours'], [3, 'days'], [3, 'months'], [2, 'years']]);
  assert.ok(verdict(3.44, 'Short').includes('3.4x') && verdict(null, 'Short').startsWith('Too few'));
  console.log('selftest ok');
} else {
  const el = (tag, cls, text, kids = []) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    e.append(...kids);
    return e;
  };
  const cache = new Map();
  const feed = (fmt, cid) => {                    // ponytail: kept until the tab reloads, no expiry
    const id = FEEDS[fmt] + cid.slice(2);
    if (!cache.has(id)) cache.set(id, fetch('/feeds/videos.xml?playlist_id=' + id).then(r => r.ok ? r.text() : '').then(parseFeed, () => []));
    return cache.get(id);
  };
  const feeds = async cid => Object.fromEntries(await Promise.all(Object.keys(FEEDS).map(async f => [f, await feed(f, cid)])));

  function show(kids, inSidebar) {
    document.getElementById('ytg')?.remove();
    const body = el('div', 'ytg-body', null, kids), closed = localStorage.getItem('ytg-closed') === '1';
    const btn = el('button', null, closed ? 'Show' : 'Hide');
    btn.type = 'button';
    btn.onclick = () => {
      body.hidden = !body.hidden;
      btn.textContent = body.hidden ? 'Show' : 'Hide';
      localStorage.setItem('ytg-closed', body.hidden ? '1' : '0');
    };
    body.hidden = closed;
    const box = el('aside', inSidebar ? '' : 'ytg-float', null, [el('header', null, null, [el('b', null, 'ytg'), el('span', null, 'growth notes'), btn]), body]);
    box.id = 'ytg';
    const side = inSidebar && document.querySelector('ytd-watch-flexy #secondary-inner');
    side ? side.prepend(box) : (box.className = 'ytg-float', document.body.append(box));
  }
  const stat = (num, label) => el('div', 'ytg-stat', null, [el('b', null, num), el('span', null, label)]);
  const checklist = (name, checks) => {
    const fails = checks.filter(c => !c[0]);
    return el('section', null, null, [
      el('h3', null, name, [el('span', null, `${score(checks)} of 100`)]),
      fails.length ? el('ul', null, null, fails.map(c => el('li', null, c[1]))) : el('p', 'ytg-ok', 'Passes every check.'),
    ]);
  };

  async function video(id, isShort, still) {
    const pr = document.querySelector(isShort ? '#shorts-player' : '#movie_player')?.getPlayerResponse?.();
    const d = pr?.videoDetails;
    if (d?.videoId !== id || !d.channelId) return false;          // the player has not loaded this video yet
    const all = await feeds(d.channelId);
    if (!still()) return true;
    const mf = pr.microformat?.playerMicroformatRenderer || {};
    const fmt = isShort || mf.isShortsEligible || all.Short.some(v => v.id === id) ? 'Short' : d.isLiveContent ? 'live stream' : 'long video';
    const at = all[fmt].find(v => v.id === id)?.at || Date.parse(mf.publishDate || mf.uploadDate);
    const views = +(d.viewCount || mf.viewCount) || 0, likes = +mf.likeCount, hours = Math.max((Date.now() - at) / 36e5, 1);
    const others = all[fmt].filter(v => v.id !== id).map(v => v.views), x = outlier(views, others);
    const [n, unit] = age(hours), tags = d.keywords || [];
    const copy = el('button', null, 'Copy tags');
    copy.type = 'button';
    copy.onclick = () => navigator.clipboard.writeText(tags.join(', ')).then(() => { copy.textContent = 'Copied'; });
    show([
      el('p', 'ytg-lead', verdict(x, fmt)),
      el('div', 'ytg-stats', null, [
        stat(isFinite(at) ? compact(views / hours) : 'n/a', 'views an hour since upload'),
        stat(x === null ? 'n/a' : times(x), `of the usual ${fmt}`),
        stat(isFinite(at) ? String(n) : 'n/a', `${unit} old`),
      ]),
      el('p', 'ytg-dim', `${compact(views)} views` + (likes && views ? `, ${(100 * likes / views).toFixed(1)} likes per 100 views.` : '.') + (x === null ? ''
        : ` Usual is ${compact(median(others))}: the middle of this channel's other ${others.length} newest ${fmt}s.`)),
      checklist('Title', titleCheck(d.title || '')),
      checklist('Description and tags', seoCheck({
        title: d.title || '', desc: d.shortDescription || '', tags, long: fmt === 'long video',
        ownCaptions: (pr.captions?.playerCaptionsTracklistRenderer?.captionTracks || []).some(t => t.kind !== 'asr'),
      })),
      el('section', null, null, [
        el('h3', null, 'Tags', tags.length ? [copy] : []),
        tags.length ? el('p', 'ytg-tags', null, tags.map(t => el('span', null, t))) : el('p', 'ytg-dim', 'This video has no tags.'),
      ]),
    ], !isShort);
    return true;
  }

  const ids = new Map();
  async function channelId(path) {
    const direct = path.match(/^\/channel\/(UC[\w-]{22})/);
    if (direct) return direct[1];
    if (!ids.has(path)) ids.set(path, fetch(path).then(r => r.text()).then(t => (t.match(/"externalId":"(UC[\w-]{22})"/) || [])[1], () => undefined));
    return ids.get(path);
  }
  async function channel(path, still) {
    const cid = await channelId(path);
    if (!cid) return true;
    const all = await feeds(cid), month = Date.now() - 30 * 864e5, rows = [], ahead = [];
    if (!still()) return true;
    for (const [fmt, vs] of Object.entries(all)) {
      if (!vs.length) continue;
      const recent = vs.filter(v => v.at > month).length;
      rows.push(el('div', 'ytg-row', null, [
        el('span', null, fmt[0].toUpperCase() + fmt.slice(1) + 's'), el('b', null, compact(median(vs.map(v => v.views)))),
        el('span', null, `${recent === vs.length && recent >= 15 ? '15 or more' : recent} in 30 days`),
      ]));
      for (const v of vs) {
        const x = outlier(v.views, vs.filter(o => o !== v).map(o => o.views));
        if (x >= 1.5) ahead.push({...v, x, fmt});
      }
    }
    ahead.sort((a, b) => b.x - a.x);
    const link = v => { const a = el('a', null, v.title); a.href = '/watch?v=' + v.id; return el('li', null, null, [el('b', null, times(v.x)), a, el('span', null, `${v.fmt}, ${compact(v.views)} views`)]); };
    show(rows.length ? [
      el('p', 'ytg-lead', ahead.length ? `${ahead.length} of the newest uploads ${ahead.length > 1 ? 'run' : 'runs'} ahead of this channel's usual.` : 'Nothing in the newest uploads runs ahead of usual.'),
      el('section', null, null, [el('h3', null, 'Usual views', [el('span', null, 'middle of the newest 15')]), ...rows]),
      el('section', null, null, [el('h3', null, 'Ahead of usual', [el('span', null, '1.5x or more')]),
        ahead.length ? el('ol', null, null, ahead.slice(0, 5).map(link)) : el('p', 'ytg-dim', 'Each upload is judged against the others of its own format.')]),
    ] : [el('p', 'ytg-dim', 'This channel has no public uploads in its feeds.')], false);
    return true;
  }

  const where = () => {                           // YouTube changes pages without a reload, so read the address each time
    const p = location.pathname;
    const vid = p === '/watch' ? new URLSearchParams(location.search).get('v') : (p.match(/^\/(?:shorts|live)\/([\w-]{11})/) || [])[1];
    const chan = (p.match(/^\/(@[^/]+|channel\/UC[\w-]{22}|c\/[^/]+|user\/[^/]+)/) || [])[0];
    return {vid, chan, key: vid || chan || '', isShort: p.startsWith('/shorts/')};
  };
  let seen = '', busy = false;
  setInterval(async () => {
    const {vid, chan, key, isShort} = where();
    if (!key) { seen = ''; document.getElementById('ytg')?.remove(); return; }
    if (busy || (key === seen && document.getElementById('ytg'))) return;
    busy = true;
    const still = () => where().key === key;      // the viewer may have moved on while the feeds loaded
    try { if (await (vid ? video(vid, isShort, still) : channel(chan, still))) seen = key; }
    catch (e) { console.warn('ytg', e); }
    busy = false;
  }, 1000);
}
