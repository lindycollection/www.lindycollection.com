(function() {
  const form = document.getElementById('suggestionForm') || document.getElementById('clipSuggestionForm');
  if (!form) return;

  const isClip = form.id === 'clipSuggestionForm';
  const siteEmail = form.dataset.siteEmail || (window.LINDY_CONFIG && window.LINDY_CONFIG.siteEmail) || "lindycollectionsite@gmail.com";
  const githubRepo = form.dataset.githubRepo || (window.LINDY_CONFIG && window.LINDY_CONFIG.githubRepo) || "lindycollection/www.lindycollection.com";
  const CONTRIBUTOR_STORAGE_KEY = 'lindy_contributor_name';

  // ---------------------------------------------------------------------------
  // 1. Contributor Name Persistence (localStorage)
  // ---------------------------------------------------------------------------
  const contributorInput = document.getElementById('contributorName');
  if (contributorInput) {
    try {
      const savedName = window.localStorage.getItem(CONTRIBUTOR_STORAGE_KEY);
      if (savedName && !contributorInput.value.trim()) {
        contributorInput.value = savedName;
      }
      contributorInput.addEventListener('change', function() {
        const val = this.value.trim();
        if (val) window.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, val);
      });
    } catch (e) {}
  }

  // ---------------------------------------------------------------------------
  // 2. Parse Site Catalog Data (on /suggest-new-clip/)
  // ---------------------------------------------------------------------------
  const catalog = { collections: [], pages: [], events: [], clips: [] };
  const pagesByCollection = new Map();
  const pageByNormPath = new Map();
  const clipById = new Map();
  const clipByNormPath = new Map();
  const clipsByYoutubeId = new Map();
  const clipsByInstagramId = new Map();
  const existingClipIdsSet = new Set();

  function normalizeLookupPath(raw) {
    if (!raw) return '';
    let s = String(raw).trim();
    try {
      if (s.includes('://')) {
        const u = new URL(s);
        s = u.pathname;
      }
    } catch (e) {}
    s = s.split('?')[0].split('#')[0].trim().replace(/^\/+|\/+$/g, '');
    if (s.endsWith('.html')) s = s.slice(0, -5);
    else if (s.endsWith('.md')) s = s.slice(0, -3);
    return s.replace(/^\/+|\/+$/g, '').toLowerCase();
  }

  if (isClip) {
    const catalogEl = document.getElementById('siteCatalogData');
    if (catalogEl) {
      try {
        const parsed = JSON.parse(catalogEl.textContent || '{}');
        const cmpTitle = (a, b) => String(a.t || '').localeCompare(String(b.t || ''), undefined, { sensitivity: 'base', numeric: true });
        if (Array.isArray(parsed.collections)) catalog.collections = parsed.collections;
        if (Array.isArray(parsed.pages)) catalog.pages = parsed.pages.slice().sort(cmpTitle);
        if (Array.isArray(parsed.events)) {
          catalog.events = parsed.events.slice().sort((a, b) => {
            const yrA = parseInt((String(a.id || '').match(/(19\d\d|20\d\d)/) || [])[1] || '0', 10);
            const yrB = parseInt((String(b.id || '').match(/(19\d\d|20\d\d)/) || [])[1] || '0', 10);
            if (yrB !== yrA) return yrB - yrA;
            return cmpTitle(a, b);
          });
        }
        if (Array.isArray(parsed.clips)) catalog.clips = parsed.clips.slice().sort(cmpTitle);
      } catch (err) {
        console.warn('Could not parse siteCatalogData:', err);
      }
    }

    catalog.collections.forEach(col => pagesByCollection.set(col.id, []));
    catalog.pages.forEach(p => {
      if (!pagesByCollection.has(p.c)) pagesByCollection.set(p.c, []);
      pagesByCollection.get(p.c).push(p);

      const norm = normalizeLookupPath(p.u);
      if (norm) pageByNormPath.set(norm, p);
      if (p.s) {
        const stemLower = String(p.s).toLowerCase();
        if (!pageByNormPath.has(stemLower)) pageByNormPath.set(stemLower, p);
        if (p.c === 'jazz') pageByNormPath.set('solo_jazz/' + stemLower, p);
        if (p.c === 'historical_figures' || p.c === 'people') {
          pageByNormPath.set('figures/' + stemLower, p);
          pageByNormPath.set('historical_figures/' + stemLower, p);
          pageByNormPath.set('people/' + stemLower, p);
        }
      }
    });

    catalog.clips.forEach(c => {
      const idLower = String(c.id || '').toLowerCase();
      if (idLower) {
        existingClipIdsSet.add(idLower);
        clipById.set(idLower, c);
      }
      const norm = normalizeLookupPath(c.u);
      if (norm) clipByNormPath.set(norm, c);
      if (c.yt) {
        if (!clipsByYoutubeId.has(c.yt)) clipsByYoutubeId.set(c.yt, []);
        clipsByYoutubeId.get(c.yt).push(c);
      }
      if (c.ig) {
        if (!clipsByInstagramId.has(c.ig)) clipsByInstagramId.set(c.ig, []);
        clipsByInstagramId.get(c.ig).push(c);
      }
    });
  }

  // ---------------------------------------------------------------------------
  // 3. Time & Media (YouTube / Instagram) URL Parsing Helpers
  // ---------------------------------------------------------------------------
  function parseTimestampToken(raw) {
    if (raw === null || raw === undefined) return null;
    const s = String(raw).trim().toLowerCase();
    if (!s) return null;
    if (/^\d+$/.test(s)) return parseInt(s, 10);
    if (/^\d+s$/.test(s)) return parseInt(s.slice(0, -1), 10);
    if (s.includes(':')) {
      const parts = s.split(':');
      if (parts.some(p => !/^\d+$/.test(p))) return NaN;
      if (parts.length === 2) return parseInt(parts[0], 10) * 60 + parseInt(parts[1], 10);
      if (parts.length === 3) return parseInt(parts[0], 10) * 3600 + parseInt(parts[1], 10) * 60 + parseInt(parts[2], 10);
      return NaN;
    }
    const hms = s.match(/^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$/);
    if (hms && (hms[1] || hms[2] || hms[3])) {
      return (parseInt(hms[1] || '0', 10) * 3600) +
             (parseInt(hms[2] || '0', 10) * 60) +
             parseInt(hms[3] || '0', 10);
    }
    return NaN;
  }

  function formatSecondsFriendly(totalSec) {
    const sec = Math.max(0, Math.floor(Number(totalSec) || 0));
    const hrs = Math.floor(sec / 3600);
    const mins = Math.floor((sec % 3600) / 60);
    const rem = sec % 60;
    const pad2 = n => (n < 10 ? '0' + n : String(n));
    if (hrs > 0) return `${hrs}:${pad2(mins)}:${pad2(rem)}`;
    return `${mins}:${pad2(rem)}`;
  }

  function parseMediaInput(raw) {
    const trimmed = String(raw || '').trim();
    const emptyResult = {
      platform: null,
      videoId: null,
      instagramId: null,
      instagramType: null,
      authorHint: '',
      startSec: null,
      endSec: null,
      unsupportedReason: ''
    };
    if (!trimmed) return emptyResult;

    // Check for Instagram URLs first
    if (/(?:^|\/\/|(?:www\.|m\.))(?:instagram\.com|instagr\.am)\//i.test(trimmed)) {
      let pathname = '';
      try {
        const urlCandidate = /^[a-z]+:\/\//i.test(trimmed) ? trimmed : 'https://' + trimmed;
        const u = new URL(urlCandidate);
        pathname = u.pathname || '';
      } catch (e) {
        pathname = trimmed.split('?')[0].split('#')[0];
      }

      if (/\/stories\//i.test(pathname)) {
        return Object.assign({}, emptyResult, {
          unsupportedReason: 'Instagram Stories expire after 24 hours and cannot be embedded. Please provide a public Instagram Post or Reel URL.'
        });
      }
      if (/\/share\//i.test(pathname)) {
        return Object.assign({}, emptyResult, {
          unsupportedReason: 'This is an Instagram /share/ redirect link. Please open it in your browser and copy the resolved instagram.com/reel/... or /p/... URL.'
        });
      }

      const igMatch = pathname.match(/^\/(?:([A-Za-z0-9._]+)\/)?(p|reel|reels|tv)\/([A-Za-z0-9_-]+)(?:\/|$)/i);
      if (igMatch) {
        const rawUser = igMatch[1] || '';
        const reservedSegments = new Set(['p', 'reel', 'reels', 'tv', 'explore', 'stories', 'share']);
        const authorHint = (rawUser && !reservedSegments.has(rawUser.toLowerCase())) ? rawUser : '';
        let igType = igMatch[2].toLowerCase();
        if (igType === 'reels') igType = 'reel';
        return {
          platform: 'instagram',
          videoId: null,
          instagramId: igMatch[3],
          instagramType: igType,
          authorHint: authorHint,
          startSec: null,
          endSec: null,
          unsupportedReason: ''
        };
      }
      return emptyResult;
    }

    if (/^[A-Za-z0-9_-]{11}$/.test(trimmed)) {
      return Object.assign({}, emptyResult, { platform: 'youtube', videoId: trimmed });
    }

    let videoId = null;
    let startSec = null;
    let endSec = null;

    const idPatterns = [
      /(?:youtu\.be\/)([A-Za-z0-9_-]{11})(?:[?&#/]|$)/,
      /(?:youtube(?:-nocookie)?\.com\/(?:embed|shorts|live|v)\/)([A-Za-z0-9_-]{11})(?:[?&#/]|$)/,
      /[?&]v=([A-Za-z0-9_-]{11})(?:[&#]|$)/
    ];
    for (const pat of idPatterns) {
      const m = trimmed.match(pat);
      if (m) {
        videoId = m[1];
        break;
      }
    }

    if (!videoId) return emptyResult;

    try {
      const urlCandidate = /^[a-z]+:\/\//i.test(trimmed) ? trimmed : 'https://' + trimmed;
      const u = new URL(urlCandidate);
      const tVal = u.searchParams.get('t') || u.searchParams.get('start') || u.searchParams.get('time_continue');
      const endVal = u.searchParams.get('end');
      if (tVal) {
        const parsedT = parseTimestampToken(tVal);
        if (!Number.isNaN(parsedT) && parsedT > 0) startSec = parsedT;
      }
      if (endVal) {
        const parsedE = parseTimestampToken(endVal);
        if (!Number.isNaN(parsedE) && parsedE > 0) endSec = parsedE;
      }
      if (startSec === null && u.hash) {
        const hashMatch = u.hash.match(/(?:^|[?&#])t=([0-9hms:]+)/i);
        if (hashMatch) {
          const parsedH = parseTimestampToken(hashMatch[1]);
          if (!Number.isNaN(parsedH) && parsedH > 0) startSec = parsedH;
        }
      }
    } catch (e) {
      const fallbackT = trimmed.match(/[?&#](?:t|start)=([0-9hms:]+)/i);
      if (fallbackT) {
        const parsedT = parseTimestampToken(fallbackT[1]);
        if (!Number.isNaN(parsedT) && parsedT > 0) startSec = parsedT;
      }
    }

    return Object.assign({}, emptyResult, {
      platform: 'youtube',
      videoId: videoId,
      startSec: startSec,
      endSec: endSec
    });
  }

  // ---------------------------------------------------------------------------
  // 4. Alerts, Tabs & License State
  // ---------------------------------------------------------------------------
  const tabEmailBtn = document.getElementById('tabEmailBtn');
  const tabGithubBtn = document.getElementById('tabGithubBtn');
  const panelEmail = document.getElementById('panelEmail');
  const panelGithub = document.getElementById('panelGithub');

  function setTab(isEmail) {
    if (!tabEmailBtn) return;
    tabEmailBtn.classList.toggle('active', isEmail);
    tabEmailBtn.setAttribute('aria-selected', isEmail);
    tabGithubBtn.classList.toggle('active', !isEmail);
    tabGithubBtn.setAttribute('aria-selected', !isEmail);
    panelEmail.classList.toggle('active', isEmail);
    panelGithub.classList.toggle('active', !isEmail);
  }
  if (tabEmailBtn && tabGithubBtn) {
    tabEmailBtn.onclick = () => setTab(true);
    tabGithubBtn.onclick = () => setTab(false);
  }

  const ccLicense = document.getElementById('ccLicense');
  const licenseBox = document.getElementById('licenseBox');
  const licenseWarning = document.getElementById('licenseWarning');
  const actionButtons = [
    document.getElementById('btnEmailClient'),
    document.getElementById('btnGmailWeb'),
    document.getElementById('btnCopyTemplate'),
    document.getElementById('btnGithubIssue')
  ].filter(Boolean);

  function updateLicense() {
    const agreed = !!(ccLicense && ccLicense.checked);
    if (licenseBox) licenseBox.classList.toggle('agreed', agreed);
    if (licenseWarning && agreed) licenseWarning.style.display = 'none';
    actionButtons.forEach(btn => btn.disabled = !agreed);
  }
  if (ccLicense) {
    ccLicense.onchange = updateLicense;
    updateLicense();
  }

  const statusAlert = document.getElementById('statusAlert');
  function showAlert(msg, type) {
    if (!statusAlert) return;
    statusAlert.className = 'submission-alert submission-alert-' + type;
    statusAlert.textContent = msg;
    statusAlert.style.display = 'block';
    statusAlert.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
  function hideAlert() {
    if (statusAlert) statusAlert.style.display = 'none';
  }

  // ---------------------------------------------------------------------------
  // 5. Auto-Fill State Helpers
  // ---------------------------------------------------------------------------
  function isEligibleForAutofill(el) {
    if (!el) return false;
    return !el.value.trim() || el.dataset.autofilled === 'true';
  }

  function setAutofilledValue(el, value, badgeEl) {
    if (!el) return;
    el.value = value;
    el.dataset.autofilled = value !== '' ? 'true' : 'false';
    el.classList.toggle('is-autofilled', value !== '');
    el.classList.remove('has-error');
    const err = document.getElementById('err-' + el.id);
    if (err) err.style.display = 'none';
    if (badgeEl) badgeEl.style.display = value !== '' ? 'inline-block' : 'none';
  }

  function markManualEdit(el, badgeEl) {
    if (!el) return;
    el.dataset.autofilled = 'false';
    el.classList.remove('is-autofilled');
    if (badgeEl) badgeEl.style.display = 'none';
  }

  // ---------------------------------------------------------------------------
  // 6. Clip Form Logic: Dropdowns, Media Auto-Fetch & Preview Player
  // ---------------------------------------------------------------------------
  let currentPlatform = '';
  let currentUploadDate = '';
  let currentYoutubeId = '';
  let currentInstagramId = '';
  let currentInstagramType = 'p';
  let getSelectedTargetUrls = () => {
    const t = document.getElementById('targetPage');
    return t && t.value.trim() ? [t.value.trim()] : [];
  };
  let getPrimaryAssocSlug = () => '';

  if (isClip) {
    const subSectionNew = document.getElementById('subSectionNewClip');
    const subSectionNewMeta = document.getElementById('subSectionNewClipMeta');
    const subSectionLink = document.getElementById('subSectionLinkExisting');
    const subSectionLinkNotes = document.getElementById('subSectionLinkNotes');
    const targetStar = document.getElementById('targetPageRequiredStar');
    const targetHint = document.getElementById('targetPageHint');
    const targetInputHidden = document.getElementById('targetPage');

    const ytInput = document.getElementById('clipYoutubeUrl');
    const ytFetchStatus = document.getElementById('ytFetchStatus');
    const btnRefetchYt = document.getElementById('btnRefetchYt');
    const ytPreviewCard = document.getElementById('ytPreviewCard');
    const ytPreviewPlayerWrap = document.getElementById('ytPreviewPlayerWrap');
    const igPreviewWrap = document.getElementById('igPreviewWrap');
    const ytMetaInfo = document.getElementById('ytMetaInfo');
    const ytTimeBtns = document.getElementById('ytTimeBtns');
    const ytTimeHint = document.getElementById('ytTimeHint');
    const ytTimestampFieldsRow = document.getElementById('ytTimestampFieldsRow');
    const existingClipsNotice = document.getElementById('existingVideoClipsNotice');
    const existingClipsHeading = document.getElementById('existingVideoClipsHeading');
    const existingClipsList = document.getElementById('existingVideoClipsList');

    const titleInput = document.getElementById('clipTitle');
    const clipIdInput = document.getElementById('clipId');
    const clipIdHint = document.getElementById('clipIdHint');
    const startInput = document.getElementById('clipStartTime');
    const endInput = document.getElementById('clipEndTime');
    const clipTypeSelect = document.getElementById('clipType');
    const clipEventSelect = document.getElementById('clipEventSelect');
    const clipEventCustomWrap = document.getElementById('clipEventCustomWrap');
    const clipEventCustomInput = document.getElementById('clipEvent');

    const tagAutoTitle = document.getElementById('tagAutoTitle');
    const tagAutoId = document.getElementById('tagAutoId');
    const tagAutoStart = document.getElementById('tagAutoStart');
    const tagAutoEnd = document.getElementById('tagAutoEnd');
    const tagAutoType = document.getElementById('tagAutoType');
    const tagAutoEvent = document.getElementById('tagAutoEvent');

    const btnSetStart = document.getElementById('btnSetStartFromPlayer');
    const btnSetEnd = document.getElementById('btnSetEndFromPlayer');
    const btnInlineSetStart = document.getElementById('btnInlineSetStart');
    const btnInlineSetEnd = document.getElementById('btnInlineSetEnd');
    const btnPreviewRange = document.getElementById('btnPreviewRange');

    const existingClipFilter = document.getElementById('existingClipFilter');
    const existingClipSelect = document.getElementById('existingClipSelect');
    const existingClipCustomWrap = document.getElementById('existingClipCustomWrap');
    const existingClipNameInput = document.getElementById('existingClipName');

    const assocRowsContainer = document.getElementById('assocRowsContainer');
    const btnAddAssocRow = document.getElementById('btnAddAssocRow');
    const refClipBanner = document.getElementById('refClipBanner');

    function getCurrentMode() {
      return (document.querySelector('input[name="clipMode"]:checked') || {}).value || 'new';
    }

    // ---- 6A. Smart Slug / Clip ID Generator ----
    function toCleanSlug(text, maxLen) {
      let s = String(text || '')
        .normalize('NFKD')
        .replace(/[\u0300-\u036f]/g, '')
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '_')
        .replace(/^_+|_+$/g, '');
      if (maxLen && s.length > maxLen) {
        const cut = s.slice(0, maxLen);
        const lastUnderscore = cut.lastIndexOf('_');
        s = (lastUnderscore >= Math.floor(maxLen * 0.55) ? cut.slice(0, lastUnderscore) : cut).replace(/_+$/g, '');
      }
      return s;
    }

    function generateUniqueClipId() {
      const rawTitle = (titleInput ? titleInput.value.trim() : '');
      if (!rawTitle) return '';

      const videoHasClips = !!(
        (currentYoutubeId && clipsByYoutubeId.has(currentYoutubeId)) ||
        (currentInstagramId && clipsByInstagramId.has(currentInstagramId))
      );
      const assocSlug = toCleanSlug(getPrimaryAssocSlug(), 20);
      let base = toCleanSlug(rawTitle, 36);
      if (!base) base = 'clip';

      let candidate = base;
      if ((videoHasClips || existingClipIdsSet.has(candidate)) && assocSlug && !candidate.includes(assocSlug)) {
        candidate = toCleanSlug(base, 26) + '_' + assocSlug;
      }

      if (currentPlatform === 'youtube' && existingClipIdsSet.has(candidate) && startInput && startInput.value.trim()) {
        const stSec = parseTimestampToken(startInput.value);
        if (!Number.isNaN(stSec) && stSec !== null && stSec > 0) {
          candidate = toCleanSlug(candidate, 32) + '_' + stSec + 's';
        }
      }

      let suffix = 2;
      const rootCandidate = candidate;
      while (existingClipIdsSet.has(candidate)) {
        candidate = toCleanSlug(rootCandidate, 35) + '_' + suffix;
        suffix++;
      }
      return candidate;
    }

    function updateClipIdCollisionHint() {
      if (!clipIdInput || !clipIdHint) return;
      const val = clipIdInput.value.trim().toLowerCase();
      if (val && existingClipIdsSet.has(val)) {
        const match = clipById.get(val);
        clipIdHint.textContent = `⚠️ A clip with ID "${val}" already exists (${match ? match.t : 'in archive'}). Choose a unique ID or use "Link an Existing Clip".`;
        clipIdHint.style.color = '#b45309';
      } else {
        clipIdHint.textContent = 'Lowercase alphanumeric and underscores only. Auto-generated from title.';
        clipIdHint.style.color = '';
      }
    }

    function maybeRefreshAutoClipId(force) {
      if (!clipIdInput) return;
      if (force || isEligibleForAutofill(clipIdInput)) {
        const generated = generateUniqueClipId();
        setAutofilledValue(clipIdInput, generated, tagAutoId);
      }
      updateClipIdCollisionHint();
    }

    // ---- 6B. Heuristic Suggestions for Categorization & Event ----
    function inferClipTypeFromTitle(title) {
      const t = String(title || '').toLowerCase();
      if (!t) return '';
      if (/\b(tutorial|how to|lesson|instruction|instructional|walkthrough|walk-through|breakdown|counts|teach|teaching)\b/.test(t)) {
        return 'tutorial';
      }
      if (/\b(class recap|workshop recap)\b/.test(t)) {
        return 'recap';
      }
      if (/\b(interview|oral history|conversation with|q\s*&\s*a)\b/.test(t)) {
        return 'interview';
      }
      if (/\b(finals?|prelims?|semi-?finals?|strictly|jack\s*(?:&|and|\+)\s*jill|contest|championships?|competition|invitational|open lindy)\b/.test(t)) {
        return 'competition';
      }
      return '';
    }

    function inferEventFromTitle(title) {
      const t = String(title || '').toLowerCase();
      if (!t) return '';
      for (const ev of catalog.events) {
        const evTitle = String(ev.t || '').toLowerCase();
        if (evTitle && t.includes(evTitle)) return ev.id;
        const yearMatch = ev.id.match(/(19\d\d|20\d\d)/);
        if (yearMatch) {
          const yr = yearMatch[1];
          if (ev.id.startsWith('camp_hollywood_') && (t.includes('camp hollywood ' + yr) || new RegExp('\\bch\\s*' + yr + '\\b').test(t))) {
            return ev.id;
          }
          if (ev.id.startsWith('ilhc_') && (t.includes('ilhc ' + yr) || t.includes('international lindy hop championships ' + yr))) {
            return ev.id;
          }
        }
      }
      return '';
    }

    // ---- 6C. Association Rows (Collection + Page Dropdowns) ----
    const assocRows = [];

    function populatePageOptions(pageSelect, colId, selectedUrl) {
      const isLinkMode = getCurrentMode() === 'link-existing';
      pageSelect.innerHTML = '';

      const placeholderOpt = document.createElement('option');
      placeholderOpt.value = '';
      placeholderOpt.textContent = isLinkMode
        ? '-- Select Target Page --'
        : '-- Optional: Standalone Clip (No Page) --';
      pageSelect.appendChild(placeholderOpt);

      if (!colId) {
        catalog.collections.forEach(col => {
          const pages = pagesByCollection.get(col.id) || [];
          if (!pages.length) return;
          const group = document.createElement('optgroup');
          group.label = col.label;
          pages.forEach(p => {
            const opt = document.createElement('option');
            opt.value = p.u;
            opt.textContent = p.t;
            opt.dataset.col = p.c;
            opt.dataset.slug = p.s || '';
            if (p.eid) opt.dataset.eid = p.eid;
            group.appendChild(opt);
          });
          pageSelect.appendChild(group);
        });
      } else if (colId !== '__custom__') {
        const pages = pagesByCollection.get(colId) || [];
        pages.forEach(p => {
          const opt = document.createElement('option');
          opt.value = p.u;
          opt.textContent = p.t;
          opt.dataset.col = p.c;
          opt.dataset.slug = p.s || '';
          if (p.eid) opt.dataset.eid = p.eid;
          pageSelect.appendChild(opt);
        });
      }

      const customOpt = document.createElement('option');
      customOpt.value = '__custom__';
      customOpt.textContent = '🔗 Other / Custom page URL…';
      pageSelect.appendChild(customOpt);

      if (selectedUrl) {
        pageSelect.value = selectedUrl;
      }
    }

    function syncAssocState() {
      const urls = [];
      let primarySlug = '';

      assocRows.forEach(row => {
        let val = '';
        if (row.colSelect.value === '__custom__' || row.pageSelect.value === '__custom__') {
          val = row.customInput.value.trim();
          if (val && !primarySlug) {
            const parts = normalizeLookupPath(val).split('/').filter(Boolean);
            primarySlug = parts[parts.length - 1] || '';
          }
        } else {
          val = row.pageSelect.value.trim();
          const selOpt = row.pageSelect.options[row.pageSelect.selectedIndex];
          if (selOpt && val) {
            if (!primarySlug && selOpt.dataset.slug) primarySlug = selOpt.dataset.slug;
            if (selOpt.dataset.eid && getCurrentMode() === 'new' && clipEventSelect && isEligibleForAutofill(clipEventSelect)) {
              setAutofilledValue(clipEventSelect, selOpt.dataset.eid, tagAutoEvent);
            }
          }
        }
        if (val && !urls.includes(val)) urls.push(val);
      });

      getSelectedTargetUrls = () => urls.slice();
      getPrimaryAssocSlug = () => primarySlug;

      if (targetInputHidden) {
        targetInputHidden.value = urls.join(', ');
      }
      if (urls.length > 0) {
        assocRows.forEach(r => {
          r.pageSelect.classList.remove('has-error');
          r.customInput.classList.remove('has-error');
        });
        const err = document.getElementById('err-targetPage');
        if (err) err.style.display = 'none';
      }

      assocRows.forEach((r, idx) => {
        if (idx === 0) r.pageSelect.id = 'assocPagePrimary';
        else r.pageSelect.removeAttribute('id');
        r.removeBtn.style.display = assocRows.length > 1 ? 'inline-flex' : 'none';
      });

      if (urls.length > 0) {
        const switchLink = document.getElementById('linkSwitchToChange');
        if (switchLink) {
          const base = switchLink.getAttribute('href').split('?')[0];
          switchLink.setAttribute('href', base + '?page=' + encodeURIComponent(urls[0]));
        }
      }

      maybeRefreshAutoClipId(false);
    }

    function createAssocRow(initialPageUrl) {
      if (!assocRowsContainer) return null;

      const rowEl = document.createElement('div');
      rowEl.className = 'assoc-row';

      const colSelect = document.createElement('select');
      colSelect.className = 'submission-select assoc-collection-select';
      colSelect.setAttribute('aria-label', 'Page Category');

      const allOpt = document.createElement('option');
      allOpt.value = '';
      allOpt.textContent = '-- All Categories --';
      colSelect.appendChild(allOpt);

      catalog.collections.forEach(col => {
        const opt = document.createElement('option');
        opt.value = col.id;
        opt.textContent = col.label;
        colSelect.appendChild(opt);
      });

      const customColOpt = document.createElement('option');
      customColOpt.value = '__custom__';
      customColOpt.textContent = '🔗 Custom Page URL…';
      colSelect.appendChild(customColOpt);

      const pageSelect = document.createElement('select');
      pageSelect.className = 'submission-select assoc-page-select';
      pageSelect.setAttribute('aria-label', 'Target Page');

      const removeBtn = document.createElement('button');
      removeBtn.type = 'button';
      removeBtn.className = 'assoc-remove-btn';
      removeBtn.title = 'Remove page association';
      removeBtn.setAttribute('aria-label', 'Remove page association');
      removeBtn.textContent = '✕';

      const customWrap = document.createElement('div');
      customWrap.className = 'assoc-custom-wrap';
      customWrap.style.display = 'none';

      const customInput = document.createElement('input');
      customInput.type = 'text';
      customInput.className = 'submission-input assoc-custom-input';
      customInput.placeholder = 'Enter page URL or path — e.g., /routines/big_apple/';
      customWrap.appendChild(customInput);

      rowEl.appendChild(colSelect);
      rowEl.appendChild(pageSelect);
      rowEl.appendChild(removeBtn);
      rowEl.appendChild(customWrap);
      assocRowsContainer.appendChild(rowEl);

      const rowObj = { rowEl, colSelect, pageSelect, removeBtn, customWrap, customInput };
      assocRows.push(rowObj);

      function updateCustomVisibility() {
        const isCustom = colSelect.value === '__custom__' || pageSelect.value === '__custom__';
        customWrap.style.display = isCustom ? 'block' : 'none';
        pageSelect.style.display = colSelect.value === '__custom__' ? 'none' : '';
      }

      populatePageOptions(pageSelect, '', '');

      if (initialPageUrl) {
        const norm = normalizeLookupPath(initialPageUrl);
        const matchedPage = pageByNormPath.get(norm);
        if (matchedPage) {
          colSelect.value = matchedPage.c;
          populatePageOptions(pageSelect, matchedPage.c, matchedPage.u);
        } else {
          colSelect.value = '__custom__';
          customInput.value = initialPageUrl;
          updateCustomVisibility();
        }
      }

      colSelect.addEventListener('change', function() {
        if (this.value === '__custom__') {
          updateCustomVisibility();
        } else {
          const prevUrl = pageSelect.value;
          populatePageOptions(pageSelect, this.value, '');
          const stillExists = Array.from(pageSelect.options).some(o => o.value === prevUrl && prevUrl !== '');
          if (stillExists) pageSelect.value = prevUrl;
          updateCustomVisibility();
        }
        syncAssocState();
      });

      pageSelect.addEventListener('change', function() {
        if (this.value === '__custom__') {
          updateCustomVisibility();
        } else {
          const selOpt = this.options[this.selectedIndex];
          if (selOpt && selOpt.dataset.col && !colSelect.value) {
            colSelect.value = selOpt.dataset.col;
            populatePageOptions(pageSelect, selOpt.dataset.col, this.value);
          }
          updateCustomVisibility();
        }
        syncAssocState();
      });

      customInput.addEventListener('input', syncAssocState);

      removeBtn.addEventListener('click', function() {
        const idx = assocRows.indexOf(rowObj);
        if (idx !== -1 && assocRows.length > 1) {
          assocRows.splice(idx, 1);
          rowEl.remove();
          syncAssocState();
        }
      });

      syncAssocState();
      return rowObj;
    }

    if (btnAddAssocRow) {
      btnAddAssocRow.addEventListener('click', function() {
        createAssocRow('');
      });
    }

    // ---- 6D. Existing Clip Selector & Search Filter (Mode B / Edit Segments) ----
    const pageAssociationSection = document.getElementById('pageAssociationSection');
    const existingClipHint = document.getElementById('existingClipHint');
    const newClipSegmentsLaunchBar = document.getElementById('newClipSegmentsLaunchBar');
    const btnToggleNewClipSegments = document.getElementById('btnToggleNewClipSegments');

    function syncNewClipSegmentsLaunchBar() {
      const showLaunch = getCurrentMode() === 'new' && currentPlatform === 'youtube' && !!currentYoutubeId;
      if (newClipSegmentsLaunchBar) {
        newClipSegmentsLaunchBar.style.display = showLaunch ? 'flex' : 'none';
      }
      if (!showLaunch && getCurrentMode() === 'new' && window.LindySegmentEditor && window.LindySegmentEditor.isWorkspaceOpen()) {
        window.LindySegmentEditor.closeWorkspace();
        if (btnToggleNewClipSegments) btnToggleNewClipSegments.textContent = 'Tag Spotlights & Segments';
      }
    }

    if (btnToggleNewClipSegments) {
      btnToggleNewClipSegments.addEventListener('click', function() {
        if (!window.LindySegmentEditor) return;
        if (window.LindySegmentEditor.isWorkspaceOpen()) {
          window.LindySegmentEditor.closeWorkspace();
          btnToggleNewClipSegments.textContent = 'Tag Spotlights & Segments';
        } else if (currentYoutubeId) {
          if (ytPlayer && ytPlayerReady && typeof ytPlayer.pauseVideo === 'function') {
            try { ytPlayer.pauseVideo(); } catch (e) {}
          }
          window.LindySegmentEditor.loadNewYoutubeClip(
            currentYoutubeId,
            titleInput ? titleInput.value.trim() : '',
            clipTypeSelect ? clipTypeSelect.value : '',
            getResolvedEventName()
          );
          btnToggleNewClipSegments.textContent = '✕ Hide Segment Editor';
        }
      });
    }

    function syncEditSegmentsSelection() {
      if (getCurrentMode() !== 'edit-segments' || !window.LindySegmentEditor) return;
      const val = getResolvedExistingClip();
      const clipObj = val ? clipById.get(val.toLowerCase()) : null;
      if (clipObj && clipObj.yt) {
        window.LindySegmentEditor.loadExistingClip(clipObj);
      } else {
        window.LindySegmentEditor.closeWorkspace();
      }
    }

    function renderExistingClipOptions(filterText, preserveVal) {
      if (!existingClipSelect) return;
      const ytOnly = getCurrentMode() === 'edit-segments';
      const pool = ytOnly ? catalog.clips.filter(c => !!c.yt) : catalog.clips;
      const q = String(filterText || '').trim().toLowerCase();
      const currentVal = preserveVal !== undefined ? preserveVal : existingClipSelect.value;

      existingClipSelect.innerHTML = '';
      const defaultOpt = document.createElement('option');
      defaultOpt.value = '';
      defaultOpt.textContent = q
        ? `-- Matching ${ytOnly ? 'YouTube ' : ''}Clips (${pool.length} total) --`
        : `-- Select an Existing ${ytOnly ? 'YouTube ' : ''}Clip (${pool.length} in archive) --`;
      existingClipSelect.appendChild(defaultOpt);

      let matchCount = 0;
      let singleMatchId = '';
      pool.forEach(c => {
        if (q) {
          const hay = `${c.t || ''} ${c.id || ''} ${c.yt || ''} ${c.ig || ''}`.toLowerCase();
          if (!hay.includes(q)) return;
        }
        const opt = document.createElement('option');
        opt.value = c.id;
        const segBadge = Array.isArray(c.segments) && c.segments.length ? ` · ${c.segments.length} seg` : '';
        opt.textContent = `${c.t} (${c.id}${segBadge})`;
        existingClipSelect.appendChild(opt);
        matchCount++;
        singleMatchId = c.id;
      });

      if (!ytOnly) {
        const customOpt = document.createElement('option');
        customOpt.value = '__custom__';
        customOpt.textContent = 'Other / Enter clip ID manually…';
        existingClipSelect.appendChild(customOpt);
      }

      if (q) {
        defaultOpt.textContent = matchCount === 0
          ? `-- No matching ${ytOnly ? 'YouTube ' : ''}clips found --`
          : `-- Select from ${matchCount} matching clip${matchCount === 1 ? '' : 's'} --`;
      }

      if (currentVal && Array.from(existingClipSelect.options).some(o => o.value === currentVal)) {
        existingClipSelect.value = currentVal;
      } else if (q && matchCount === 1) {
        existingClipSelect.value = singleMatchId;
      }
      if (existingClipCustomWrap) {
        existingClipCustomWrap.style.display = (!ytOnly && existingClipSelect.value === '__custom__') ? 'block' : 'none';
      }
    }

    renderExistingClipOptions('', '');
    if (existingClipFilter) {
      existingClipFilter.addEventListener('input', function() {
        renderExistingClipOptions(this.value);
        syncEditSegmentsSelection();
      });
    }
    if (existingClipSelect) {
      existingClipSelect.addEventListener('change', function() {
        if (existingClipCustomWrap) {
          existingClipCustomWrap.style.display = (getCurrentMode() !== 'edit-segments' && this.value === '__custom__') ? 'block' : 'none';
        }
        this.classList.remove('has-error');
        const err = document.getElementById('err-existingClipName');
        if (err) err.style.display = 'none';
        syncEditSegmentsSelection();
      });
    }

    function switchToMode(modeVal) {
      const radio = document.querySelector(`input[name="clipMode"][value="${modeVal}"]`);
      if (radio) {
        radio.checked = true;
        radio.dispatchEvent(new Event('change'));
      }
    }

    // ---- 6E. Mode Toggle Handler ----
    document.querySelectorAll('input[name="clipMode"]').forEach(radio => {
      radio.addEventListener('change', function() {
        const mode = this.value;
        const isNew = mode === 'new';
        const isEditSegs = mode === 'edit-segments';
        const isLink = mode === 'link-existing';

        if (subSectionNew) subSectionNew.style.display = isNew ? 'block' : 'none';
        if (subSectionNewMeta) subSectionNewMeta.style.display = isNew ? 'block' : 'none';
        if (subSectionLink) subSectionLink.style.display = isNew ? 'none' : 'block';
        if (subSectionLinkNotes) subSectionLinkNotes.style.display = isLink ? 'block' : 'none';
        if (pageAssociationSection) pageAssociationSection.style.display = isEditSegs ? 'none' : 'block';
        if (targetStar) targetStar.style.display = isLink ? 'inline' : 'none';

        if (existingClipHint) {
          existingClipHint.textContent = isEditSegs
            ? 'Choose an existing YouTube clip to tag dancer spotlights, moves, or descriptions (manually or with Gemini).'
            : 'Choose a clip already in the Lindy Collection archive to link to a page below.';
        }
        if (targetHint) {
          targetHint.textContent = isNew
            ? 'Select a category and page to display this clip on (pre-selected when coming from a page), or leave blank for a standalone clip.'
            : 'Select the routine, solo jazz, aerial, or historical figure page where this existing clip should be added.';
        }
        assocRows.forEach(r => {
          const firstOpt = r.pageSelect.options[0];
          if (firstOpt && firstOpt.value === '') {
            firstOpt.textContent = isNew
              ? '-- Optional: Standalone Clip (No Page) --'
              : '-- Select Target Page --';
          }
        });

        renderExistingClipOptions(existingClipFilter ? existingClipFilter.value : '', existingClipSelect ? existingClipSelect.value : '');
        if (isEditSegs) {
          if (btnToggleNewClipSegments) btnToggleNewClipSegments.textContent = 'Tag Spotlights & Segments';
          syncEditSegmentsSelection();
        } else {
          if (window.LindySegmentEditor) window.LindySegmentEditor.closeWorkspace();
          if (btnToggleNewClipSegments) btnToggleNewClipSegments.textContent = 'Tag Spotlights & Segments';
          syncNewClipSegmentsLaunchBar();
        }
        hideAlert();
      });
    });

    // Event Custom Select Toggle & Manual Tracking
    if (clipEventSelect) {
      clipEventSelect.addEventListener('change', function() {
        markManualEdit(this, tagAutoEvent);
        if (clipEventCustomWrap) {
          clipEventCustomWrap.style.display = this.value === '__custom__' ? 'block' : 'none';
        }
      });
    }
    if (clipTypeSelect) {
      clipTypeSelect.addEventListener('change', function() {
        markManualEdit(this, tagAutoType);
      });
    }
    if (titleInput) {
      titleInput.addEventListener('input', function() {
        markManualEdit(this, tagAutoTitle);
        maybeRefreshAutoClipId(false);
      });
    }
    if (clipIdInput) {
      clipIdInput.addEventListener('input', function() {
        markManualEdit(this, tagAutoId);
        updateClipIdCollisionHint();
      });
    }
    if (startInput) {
      startInput.addEventListener('input', function() {
        markManualEdit(this, tagAutoStart);
        maybeRefreshAutoClipId(false);
      });
    }
    if (endInput) {
      endInput.addEventListener('input', function() {
        markManualEdit(this, tagAutoEnd);
      });
    }

    // ---- 6F. Embedded YouTube / Instagram Preview Player ----
    let ytPlayer = null;
    let ytPlayerReady = false;
    let ytApiRequested = false;
    let igEmbedScriptRequested = false;
    let pendingPlayerVideo = null;
    let previewRangeInterval = null;
    let previewStopAtSec = null;
    let fetchedAuthorName = '';
    let fetchedDurationSec = 0;

    function updateMetaInfoDisplay() {
      if (!ytMetaInfo) return;
      const parts = [];
      const curTitle = titleInput && titleInput.value.trim();
      if (curTitle) parts.push(`<strong>${escapeHtml(curTitle)}</strong>`);
      const subParts = [];
      if (currentPlatform === 'instagram') {
        const kindLabel = currentInstagramType === 'reel' ? 'Instagram Reel' : (currentInstagramType === 'tv' ? 'Instagram Video' : 'Instagram Post');
        subParts.push(kindLabel);
        if (fetchedAuthorName) subParts.push(`Creator: ${escapeHtml(fetchedAuthorName)}`);
        if (currentInstagramId) subParts.push(`Shortcode: <code>${escapeHtml(currentInstagramId)}</code>`);
      } else {
        if (fetchedAuthorName) subParts.push(`Channel: ${escapeHtml(fetchedAuthorName)}`);
        if (fetchedDurationSec > 0) subParts.push(`Duration: ${formatSecondsFriendly(fetchedDurationSec)}`);
        if (currentYoutubeId) subParts.push(`ID: <code>${escapeHtml(currentYoutubeId)}</code>`);
      }
      if (subParts.length) parts.push(`<span>${subParts.join(' · ')}</span>`);
      ytMetaInfo.innerHTML = parts.length ? parts.join('<br>') : 'Video preview ready.';
    }

    function setPlatformUiMode(platform) {
      const isIg = platform === 'instagram';
      if (ytPreviewPlayerWrap) ytPreviewPlayerWrap.style.display = isIg ? 'none' : '';
      if (igPreviewWrap) {
        igPreviewWrap.style.display = isIg ? 'block' : 'none';
        if (!isIg) igPreviewWrap.innerHTML = '';
      }
      if (ytTimeBtns) ytTimeBtns.style.display = isIg ? 'none' : '';
      if (ytTimestampFieldsRow) ytTimestampFieldsRow.style.display = isIg ? 'none' : '';
      if (ytTimeHint) {
        ytTimeHint.innerHTML = isIg
          ? 'Full Instagram Post/Reel will be embedded via official Instagram embed (timestamps apply to YouTube videos only).'
          : 'Play or scrub the video above and click <strong>Set Start</strong> / <strong>Set End</strong> to capture exact timestamps without typing.';
      }
    }

    function escapeHtml(str) {
      return String(str || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }

    function setPlayerButtonsEnabled(enabled) {
      [btnSetStart, btnSetEnd, btnInlineSetStart, btnInlineSetEnd, btnPreviewRange].forEach(b => {
        if (b) b.disabled = !enabled;
      });
    }

    function clearRangeMonitor() {
      if (previewRangeInterval) {
        clearInterval(previewRangeInterval);
        previewRangeInterval = null;
      }
      previewStopAtSec = null;
    }

    function applyFallbackDataFromPlayer() {
      if (currentPlatform !== 'youtube') return;
      if (!ytPlayer || typeof ytPlayer.getVideoData !== 'function') return;
      const data = ytPlayer.getVideoData() || {};
      if (data.author && !fetchedAuthorName) {
        fetchedAuthorName = data.author;
      }
      if (typeof ytPlayer.getDuration === 'function') {
        const dur = ytPlayer.getDuration();
        if (dur && dur > 0) fetchedDurationSec = dur;
      }
      if (data.title && titleInput && isEligibleForAutofill(titleInput) && !titleInput.value.trim()) {
        const cleaned = cleanYoutubeTitle(data.title);
        if (cleaned) {
          applyFetchedVideoTitle(cleaned, false);
          setYtStatus(`✓ Auto-filled from YouTube player${fetchedAuthorName ? ' · ' + fetchedAuthorName : ''}`, 'success');
        }
      }
      updateMetaInfoDisplay();
    }

    function initOrCuePlayer(videoId, startSec) {
      if (!ytPreviewCard) return;
      setPlatformUiMode('youtube');
      ytPreviewCard.style.display = 'block';
      pendingPlayerVideo = { videoId, startSec: startSec || 0 };

      if (ytPlayer && ytPlayerReady && typeof ytPlayer.cueVideoById === 'function') {
        clearRangeMonitor();
        ytPlayer.cueVideoById({ videoId, startSeconds: startSec || 0 });
        setTimeout(applyFallbackDataFromPlayer, 600);
        return;
      }

      if (window.YT && window.YT.Player && !ytPlayer) {
        createYtPlayerInstance(videoId, startSec || 0);
        return;
      }

      if (!ytApiRequested) {
        ytApiRequested = true;
        const prevReady = window.onYouTubeIframeAPIReady;
        window.onYouTubeIframeAPIReady = function() {
          if (typeof prevReady === 'function') prevReady();
          if (pendingPlayerVideo && !ytPlayer) {
            createYtPlayerInstance(pendingPlayerVideo.videoId, pendingPlayerVideo.startSec);
          }
        };
        const tag = document.createElement('script');
        tag.src = 'https://www.youtube.com/iframe_api';
        document.head.appendChild(tag);
      }
    }

    function initOrRenderInstagramPreview(instagramId, instagramType) {
      if (!ytPreviewCard || !igPreviewWrap) return;
      clearRangeMonitor();
      if (ytPlayer && ytPlayerReady && typeof ytPlayer.pauseVideo === 'function') {
        try { ytPlayer.pauseVideo(); } catch (e) {}
      }
      setPlayerButtonsEnabled(false);
      setPlatformUiMode('instagram');
      ytPreviewCard.style.display = 'block';

      const normType = instagramType || 'p';
      const permalink = `https://www.instagram.com/${encodeURIComponent(normType)}/${encodeURIComponent(instagramId)}/`;
      igPreviewWrap.innerHTML =
        `<blockquote class="instagram-media" data-instgrm-captioned data-instgrm-permalink="${escapeHtml(permalink)}?utm_source=ig_embed&amp;utm_campaign=loading" data-instgrm-version="14" style="background:#FFF; border:0; border-radius:6px; margin:0 auto; max-width:360px; min-width:240px; padding:0; width:100%;">` +
        `<div style="padding:18px; text-align:center;"><a href="${escapeHtml(permalink)}" target="_blank" rel="noopener noreferrer" style="color:#277cea; font-weight:600; text-decoration:none;">View on Instagram ↗</a></div>` +
        `</blockquote>`;

      if (window.instgrm && window.instgrm.Embeds && typeof window.instgrm.Embeds.process === 'function') {
        window.instgrm.Embeds.process();
      } else if (!igEmbedScriptRequested) {
        igEmbedScriptRequested = true;
        const script = document.createElement('script');
        script.async = true;
        script.src = 'https://www.instagram.com/embed.js';
        script.onload = function() {
          if (window.instgrm && window.instgrm.Embeds && typeof window.instgrm.Embeds.process === 'function') {
            window.instgrm.Embeds.process();
          }
        };
        document.body.appendChild(script);
      }
    }

    function createYtPlayerInstance(videoId, startSec) {
      ytPlayer = new window.YT.Player('ytPreviewPlayer', {
        videoId: videoId,
        playerVars: {
          playsinline: 1,
          rel: 0,
          modestbranding: 1,
          start: startSec || 0
        },
        events: {
          onReady: function() {
            ytPlayerReady = true;
            setPlayerButtonsEnabled(true);
            applyFallbackDataFromPlayer();
          },
          onStateChange: function(ev) {
            applyFallbackDataFromPlayer();
            if (window.YT && ev.data === window.YT.PlayerState.PLAYING && previewStopAtSec !== null) {
              if (previewRangeInterval) clearInterval(previewRangeInterval);
              previewRangeInterval = setInterval(function() {
                if (ytPlayer && typeof ytPlayer.getCurrentTime === 'function') {
                  if (ytPlayer.getCurrentTime() >= previewStopAtSec) {
                    ytPlayer.pauseVideo();
                    clearRangeMonitor();
                  }
                }
              }, 200);
            } else if (window.YT && ev.data !== window.YT.PlayerState.PLAYING && previewRangeInterval) {
              clearInterval(previewRangeInterval);
              previewRangeInterval = null;
            }
          }
        }
      });
    }

    function capturePlayerTimeInto(inputEl, badgeEl) {
      if (!ytPlayer || !ytPlayerReady || typeof ytPlayer.getCurrentTime !== 'function' || !inputEl) return;
      const cur = Math.max(0, Math.floor(ytPlayer.getCurrentTime() || 0));
      inputEl.value = formatSecondsFriendly(cur);
      markManualEdit(inputEl, badgeEl);
      inputEl.classList.remove('has-error');
      const err = document.getElementById('err-' + inputEl.id);
      if (err) err.style.display = 'none';
      if (inputEl === startInput) maybeRefreshAutoClipId(false);
    }

    if (btnSetStart) btnSetStart.addEventListener('click', () => capturePlayerTimeInto(startInput, tagAutoStart));
    if (btnInlineSetStart) btnInlineSetStart.addEventListener('click', () => capturePlayerTimeInto(startInput, tagAutoStart));
    if (btnSetEnd) btnSetEnd.addEventListener('click', () => capturePlayerTimeInto(endInput, tagAutoEnd));
    if (btnInlineSetEnd) btnInlineSetEnd.addEventListener('click', () => capturePlayerTimeInto(endInput, tagAutoEnd));

    if (btnPreviewRange) {
      btnPreviewRange.addEventListener('click', function() {
        if (!ytPlayer || !ytPlayerReady) return;
        const stRaw = startInput ? parseTimestampToken(startInput.value) : null;
        const etRaw = endInput ? parseTimestampToken(endInput.value) : null;
        const st = (!Number.isNaN(stRaw) && stRaw !== null) ? stRaw : 0;
        const et = (!Number.isNaN(etRaw) && etRaw !== null && etRaw > st) ? etRaw : null;
        clearRangeMonitor();
        previewStopAtSec = et;
        if (typeof ytPlayer.seekTo === 'function') ytPlayer.seekTo(st, true);
        if (typeof ytPlayer.playVideo === 'function') ytPlayer.playVideo();
      });
    }

    // ---- 6G. Fetch Media Metadata & Populate Fields ----
    let fetchReqCounter = 0;
    let lastProcessedSignature = '';

    function setYtStatus(text, state) {
      if (!ytFetchStatus) return;
      ytFetchStatus.className = 'yt-fetch-status' + (state ? ' yt-fetch-status--' + state : '');
      if (state === 'loading') {
        ytFetchStatus.innerHTML = `<span class="yt-spinner" aria-hidden="true"></span><span>${escapeHtml(text)}</span>`;
      } else {
        ytFetchStatus.textContent = text;
      }
    }

    function cleanYoutubeTitle(rawTitle) {
      let t = String(rawTitle || '').trim();
      if (t.endsWith(' - YouTube')) t = t.slice(0, -10).trim();
      return t;
    }

    function extractTitleFromInstagramCaption(rawCaption) {
      if (!rawCaption) return '';
      const lines = String(rawCaption)
        .split(/\r?\n/)
        .map(l => l.replace(/#[A-Za-z0-9_]+/g, '').trim())
        .filter(Boolean);
      if (!lines.length) return '';
      let firstLine = lines[0].replace(/\s+/g, ' ').trim();
      if (firstLine.length > 72) {
        const cut = firstLine.slice(0, 72);
        const lastSpace = cut.lastIndexOf(' ');
        firstLine = (lastSpace > 35 ? cut.slice(0, lastSpace) : cut).trim();
      }
      return /[A-Za-z0-9]{2,}/.test(firstLine) ? firstLine : '';
    }

    function renderExistingClipsForMedia(platform, mediaId) {
      if (!existingClipsNotice || !existingClipsList || !existingClipsHeading) return;
      const matches = (platform === 'instagram' ? clipsByInstagramId.get(mediaId) : clipsByYoutubeId.get(mediaId)) || [];
      if (!matches.length) {
        existingClipsNotice.style.display = 'none';
        existingClipsList.innerHTML = '';
        return;
      }

      const sourceLabel = platform === 'instagram' ? 'Instagram post/Reel' : 'YouTube video';
      existingClipsHeading.textContent = `ℹ️ This ${sourceLabel} already has ${matches.length} clip${matches.length === 1 ? '' : 's'} in the Lindy Collection archive:`;
      existingClipsList.innerHTML = '';

      matches.forEach(c => {
        const chip = document.createElement('span');
        chip.className = 'yt-existing-chip';

        const link = document.createElement('a');
        link.href = c.u;
        link.target = '_blank';
        link.rel = 'noopener';
        link.textContent = c.t || c.id;
        chip.appendChild(link);

        if (platform !== 'instagram' && (c.st !== undefined || c.et !== undefined)) {
          const timeSpan = document.createElement('span');
          timeSpan.className = 'yt-existing-chip-time';
          const stFmt = c.st !== undefined && c.st !== '' ? formatSecondsFriendly(c.st) : '0:00';
          const etFmt = c.et !== undefined && c.et !== '' ? formatSecondsFriendly(c.et) : 'End';
          timeSpan.textContent = `(${stFmt}–${etFmt})`;
          chip.appendChild(timeSpan);
        }

        if (platform !== 'instagram') {
          const tagSegBtn = document.createElement('button');
          tagSegBtn.type = 'button';
          tagSegBtn.className = 'yt-existing-link-btn';
          tagSegBtn.textContent = 'Tag segments →';
          tagSegBtn.title = `Add or edit spotlights & move segments on ${c.id}`;
          tagSegBtn.addEventListener('click', function() {
            if (existingClipFilter) existingClipFilter.value = '';
            renderExistingClipOptions('', c.id);
            switchToMode('edit-segments');
          });
          chip.appendChild(tagSegBtn);
        }

        const linkExistingBtn = document.createElement('button');
        linkExistingBtn.type = 'button';
        linkExistingBtn.className = 'yt-existing-link-btn';
        linkExistingBtn.textContent = 'Link to page →';
        linkExistingBtn.title = `Switch to "Link an Existing Clip" for ${c.id}`;
        linkExistingBtn.addEventListener('click', function() {
          renderExistingClipOptions('', c.id);
          if (existingClipFilter) existingClipFilter.value = '';
          switchToMode('link-existing');
        });
        chip.appendChild(linkExistingBtn);

        existingClipsList.appendChild(chip);
      });

      existingClipsNotice.style.display = 'block';
    }

    function applyFetchedVideoTitle(cleanedTitle, forceReset) {
      if (!cleanedTitle) return;
      if (titleInput && (forceReset || isEligibleForAutofill(titleInput))) {
        setAutofilledValue(titleInput, cleanedTitle, tagAutoTitle);
      }
      maybeRefreshAutoClipId(forceReset);

      if (clipTypeSelect && (forceReset || isEligibleForAutofill(clipTypeSelect))) {
        const inferredType = inferClipTypeFromTitle(cleanedTitle);
        if (inferredType) setAutofilledValue(clipTypeSelect, inferredType, tagAutoType);
        else if (forceReset) setAutofilledValue(clipTypeSelect, '', tagAutoType);
      }

      if (clipEventSelect && (forceReset || isEligibleForAutofill(clipEventSelect))) {
        const existingMatches = (currentPlatform === 'instagram'
          ? clipsByInstagramId.get(currentInstagramId)
          : clipsByYoutubeId.get(currentYoutubeId)) || [];
        const archiveEvent = (existingMatches.find(c => c.ev) || {}).ev || '';
        const inferredEvent = archiveEvent || inferEventFromTitle(cleanedTitle);
        if (inferredEvent && Array.from(clipEventSelect.options).some(o => o.value === inferredEvent)) {
          setAutofilledValue(clipEventSelect, inferredEvent, tagAutoEvent);
          if (clipEventCustomWrap) clipEventCustomWrap.style.display = 'none';
        } else if (forceReset) {
          setAutofilledValue(clipEventSelect, '', tagAutoEvent);
        }
      }
    }

    async function fetchYoutubeOembed(videoId) {
      const watchUrl = `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`;
      const endpoints = [
        `https://www.youtube.com/oembed?url=${encodeURIComponent(watchUrl)}&format=json`,
        `https://noembed.com/embed?url=${encodeURIComponent(watchUrl)}`
      ];
      for (const ep of endpoints) {
        try {
          const resp = await fetch(ep, { method: 'GET', mode: 'cors' });
          if (!resp.ok) continue;
          const data = await resp.json();
          if (data && data.title && !data.error) {
            return {
              title: cleanYoutubeTitle(data.title),
              author: String(data.author_name || '').trim()
            };
          }
        } catch (err) {
          // Try next endpoint or fall back to IFrame API
        }
      }
      return null;
    }

    async function fetchInstagramOembed(instagramId, instagramType) {
      const normType = instagramType || 'p';
      const postUrl = `https://www.instagram.com/${encodeURIComponent(normType)}/${encodeURIComponent(instagramId)}/`;
      const endpoints = [
        `https://graph.facebook.com/v25.0/instagram_oembed?url=${encodeURIComponent(postUrl)}&omitscript=true`,
        `https://noembed.com/embed?url=${encodeURIComponent(postUrl)}`
      ];
      for (const ep of endpoints) {
        try {
          const resp = await fetch(ep, { method: 'GET', mode: 'cors' });
          if (!resp.ok) continue;
          const data = await resp.json();
          if (data && !data.error) {
            const titleCandidate = extractTitleFromInstagramCaption(data.title || '');
            const authorCandidate = String(data.author_name || '').trim();
            if (titleCandidate || authorCandidate) {
              return { title: titleCandidate, author: authorCandidate };
            }
          }
        } catch (err) {
          // Best-effort tokenless oEmbed; fall back gracefully to manual title entry
        }
      }
      return null;
    }

    async function handleMediaUrlChange(forceReset) {
      if (!ytInput) return;
      const raw = ytInput.value.trim();
      if (!raw) {
        currentPlatform = '';
        currentYoutubeId = '';
        currentInstagramId = '';
        currentInstagramType = 'p';
        currentUploadDate = '';
        lastProcessedSignature = '';
        if (btnRefetchYt) btnRefetchYt.style.display = 'none';
        if (ytPreviewCard) ytPreviewCard.style.display = 'none';
        setPlatformUiMode('youtube');
        syncNewClipSegmentsLaunchBar();
        setYtStatus('Paste a YouTube or Instagram link to preview the clip and fill metadata.', '');
        return;
      }

      const parsed = parseMediaInput(raw);
      if (parsed.unsupportedReason) {
        setYtStatus(parsed.unsupportedReason, 'warn');
        return;
      }
      if (!parsed.platform) {
        setYtStatus('Enter a valid YouTube URL/ID (youtube.com/watch?v=…, youtu.be/…, shorts/…) or public Instagram URL (instagram.com/reel/… or /p/…).', 'warn');
        return;
      }

      if (parsed.platform === 'instagram') {
        const { instagramId, instagramType, authorHint } = parsed;
        const signature = `ig|${instagramType}|${instagramId}`;
        if (!forceReset && signature === lastProcessedSignature) return;
        lastProcessedSignature = signature;

        currentPlatform = 'instagram';
        currentYoutubeId = '';
        currentInstagramId = instagramId;
        currentInstagramType = instagramType || 'p';
        syncNewClipSegmentsLaunchBar();
        if (btnRefetchYt) btnRefetchYt.style.display = 'inline-block';

        ytInput.classList.remove('has-error');
        const errYt = document.getElementById('err-clipYoutubeUrl');
        if (errYt) errYt.style.display = 'none';

        // Clear any auto-filled timestamps since Instagram embeds do not support start/end seeking
        if (startInput && isEligibleForAutofill(startInput)) setAutofilledValue(startInput, '', tagAutoStart);
        if (endInput && isEligibleForAutofill(endInput)) setAutofilledValue(endInput, '', tagAutoEnd);

        const archiveClips = clipsByInstagramId.get(instagramId) || [];
        renderExistingClipsForMedia('instagram', instagramId);
        const clipWithUploadDate = archiveClips.find(c => c.ud);
        currentUploadDate = clipWithUploadDate ? clipWithUploadDate.ud : '';
        const clipWithEvent = archiveClips.find(c => c.ev);
        if (clipWithEvent && clipEventSelect && (forceReset || isEligibleForAutofill(clipEventSelect))) {
          if (Array.from(clipEventSelect.options).some(o => o.value === clipWithEvent.ev)) {
            setAutofilledValue(clipEventSelect, clipWithEvent.ev, tagAutoEvent);
          }
        }

        fetchedAuthorName = authorHint ? ('@' + authorHint) : '';
        fetchedDurationSec = 0;
        initOrRenderInstagramPreview(instagramId, currentInstagramType);

        const reqId = ++fetchReqCounter;
        setYtStatus('Loading Instagram preview…', 'loading');

        const meta = await fetchInstagramOembed(instagramId, currentInstagramType);
        if (reqId !== fetchReqCounter) return;

        if (meta && meta.author && !fetchedAuthorName) {
          fetchedAuthorName = meta.author.startsWith('@') ? meta.author : ('@' + meta.author);
        }

        if (meta && meta.title) {
          applyFetchedVideoTitle(meta.title, forceReset);
          updateMetaInfoDisplay();
          setYtStatus(`✓ Instagram preview loaded & title suggested${fetchedAuthorName ? ' · ' + fetchedAuthorName : ''} — verify title below.`, 'success');
        } else if (archiveClips.length > 0 && archiveClips[0].t) {
          applyFetchedVideoTitle(archiveClips[0].t, forceReset);
          updateMetaInfoDisplay();
          setYtStatus('✓ Auto-filled from existing archive metadata for this Instagram clip.', 'success');
        } else {
          if (forceReset && titleInput && isEligibleForAutofill(titleInput)) {
            setAutofilledValue(titleInput, '', tagAutoTitle);
            maybeRefreshAutoClipId(true);
          }
          updateMetaInfoDisplay();
          setYtStatus(`✓ Instagram preview loaded${fetchedAuthorName ? ' (' + fetchedAuthorName + ')' : ''} — please enter a descriptive Clip Title below.`, 'success');
        }
        return;
      }

      const { videoId, startSec, endSec } = parsed;
      const signature = `yt|${videoId}|${startSec || ''}|${endSec || ''}`;
      if (!forceReset && signature === lastProcessedSignature) return;
      lastProcessedSignature = signature;

      const isNewVideo = videoId !== currentYoutubeId || currentPlatform !== 'youtube';
      currentPlatform = 'youtube';
      currentYoutubeId = videoId;
      currentInstagramId = '';
      currentInstagramType = 'p';
      if (isNewVideo && getCurrentMode() === 'new' && window.LindySegmentEditor && window.LindySegmentEditor.isWorkspaceOpen()) {
        window.LindySegmentEditor.closeWorkspace();
        if (btnToggleNewClipSegments) btnToggleNewClipSegments.textContent = 'Tag Spotlights & Segments';
      }
      syncNewClipSegmentsLaunchBar();
      if (btnRefetchYt) btnRefetchYt.style.display = 'inline-block';

      ytInput.classList.remove('has-error');
      const errYt = document.getElementById('err-clipYoutubeUrl');
      if (errYt) errYt.style.display = 'none';

      // 1. Auto-fill Start / End timestamps from URL params
      if (startSec !== null && startInput && (forceReset || isNewVideo && isEligibleForAutofill(startInput) || isEligibleForAutofill(startInput))) {
        setAutofilledValue(startInput, formatSecondsFriendly(startSec), tagAutoStart);
      } else if (forceReset && startInput && isEligibleForAutofill(startInput)) {
        setAutofilledValue(startInput, '', tagAutoStart);
      }

      if (endSec !== null && endInput && (forceReset || isEligibleForAutofill(endInput))) {
        setAutofilledValue(endInput, formatSecondsFriendly(endSec), tagAutoEnd);
      } else if (forceReset && endInput && isEligibleForAutofill(endInput)) {
        setAutofilledValue(endInput, '', tagAutoEnd);
      }

      // 2. Check existing archive clips for this YouTube video (upload_date, event, duplicates)
      const archiveClips = clipsByYoutubeId.get(videoId) || [];
      renderExistingClipsForMedia('youtube', videoId);
      const clipWithUploadDate = archiveClips.find(c => c.ud);
      currentUploadDate = clipWithUploadDate ? clipWithUploadDate.ud : '';
      const clipWithEvent = archiveClips.find(c => c.ev);
      if (clipWithEvent && clipEventSelect && (forceReset || isEligibleForAutofill(clipEventSelect))) {
        if (Array.from(clipEventSelect.options).some(o => o.value === clipWithEvent.ev)) {
          setAutofilledValue(clipEventSelect, clipWithEvent.ev, tagAutoEvent);
        }
      }

      // 3. Cue Embedded YouTube Player Preview
      fetchedAuthorName = '';
      fetchedDurationSec = 0;
      initOrCuePlayer(videoId, startSec || 0);

      // 4. Fetch YouTube oEmbed Metadata
      const reqId = ++fetchReqCounter;
      setYtStatus('Fetching video details from YouTube…', 'loading');

      const meta = await fetchYoutubeOembed(videoId);
      if (reqId !== fetchReqCounter) return;

      if (meta && meta.title) {
        fetchedAuthorName = meta.author || fetchedAuthorName;
        applyFetchedVideoTitle(meta.title, forceReset);
        updateMetaInfoDisplay();
        setYtStatus(`✓ Auto-filled from YouTube${fetchedAuthorName ? ' · ' + fetchedAuthorName : ''}`, 'success');
      } else if (archiveClips.length > 0 && archiveClips[0].t) {
        applyFetchedVideoTitle(archiveClips[0].t, forceReset);
        updateMetaInfoDisplay();
        setYtStatus('✓ Auto-filled from existing archive metadata for this video.', 'success');
      } else {
        updateMetaInfoDisplay();
        setYtStatus('Preview loaded. Could not reach YouTube oEmbed — enter or verify the title below.', 'warn');
      }
    }

    let ytDebounceTimer = null;
    if (ytInput) {
      ytInput.addEventListener('paste', function() {
        if (ytDebounceTimer) clearTimeout(ytDebounceTimer);
        ytDebounceTimer = setTimeout(() => handleMediaUrlChange(false), 120);
      });
      ytInput.addEventListener('input', function() {
        if (ytDebounceTimer) clearTimeout(ytDebounceTimer);
        ytDebounceTimer = setTimeout(() => handleMediaUrlChange(false), 380);
      });
      ytInput.addEventListener('change', function() {
        if (ytDebounceTimer) clearTimeout(ytDebounceTimer);
        handleMediaUrlChange(false);
      });
    }
    if (btnRefetchYt) {
      btnRefetchYt.addEventListener('click', function() {
        handleMediaUrlChange(true);
      });
    }

    // ---- 6H. Initial Pre-fill from Query Params (?clip=, ?mode=, ?page=, ?url=, ?youtube=, ?instagram=) or Referrer ----
    let initializedClipPrefill = false;
    function initClipPrefill() {
      if (initializedClipPrefill) return;
      initializedClipPrefill = true;

      const params = new URLSearchParams(window.location.search);
      const clipParam = (params.get('clip') || '').trim();
      const directClip = clipParam ? (clipById.get(clipParam.toLowerCase()) || null) : null;

      let rawPage = params.get('page') || params.get('targetPage') || params.get('target_page') || params.get('ref') || '';
      if (!rawPage && !directClip && document.referrer) {
        try {
          const ref = new URL(document.referrer);
          if (ref.origin === window.location.origin && !ref.pathname.includes('/suggest-')) {
            rawPage = ref.searchParams.get('page') || ref.pathname;
          }
        } catch (e) {}
      }

      const rawMediaParam = params.get('url') || params.get('youtube') || params.get('instagram') || params.get('v') || '';
      let initialAssocUrl = '';

      if (directClip) {
        renderExistingClipOptions('', directClip.id);
      }

      if (rawPage) {
        const decodedPage = decodeURIComponent(rawPage).trim();
        const norm = normalizeLookupPath(decodedPage);
        const refClip = clipByNormPath.get(norm) || (norm.startsWith('clips/') ? clipById.get(norm.slice(6)) : null);
        const refPage = pageByNormPath.get(norm);

        if (refClip) {
          // User clicked "Suggest a Clip" while viewing an existing clip page
          renderExistingClipOptions('', refClip.id);
          if (refClipBanner) {
            refClipBanner.innerHTML = '';
            const icon = document.createElement('span');
            icon.textContent = '🎬';
            const textWrap = document.createElement('span');
            textWrap.appendChild(document.createTextNode(`Came from clip "${refClip.t}": `));

            if (refClip.yt) {
              const btnTagSegs = document.createElement('button');
              btnTagSegs.type = 'button';
              btnTagSegs.className = 'inline-action-btn';
              btnTagSegs.style.marginRight = '6px';
              btnTagSegs.textContent = 'Tag segments on this clip';
              btnTagSegs.addEventListener('click', () => {
                renderExistingClipOptions('', refClip.id);
                switchToMode('edit-segments');
              });
              textWrap.appendChild(btnTagSegs);
            }

            const btnLinkThis = document.createElement('button');
            btnLinkThis.type = 'button';
            btnLinkThis.className = 'inline-action-btn';
            btnLinkThis.style.marginRight = '6px';
            btnLinkThis.textContent = 'Link this clip to a page';
            btnLinkThis.addEventListener('click', () => {
              renderExistingClipOptions('', refClip.id);
              switchToMode('link-existing');
            });
            textWrap.appendChild(btnLinkThis);

            if (refClip.yt) {
              const btnSameVid = document.createElement('button');
              btnSameVid.type = 'button';
              btnSameVid.className = 'inline-action-btn';
              btnSameVid.textContent = 'Add another clip from same YouTube video';
              btnSameVid.addEventListener('click', () => {
                switchToMode('new');
                if (ytInput) {
                  ytInput.value = `https://www.youtube.com/watch?v=${refClip.yt}`;
                  handleMediaUrlChange(true);
                }
              });
              textWrap.appendChild(btnSameVid);
            }

            refClipBanner.appendChild(icon);
            refClipBanner.appendChild(textWrap);
            refClipBanner.style.display = 'flex';
          }
        } else if (refPage && refPage.c === 'events' && refPage.eid) {
          // Came from an Event page: pre-select Event dropdown in New Clip mode
          if (clipEventSelect && Array.from(clipEventSelect.options).some(o => o.value === refPage.eid)) {
            setAutofilledValue(clipEventSelect, refPage.eid, tagAutoEvent);
          }
          const switchLink = document.getElementById('linkSwitchToChange');
          if (switchLink) {
            const base = switchLink.getAttribute('href').split('?')[0];
            switchLink.setAttribute('href', base + '?page=' + encodeURIComponent(refPage.u));
          }
        } else if (norm && norm !== '' && norm !== 'index') {
          initialAssocUrl = decodedPage;
        }
      }

      createAssocRow(initialAssocUrl);

      const modeParam = params.get('mode');
      if (modeParam === 'edit-segments') {
        if (directClip) {
          renderExistingClipOptions('', directClip.id);
        }
        switchToMode('edit-segments');
      } else if (modeParam === 'link-existing') {
        if (directClip) {
          renderExistingClipOptions('', directClip.id);
        }
        switchToMode('link-existing');
      }

      if (rawMediaParam && ytInput && !ytInput.value.trim()) {
        ytInput.value = rawMediaParam.trim();
        handleMediaUrlChange(false);
      } else if (ytInput && ytInput.value.trim()) {
        handleMediaUrlChange(false);
      }
    }

    initClipPrefill();
  } else {
    // -------------------------------------------------------------------------
    // 7. Page Content Suggestion Form (/suggest-changes/) Target Page Prefill
    // -------------------------------------------------------------------------
    function prefillChangeTargetPage() {
      const params = new URLSearchParams(window.location.search);
      let page = params.get('page') || params.get('targetPage') || params.get('target_page') || params.get('ref');
      if (!page && document.referrer) {
        try {
          const ref = new URL(document.referrer);
          if (ref.origin === window.location.origin) {
            page = ref.searchParams.get('page') || (!ref.pathname.includes('/suggest-') ? ref.pathname : '');
          }
        } catch (e) {}
      }
      if (page) {
        const decoded = decodeURIComponent(page).trim();
        const targetInput = document.getElementById('targetPage');
        if (targetInput && !targetInput.value.trim()) {
          targetInput.value = decoded;
          targetInput.classList.remove('has-error');
          const err = document.getElementById('err-targetPage');
          if (err) err.style.display = 'none';
        }
        const switchLink = document.getElementById('linkSwitchToClip') || document.getElementById('linkSwitchToChange');
        if (switchLink) {
          const base = switchLink.getAttribute('href').split('?')[0];
          switchLink.setAttribute('href', base + '?page=' + encodeURIComponent(decoded));
        }
      }
    }
    prefillChangeTargetPage();
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', prefillChangeTargetPage);
    }
  }

  // ---------------------------------------------------------------------------
  // 8. Validation
  // ---------------------------------------------------------------------------
  function getResolvedExistingClip() {
    const sel = document.getElementById('existingClipSelect');
    const custom = document.getElementById('existingClipName');
    if (sel && sel.value && sel.value !== '__custom__') return sel.value.trim();
    return custom ? custom.value.trim() : '';
  }

  function getResolvedEventName() {
    const sel = document.getElementById('clipEventSelect');
    const custom = document.getElementById('clipEvent');
    if (sel) {
      if (sel.value === '__custom__') return custom ? custom.value.trim() : '';
      return sel.value.trim();
    }
    return custom ? custom.value.trim() : '';
  }

  function validate() {
    let valid = true;
    let fieldFailed = false;
    let customAlertMessage = '';
    form.querySelectorAll('.submission-input, .submission-textarea, .submission-select').forEach(el => el.classList.remove('has-error'));
    form.querySelectorAll('.field-error-msg').forEach(el => el.style.display = 'none');

    function failField(el, errId, customMsg) {
      if (el) el.classList.add('has-error');
      const err = document.getElementById(errId);
      if (err) {
        if (customMsg) err.textContent = customMsg;
        err.style.display = 'block';
      }
      fieldFailed = true;
      valid = false;
    }

    function checkRequired(id) {
      const el = document.getElementById(id);
      if (el && !el.value.trim()) failField(el, 'err-' + id);
    }

    checkRequired('contributorName');

    if (!isClip) {
      checkRequired('targetPage');
      checkRequired('summary');
      checkRequired('markdownContent');
    } else {
      const mode = (document.querySelector('input[name="clipMode"]:checked') || {}).value || 'new';
      if (mode === 'new') {
        const ytEl = document.getElementById('clipYoutubeUrl');
        const parsedMedia = parseMediaInput(ytEl ? ytEl.value : '');
        if (parsedMedia.unsupportedReason) {
          failField(ytEl, 'err-clipYoutubeUrl', parsedMedia.unsupportedReason);
        } else if (!parsedMedia.platform) {
          failField(ytEl, 'err-clipYoutubeUrl', 'Please provide a valid YouTube URL/ID or public Instagram Post/Reel URL.');
        }

        const cidEl = document.getElementById('clipId');
        const cidVal = cidEl ? cidEl.value.trim() : '';
        if (!cidVal || !/^[a-z0-9_]+$/i.test(cidVal)) {
          failField(cidEl, 'err-clipId', 'Please enter a valid clip identifier using letters, numbers, and underscores.');
        } else if (existingClipIdsSet.has(cidVal.toLowerCase())) {
          failField(cidEl, 'err-clipId', `Clip ID "${cidVal.toLowerCase()}" already exists in the archive. Pick a unique ID or switch to "Link an Existing Clip".`);
        }

        checkRequired('clipTitle');

        if (parsedMedia.platform !== 'instagram') {
          const stEl = document.getElementById('clipStartTime');
          const etEl = document.getElementById('clipEndTime');
          const stSec = stEl && stEl.value.trim() ? parseTimestampToken(stEl.value) : null;
          const etSec = etEl && etEl.value.trim() ? parseTimestampToken(etEl.value) : null;

          if (stSec !== null && Number.isNaN(stSec)) {
            failField(stEl, 'err-clipStartTime', 'Invalid start time. Use seconds (e.g. 90) or mm:ss (e.g. 1:30).');
          }
          if (etSec !== null && Number.isNaN(etSec)) {
            failField(etEl, 'err-clipEndTime', 'Invalid end time. Use seconds (e.g. 120) or mm:ss (e.g. 2:00).');
          } else if (stSec !== null && etSec !== null && !Number.isNaN(stSec) && etSec <= stSec) {
            failField(etEl, 'err-clipEndTime', 'End Time must be greater than Start Time.');
          }

          if (parsedMedia.platform === 'youtube' && window.LindySegmentEditor && window.LindySegmentEditor.isWorkspaceOpen()) {
            const segCheck = window.LindySegmentEditor.validateBeforeSubmit(false);
            if (!segCheck.ok) {
              customAlertMessage = segCheck.message;
              valid = false;
            }
          }
        }
      } else if (mode === 'edit-segments') {
        const existingVal = getResolvedExistingClip();
        const clipObj = existingVal ? clipById.get(existingVal.toLowerCase()) : null;
        if (!existingVal || !clipObj || !clipObj.yt) {
          const sel = document.getElementById('existingClipSelect');
          failField(sel, 'err-existingClipName', 'Please select an existing YouTube clip to tag segments.');
        } else if (window.LindySegmentEditor) {
          const segCheck = window.LindySegmentEditor.validateBeforeSubmit(true);
          if (!segCheck.ok) {
            customAlertMessage = segCheck.message;
            valid = false;
          }
        }
      } else {
        const existingVal = getResolvedExistingClip();
        if (!existingVal) {
          const sel = document.getElementById('existingClipSelect');
          const targetEl = sel && sel.value === '__custom__' ? document.getElementById('existingClipName') : sel;
          failField(targetEl, 'err-existingClipName');
        }
        const targetUrls = getSelectedTargetUrls();
        if (!targetUrls.length) {
          const primaryPageSel = document.getElementById('assocPagePrimary');
          failField(primaryPageSel, 'err-targetPage');
        }
      }
    }

    if (ccLicense && !ccLicense.checked) {
      if (licenseWarning) licenseWarning.style.display = 'block';
      valid = false;
    }

    if (!valid) {
      let alertMsg = 'Please check the highlighted fields above and accept the CC-BY-NC-SA 4.0 license agreement.';
      if (customAlertMessage && fieldFailed) {
        alertMsg = customAlertMessage + '\n\nAlso check the highlighted required fields above.';
      } else if (customAlertMessage) {
        alertMsg = customAlertMessage;
      }
      showAlert(alertMsg, 'warning');
    } else {
      hideAlert();
    }
    return valid;
  }

  // ---------------------------------------------------------------------------
  // 9. Format Submission Data & Delimited Payload
  // ---------------------------------------------------------------------------
  function formatSubmission() {
    const ts = new Date().toISOString();
    const contributor = (document.getElementById('contributorName') || {}).value?.trim() || '';
    if (contributor) {
      try { window.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, contributor); } catch (e) {}
    }

    let metaLines = [], content = '', summary = '', labels = '', segmentsJsonStr = '';

    if (!isClip) {
      const targetPage = (document.getElementById('targetPage') || {}).value?.trim() || '';
      summary = (document.getElementById('summary') || {}).value?.trim() || '';
      content = (document.getElementById('markdownContent') || {}).value?.trim() || '';
      labels = 'content-suggestion,page-content';
      metaLines = [
        'Submission-Type: page-content',
        'Contributor-Name: ' + contributor,
        'Target-Page: ' + targetPage,
        'Summary: ' + summary
      ];
    } else {
      const mode = (document.querySelector('input[name="clipMode"]:checked') || {}).value || 'new';
      const targetUrls = getSelectedTargetUrls();
      const targetPageJoined = targetUrls.join(', ');

      if (mode === 'new') {
        const rawMedia = (document.getElementById('clipYoutubeUrl') || {}).value?.trim() || '';
        const parsedMedia = parseMediaInput(rawMedia);
        const cid = (document.getElementById('clipId') || {}).value?.trim().toLowerCase().replace(/[^a-z0-9_]/g, '_') || '';
        const title = (document.getElementById('clipTitle') || {}).value?.trim() || '';
        const clipType = (document.getElementById('clipType') || {}).value || '';
        const rawStart = (document.getElementById('clipStartTime') || {}).value?.trim() || '';
        const rawEnd = (document.getElementById('clipEndTime') || {}).value?.trim() || '';
        const startSec = rawStart ? parseTimestampToken(rawStart) : null;
        const endSec = rawEnd ? parseTimestampToken(rawEnd) : null;
        const startFormatted = (startSec !== null && !Number.isNaN(startSec)) ? String(startSec) : rawStart;
        const endFormatted = (endSec !== null && !Number.isNaN(endSec)) ? String(endSec) : rawEnd;
        const eventName = getResolvedEventName();
        const notes = (document.getElementById('clipNotes') || {}).value?.trim() || '';

        summary = `New Clip: ${title} (${cid})`;
        labels = 'content-suggestion,new-clip';
        metaLines = [
          'Submission-Type: clip',
          'Clip-Mode: new',
          'Contributor-Name: ' + contributor,
          'Clip-ID: ' + cid
        ];
        if (parsedMedia.platform === 'instagram') {
          metaLines.push('Instagram-ID: ' + parsedMedia.instagramId);
          metaLines.push('Instagram-Type: ' + (parsedMedia.instagramType || 'p'));
        } else {
          const ytId = parsedMedia.videoId || rawMedia;
          metaLines.push('YouTube-ID: ' + ytId);
        }
        metaLines.push(
          'Title: ' + title,
          'Target-Page: ' + (targetPageJoined || 'None'),
          'Summary: ' + summary
        );
        if (clipType) metaLines.push('Clip-Type: ' + clipType);
        if (parsedMedia.platform !== 'instagram') {
          if (startFormatted) metaLines.push('Start-Time: ' + startFormatted);
          if (endFormatted) metaLines.push('End-Time: ' + endFormatted);
        }
        if (eventName) metaLines.push('Event: ' + eventName);
        if (currentUploadDate) metaLines.push('Upload-Date: ' + currentUploadDate);
        content = notes || 'No additional clip description provided.';

        if (parsedMedia.platform === 'youtube' && window.LindySegmentEditor && window.LindySegmentEditor.isWorkspaceOpen() && window.LindySegmentEditor.hasApprovedChanges()) {
          segmentsJsonStr = JSON.stringify(window.LindySegmentEditor.buildSegmentsPayload());
        }
      } else if (mode === 'edit-segments') {
        const existing = getResolvedExistingClip();
        const clipObj = existing ? clipById.get(existing.toLowerCase()) : null;
        const clipTitleDisp = (clipObj && clipObj.t) ? clipObj.t : existing;
        summary = `Update segments for ${clipTitleDisp} (${existing})`;
        labels = 'content-suggestion,clip-segments';
        metaLines = [
          'Submission-Type: clip',
          'Clip-Mode: edit-segments',
          'Contributor-Name: ' + contributor,
          'Existing-Clip: ' + existing
        ];
        if (clipObj && clipObj.yt) {
          metaLines.push('YouTube-ID: ' + clipObj.yt);
        }
        metaLines.push('Summary: ' + summary);
        content = 'Verified YouTube clip segment and spotlight updates.';
        if (window.LindySegmentEditor) {
          segmentsJsonStr = JSON.stringify(window.LindySegmentEditor.buildSegmentsPayload());
        }
      } else {
        const existing = getResolvedExistingClip();
        const notes = (document.getElementById('linkNotes') || {}).value?.trim() || '';
        summary = `Link Clip ${existing} to ${targetPageJoined}`;
        labels = 'content-suggestion,link-clip';
        metaLines = [
          'Submission-Type: clip',
          'Clip-Mode: link-existing',
          'Contributor-Name: ' + contributor,
          'Existing-Clip: ' + existing,
          'Target-Page: ' + targetPageJoined,
          'Summary: ' + summary
        ];
        content = notes || 'Propose associating this existing clip with the specified page.';
      }
    }

    const payloadLines = [
      "Please send this message as-is. Do not alter the section markers below.",
      "",
      "---LICENSE AGREEMENT---",
      "I hereby license my submission under the Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC-BY-NC-SA 4.0) license and confirm I have the legal right to submit this content.",
      "License-Identifier: CC-BY-NC-SA-4.0",
      "Agreed: YES",
      "Timestamp: " + ts,
      "",
      "---METADATA---",
      metaLines.join("\n"),
      "",
      "---SUGGESTED CONTENT---",
      content
    ];
    if (segmentsJsonStr) {
      payloadLines.push("", "---SEGMENTS JSON---", segmentsJsonStr);
    }
    payloadLines.push("---END SUBMISSION---");
    const payload = payloadLines.join("\n");

    return { summary, payload, labels };
  }

  // ---------------------------------------------------------------------------
  // 10. Copy & Submission Action Handlers
  // ---------------------------------------------------------------------------
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text);
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
    return Promise.resolve();
  }

  function showManual(subject, payload) {
    const subEl = document.getElementById('manualSubject');
    const prevEl = document.getElementById('payloadPreview');
    const instEl = document.getElementById('manualInstructions');
    if (subEl) subEl.textContent = subject;
    if (prevEl) prevEl.textContent = payload;
    if (instEl) {
      instEl.style.display = 'block';
      instEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  function handleAction(callback) {
    return function(e) {
      e.preventDefault();
      if (!validate()) return;
      const data = formatSubmission();
      callback(data, `[Site Suggestion] ${data.summary}`);
    };
  }

  const btnEmail = document.getElementById('btnEmailClient');
  if (btnEmail) {
    btnEmail.onclick = handleAction(({ payload }, subject) => {
      const mailto = `mailto:${encodeURIComponent(siteEmail)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(payload)}`;
      if (mailto.length > 1950) {
        copyText(payload).then(() => {
          showAlert("Your submission exceeds email link limits (1,950 characters). The template has been copied to your clipboard!\n\nWhen your email app opens, paste (Ctrl+V / Cmd+V) into the message body.", "warning");
        });
        showManual(subject, payload);
        window.location.href = `mailto:${encodeURIComponent(siteEmail)}?subject=${encodeURIComponent(subject)}`;
      } else {
        window.location.href = mailto;
      }
    });
  }

  const btnGmail = document.getElementById('btnGmailWeb');
  if (btnGmail) {
    btnGmail.onclick = handleAction(({ payload }, subject) => {
      const gmailUrl = `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(siteEmail)}&su=${encodeURIComponent(subject)}&body=${encodeURIComponent(payload)}`;
      if (gmailUrl.length > 7500) {
        copyText(payload).then(() => {
          showAlert("Your submission payload exceeds browser URL limits. The full template has been copied to your clipboard!\n\nWhen Gmail opens, paste (Ctrl+V / Cmd+V) into the message body.", "warning");
        });
        showManual(subject, payload);
        window.open(`https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(siteEmail)}&su=${encodeURIComponent(subject)}`, '_blank', 'noopener,noreferrer');
      } else {
        window.open(gmailUrl, '_blank', 'noopener,noreferrer');
      }
    });
  }

  const btnCopy = document.getElementById('btnCopyTemplate');
  if (btnCopy) {
    btnCopy.onclick = handleAction(({ payload }, subject) => {
      copyText(payload).then(() => {
        showAlert("Submission template successfully copied to your clipboard!", "success");
        showManual(subject, payload);
      });
    });
  }

  const btnGithub = document.getElementById('btnGithubIssue');
  if (btnGithub) {
    btnGithub.onclick = handleAction(({ payload, labels }, subject) => {
      const ghUrl = `https://github.com/${githubRepo}/issues/new?title=${encodeURIComponent(subject)}&body=${encodeURIComponent(payload)}&labels=${encodeURIComponent(labels)}`;
      if (ghUrl.length > 7500) {
        copyText(payload).then(() => {
          showAlert("Your segment payload exceeds browser URL length limits. The full submission template has been copied to your clipboard!\n\nPaste (Ctrl+V / Cmd+V) into the GitHub Issue description box that just opened.", "warning");
        });
        showManual(subject, payload);
        window.open(`https://github.com/${githubRepo}/issues/new?title=${encodeURIComponent(subject)}&labels=${encodeURIComponent(labels)}`, '_blank', 'noopener,noreferrer');
      } else {
        window.open(ghUrl, '_blank', 'noopener,noreferrer');
      }
    });
  }

  // Clear errors on typing
  form.querySelectorAll('.submission-input, .submission-textarea, .submission-select').forEach(input => {
    input.addEventListener('input', function() {
      if (this.value.trim()) {
        this.classList.remove('has-error');
        const err = document.getElementById('err-' + this.id);
        if (err) err.style.display = 'none';
      }
    });
  });
})();
