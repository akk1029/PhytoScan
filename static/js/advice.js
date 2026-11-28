// PhytoScan · advice.js
// The advice screen: sourced steps, field stage, national advice, weather.

// ── Advice ─────────────────────────────────────────
const METRIC = {
  temp_mean: ['average temperature', '°C'], rh_mean: ['average humidity', '%'],
  humid_hours: ['hours at 90%+ humidity', 'h'],
};

function showFigures(show, v) {
  const parts = [];
  for (const k of show) {
    if (k === 'rain_total') parts.push(`${v.rain_total} mm of rain`);
    if (k === 'rain_days') parts.push(`${v.rain_days} of ${v.days} days with rain`);
    if (k === 'temp_max_mean') parts.push(`daytime highs around ${v.temp_max_mean} °C`);
    if (k === 'temp_range_mean') parts.push(`day–night difference about ${v.temp_range_mean} °C`);
    if (k === 'rh_mean') parts.push(`average humidity ${v.rh_mean}%`);
    if (k === 'wind_max' && v.wind_max != null) parts.push(`wind up to ${v.wind_max} km/h`);
  }
  return parts.join(' · ');
}

function conditionHtml(c) {
  let status = '', data = '';
  if (c.kind === 'check') {
    const n = c.favourable_next, of = c.next_days;
    status = `<span class="chip ${n >= Math.ceil(of / 2) ? 'hot' : (n ? '' : 'ok')}">${n} of ${of} days ahead</span>`;
    const [name, unit] = METRIC[c.check.metric] || [c.check.metric, c.check.unit || ''];
    const range = c.check.max != null ? `${c.check.min}–${c.check.max} ${unit}` : `${c.check.min} ${unit} or more`;
    data = `<div class="cond-data">IRRI's range: ${escapeHtml(range)}. The ${escapeHtml(name)} is inside it on
      <strong>${n}</strong> of the next ${of} days and ${c.favourable_past} of the past ${c.past_days}.</div>`;
  } else if (c.kind === 'show') {
    status = '<span class="chip">Your judgement</span>';
    data = `<div class="cond-data">Next ${c.next.days} days: ${escapeHtml(showFigures(c.show, c.next))}.<br/>
      Past ${c.past.days} days: ${escapeHtml(showFigures(c.show, c.past))}.</div>
      <div class="approx">IRRI gives no number here, so PhytoScan shows the weather and leaves the judgement to you.</div>`;
  }
  return `
    <div class="cond">
      <div class="cond-head"><strong>${escapeHtml(c.label)}</strong>${status}</div>
      <blockquote class="quote">“${escapeHtml(c.quote)}”</blockquote>
      ${data}
      ${c.phytoscan_approximation ? `<div class="approx">${escapeHtml(c.phytoscan_approximation)}</div>` : ''}
    </div>`;
}

function fieldAdviceHtml(a, name) {
  const f = a.field;
  if (!f) return '';
  const d = escapeHtml(name.toLowerCase());
  const st = f.stage;
  let chip = '', text;
  if (!st) {
    text = "Add a sowing date and days to harvest to this field in Profile to see whether this matters at your crop's stage.";
  } else if (!f.relevance) {
    text = STAGE_ORDER.includes(st.key) ? "IRRI's sheet does not say which crop stages this affects most." : escapeHtml(stageLine(st));
  } else {
    chip = { now: '<span class="chip hot">Matters now</span>', possible: '<span class="chip">Still possible</span>',
             later: '<span class="chip ok">Matters later</span>', less_now: '<span class="chip ok">Main risk has passed</span>' }[f.relevance];
    const here = STAGE_ORDER.indexOf(st.key);
    const nextMost = (f.reading.most || []).map(k => STAGE_ORDER.indexOf(k)).filter(i => i > here).sort()[0];
    text = {
      now: `By IRRI's description above, ${d} matters most at this stage.`,
      possible: `By IRRI's description above, ${d} can occur at this stage, but it is not the main risk period.`,
      later: nextMost != null ? `By IRRI's description above, the main risk comes later, from the ${STAGE_ORDER[nextMost]} stage
             (about ${shortDate(nextMost === 1 ? st.reproductive_from : st.ripening_from)}).` : '',
      less_now: `By IRRI's description above, the main risk period for ${d} has passed.`,
    }[f.relevance];
  }
  return `
    <div class="sub-panel">
      <div class="sub-label">Your field: ${escapeHtml(f.name)}</div>
      ${st ? `<div class="cond-head"><strong>${escapeHtml(stageShort(st))}</strong>${chip}</div>` : ''}
      <p class="cond-data" style="margin:0.35rem 0 0">${text}</p>
      ${st ? `<div class="approx">${escapeHtml(a.growth.approximation)}${f.relevance ? " Matching IRRI's sentence to a stage is PhytoScan's reading." : ''}</div>
      <p class="source-line">Growth stages: <a href="${a.growth.source.url}" target="_blank" rel="noopener">${escapeHtml(a.growth.source.publisher)},
        “${escapeHtml(a.growth.source.title)}”</a>.</p>` : ''}
    </div>`;
}

async function renderAdvice(containerId, scanId, diseaseName) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.innerHTML = '<h3 class="section-title">What to do</h3><div class="panel"><p class="form-note" style="margin:0">Loading advice…</p></div>';
  let a;
  try { a = await getJSON(`/scans/${scanId}/advice`); }
  catch (err) { el.innerHTML = `<h3 class="section-title">What to do</h3>${emptyState('Could not load advice: ' + err.message)}`; return; }
  if (!a.has_advice) {
    el.innerHTML = a.healthy
      ? '<h3 class="section-title">What to do</h3><div class="panel"><p style="margin:0">No disease found, so there is nothing to treat. Keep checking your field.</p></div>'
      : '';
    return;
  }
  const name = sentence(diseaseName);
  const preview = a.review_status !== 'reviewed'
    ? `<div class="preview-note"><i class="ph-bold ph-info" aria-hidden="true"></i><span><strong>Preview.</strong> ${escapeHtml(a.review_note)}</span></div>` : '';

  // Weather risk
  let risk = '';
  const wxNote = {
    no_location: 'This scan has no location, so there is no local weather to compare. Link it to a field with a location, or turn on location tagging in the Map tab for future scans.',
    unavailable: 'Weather could not be loaded right now. Try again later.',
    not_weather_driven: a.no_weather_note,
  }[a.weather_note];
  // Shared cases nearby: shown whenever the scan (or its field) has a location.
  const nearbyLine = a.nearby ? `<p class="form-note">${a.nearby.count
      ? `<strong>${a.nearby.count}</strong> shared scan${a.nearby.count === 1 ? '' : 's'} of ${escapeHtml(name.toLowerCase())}`
      : `No shared scans of ${escapeHtml(name.toLowerCase())}`} within ${a.nearby.radius_km} km in the last ${a.nearby.days} days.</p>` : '';
  if (a.weather) {
    const sm = a.summary;
    const headline = sm.numeric_conditions
      ? `Weather favours ${escapeHtml(name.toLowerCase())} on ${sm.all_met_next} of the next ${sm.next_days} days`
      : `Compare the forecast with what IRRI describes`;
    const sub = sm.numeric_conditions
      ? `Days where every condition with a number from IRRI is met. The past ${sm.past_days} days: ${sm.all_met_past}.`
      : `IRRI describes the conditions for ${escapeHtml(name.toLowerCase())} in words, not numbers.`;
    risk = `
      <h3 class="section-title">Weather risk ${a.location_source === 'field' ? `at ${escapeHtml(a.field.name)}` : 'where this was scanned'}</h3>
      <div class="panel">
        <div class="risk-headline">${headline}</div>
        <p class="form-note" style="margin:0">${sub}</p>
        ${a.conditions.map(conditionHtml).join('')}
        ${nearbyLine}
        <p class="source-line">Weather for a point about 1 km around ${a.location_source === 'field' ? 'your field' : 'the scan'}, ${escapeHtml(a.weather.timezone || '')} time.
          <a href="${a.weather.attribution.url}" target="_blank" rel="noopener">${escapeHtml(a.weather.attribution.text)}</a></p>
      </div>`;
  } else {
    risk = `
      <h3 class="section-title">What favours ${escapeHtml(name.toLowerCase())}${a.nearby ? (a.location_source === 'field' ? ` at ${escapeHtml(a.field.name)}` : ' where this was scanned') : ''}</h3>
      <div class="panel">
        ${wxNote ? `<p class="form-note" style="margin-top:0">${escapeHtml(wxNote)}</p>` : ''}
        ${a.conditions.map(conditionHtml).join('')}
        ${nearbyLine}
      </div>`;
  }

  // What to do, non-chemical first
  const steps = a.management.map(m => `<li class="${m.kind === 'chemical' ? 'chemical' : ''}">${escapeHtml(m.text)}${m.kind === 'chemical' ? ' <span class="chip" style="margin-left:0.25rem">Chemical</span>' : ''}</li>`).join('');
  const hasChem = a.management.some(m => m.kind === 'chemical');
  const todo = `
    <h3 class="section-title">What to do</h3>
    <div class="panel">
      ${preview}
      <ul class="action-list advice-list" translate="no">${steps}</ul>
      ${currentUser && currentUser.language !== 'en' ? '<p class="lang-note">Quoted from IRRI in English, as published.</p>' : ''}
      ${hasChem ? `<p class="form-note"><i class="ph-bold ph-warning" aria-hidden="true"></i> ${escapeHtml(a.chemical_note)}</p>` : ''}
      ${a.stages ? `<div class="sub-panel"><div class="sub-label">When it matters</div><blockquote class="quote">“${escapeHtml(a.stages)}”</blockquote></div>` : ''}
      ${fieldAdviceHtml(a, name)}
      ${a.risk_factors.length ? `<div class="sub-panel"><div class="sub-label">What raises the risk</div>${a.risk_factors.map(r => `<blockquote class="quote">“${escapeHtml(r)}”</blockquote>`).join('')}</div>` : ''}
      <p class="source-line">Source: <a href="${a.source.url}" target="_blank" rel="noopener">${escapeHtml(a.source.publisher)}, “${escapeHtml(a.source.title)}”</a>
        (content experts: ${escapeHtml(a.source.content_experts)}), retrieved ${escapeHtml(a.retrieved)}.</p>
    </div>`;

  const riskEl = document.getElementById(containerId + '-risk');
  if (riskEl) {
    el.innerHTML = todo + nationalHtml(a);
    riskEl.innerHTML = risk || emptyState('No weather comparison for this result.');
  } else {
    el.innerHTML = todo + nationalHtml(a) + risk;
  }
}

function nationalHtml(a) {
  const n = a.national;
  if (!n) {
    return currentUser && !currentUser.country
      ? '<p class="form-note">Set where you farm in Profile to also see your national agriculture department\'s advice.</p>' : '';
  }
  // The department's own words when the reader reads that language; otherwise PhytoScan's English.
  const local = n.language;
  const useLocal = !!(currentUser && local && currentUser.language === local);
  const say = (o, base = '') => {
    const own = o[base + local], en = o[base + 'en'];
    if (useLocal && own) return `<span translate="no" lang="${escapeHtml(local)}">${escapeHtml(own)}</span>`;
    return escapeHtml(en || own || '');
  };
  const item = g => `<li class="${g.kind === 'chemical' ? 'chemical' : ''}">${say(g)}${g.kind === 'chemical' ? ' <span class="chip" style="margin-left:0.25rem">Chemical</span>' : ''}</li>`;
  const order = k => (k === 'chemical' ? 1 : 0);
  const steps = [...n.general, ...n.practices].sort((x, y) => order(x.kind) - order(y.kind)).map(item).join('');
  const reg = n.registered.map(r => `
    <div style="margin-top:0.6rem"><div class="sub-label">${say(r, 'stage_')}</div>
      ${r.active_ingredients.length ? `<div class="ai-list">${r.active_ingredients.map(escapeHtml).join(' · ')}</div>` : ''}
      ${r[local] || r.en ? `<p class="cond-data" style="margin:0.2rem 0 0">${say(r)}</p>` : ''}
      ${r.note_en ? `<div class="approx">${escapeHtml(r.note_en)}</div>` : ''}</div>`).join('');
  let vector = '';
  if (n.vector) {
    const v = n.vector, th = v.applied_threshold;
    const area = v.applies === 'tungro_area';
    vector = `
      <div class="sub-panel">
        <div class="sub-label">${say(v, 'name_')}</div>
        <p class="cond-data" style="margin:0.2rem 0">${say(v)}</p>
        <div class="cond-head" style="margin-top:0.5rem"><strong>Act when you catch: ${say(th)}</strong>
          <span class="chip ${area ? 'hot' : ''}">${area ? 'Tungro area' : 'No tungro nearby'}</span></div>
        <p class="form-note" style="margin:0.25rem 0">${area
          ? 'The lower threshold applies because tungro is here (this scan, or shared nearby).'
          : 'The threshold for areas without tungro.'} ${say(v.threshold, 'net_')}</p>
        <p class="form-note" style="margin:0">${say(v, 'timing_')}</p>
      </div>`;
  }
  const where = n.source_url
    ? `<a href="${escapeHtml(n.source_url)}" target="_blank" rel="noopener">${escapeHtml(n.source.publisher)}: ${escapeHtml(n.local_name)}</a>${n.published ? `, published ${escapeHtml(n.published)}` : ''}`
    : `<a href="${escapeHtml(n.source.url)}" target="_blank" rel="noopener">${escapeHtml(n.source.publisher)}, ${escapeHtml(n.source.title)}</a>${n.source.pages ? `, pages ${escapeHtml(n.source.pages)}` : ''}`;
  return `
    <h3 class="section-title">In ${escapeHtml(n.country_name)}: <span translate="no">${escapeHtml(n.local_name)}</span></h3>
    <div class="panel">
      ${n.review_status !== 'reviewed' ? `<div class="preview-note"><i class="ph-bold ph-info" aria-hidden="true"></i><span><strong>Preview.</strong> Not yet checked by an agronomist in ${escapeHtml(n.country_name)}.</span></div>` : ''}
      <div class="sub-label">Recommended practice</div>
      <ul class="action-list advice-list">${steps}</ul>
      <div class="sub-panel"><div class="sub-label" style="font-size:0.875rem">Recommended products (active ingredient)</div>${reg}
        <p class="form-note">Use the rate on the label.</p></div>
      ${vector}
      ${useLocal ? '' : `<p class="lang-note">${escapeHtml(n.translation_note)}</p>`}
      <p class="source-line">Source: ${where}, retrieved ${escapeHtml(n.retrieved)}.</p>
    </div>`;
}
