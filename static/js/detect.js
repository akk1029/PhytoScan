// PhytoScan · detect.js
// Scanning: choosing a photo, analysing it, and showing the result.

const dropZone = document.getElementById('drop-zone');

const fileInput = document.getElementById('file-input');

fileInput.addEventListener('change', e => handleFile(e.target.files[0]));

dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('dragover'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
dropZone.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('dragover');
  handleFile(e.dataTransfer.files[0]);
});

function handleFile(file) {
  if (!file) return;
  selectedFile = file;
  const reader = new FileReader();
  reader.onload = ev => {
    document.getElementById('preview-img').src = ev.target.result;
    document.getElementById('preview-filename').textContent = file.name;
    document.getElementById('preview-container').style.display = 'block';
    document.getElementById('guides').style.display = 'none';
    dropZone.style.display = 'none';
    setAnalyzeLook(false);
    document.getElementById('analyze-btn').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  };
  reader.readAsDataURL(file);
  checkReady();
}

function clearImage() {
  selectedFile = null;
  fileInput.value = '';
  document.getElementById('preview-container').style.display = 'none';
  document.getElementById('guides').style.display = '';
  dropZone.style.display = 'block';
  document.getElementById('btn-text').textContent = 'Analyze leaf';
  setAnalyzeLook(false);
  checkReady();
}

// After a result, re-running is the secondary action; "Scan another leaf" is primary.
function setAnalyzeLook(secondary) {
  const b = document.getElementById('analyze-btn');
  b.classList.toggle('btn-secondary', secondary);
  b.classList.toggle('btn-primary', !secondary);
}

function scanAnother() {
  clearImage();
  document.getElementById('results-section').classList.remove('visible');
  document.getElementById('upload-panel').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function tryAnotherModel() {
  const sel = document.getElementById('model-select');
  document.getElementById('model-panel').scrollIntoView({ behavior: 'smooth', block: 'center' });
  setTimeout(() => sel.focus({ preventScroll: true }), 400);
}

function chooseAnotherPhoto() {
  dismissOOD();
  document.getElementById('file-input').click();
}

function checkReady() {
  document.getElementById('analyze-btn').disabled = !selectedFile;
}

// ── Analysis ───────────────────────────────────────
async function runAnalysis() {
  if (!selectedFile) return;

  document.getElementById('btn-text').textContent = 'Analyzing…';
  document.getElementById('analyze-btn').disabled = true;
  document.getElementById('spinner-wrap').classList.add('active');
  document.getElementById('results-section').classList.remove('visible');

  const formData = new FormData();
  formData.append('image', selectedFile);
  formData.append('crop', 'rice');
  if (selectedModel) formData.append('model', selectedModel);
  const fieldSel = document.getElementById('field-select');
  if (myFields.length && fieldSel.value) formData.append('field_id', fieldSel.value);

  // Only present if the user switched location tagging on in the Map tab.
  const coords = await requestLocation();
  if (coords) {
    formData.append('latitude', coords.lat);
    formData.append('longitude', coords.lng);
  }

  showAnalyzeError('');
  try {
    const { res, data } = await api('/analyze', { method: 'POST', body: formData });
    if (res.status === 401) return;                  // session ended; sign-in is showing

    if (res.status === 422 && data.error === 'ood_rejected') {
      showOODModal(data);
      return;
    }
    if (!res.ok) {
      const fallback = {
        413: 'That image is too large. Use a smaller photo.',
        429: 'Too many scans in a short time. Wait a minute and try again.',
        503: 'Diagnosis is unavailable right now. Please try again later.'
      }[res.status] || 'The scan could not be completed. Please try again.';
      showAnalyzeError(data.message || fallback);
      return;
    }
    renderResults(data);
  } catch (err) {
    showAnalyzeError('Could not reach the server. Check your connection and try again.');
  } finally {
    document.getElementById('spinner-wrap').classList.remove('active');
    document.getElementById('btn-text').textContent = selectedFile ? 'Analyze again' : 'Analyze leaf';
    document.getElementById('analyze-btn').disabled = false;
  }
}

function showAnalyzeError(msg) {
  const el = document.getElementById('analyze-error');
  el.textContent = msg;
  el.hidden = !msg;
}

// ── Render results ─────────────────────────────────
function renderResults(data) {
  const d = data.disease;
  const fs = data.food_security;

  // Header tint (light theme)
  const headerEl = document.getElementById('diag-header');
  headerEl.style.background = '';

  // Diagnosis name colour follows healthy vs diseased
  const nameEl = document.getElementById('diag-name');
  nameEl.style.color = '';

  // Severity badge
  const badge = document.getElementById('severity-badge');
  // Muted pastel pairs: [background, text]
  const SEV = { Critical: ['#fdeceb','#b23336'], High: ['#fdeceb','#b23336'],
                Medium: ['#fbf1df','#8a5a10'], Low: ['#e8f3ea','#1b6b34'], None: ['#e8f3ea','#1b6b34'] };
  const [sevBg, sevFg] = SEV[d.severity] || ['#eef1ef', '#5e6c63'];
  badge.textContent = d.severity === 'None' ? 'Healthy' : `${d.severity} risk`;
  badge.style.background = sevBg;
  badge.style.color = sevFg;

  nameEl.textContent = sentence(d.name);
  document.getElementById('diag-pathogen').textContent = d.pathogen !== 'None' ? d.pathogen : '';
  document.getElementById('conf-num').textContent = d.confidence + '%';
  document.getElementById('diag-symptoms').textContent = d.symptoms;

  // Meter
  const pct = d.affected_area_pct;
  document.getElementById('affected-pct').textContent = pct + '%';
  setTimeout(() => { document.getElementById('meter-fill').style.width = pct + '%'; }, 100);

  // Top-3 predictions
  const top3El = document.getElementById('top3-list');
  top3El.innerHTML = (d.top3 || []).map(item => `
    <div class="top3-row">
      <span class="top3-name">${prettyName(item.disease_id)}</span>
      <div class="top3-track"><div class="top3-fill" style="width:0%" data-w="${item.confidence}"></div></div>
      <span class="top3-pct">${item.confidence}%</span>
    </div>
  `).join('');
  setTimeout(() => {
    document.querySelectorAll('.top3-fill').forEach(el => { el.style.width = el.dataset.w + '%'; });
  }, 150);

  // Grad-CAM
  document.getElementById('explain-original').src = document.getElementById('preview-img').src;
  if (data.gradcam_overlay) {
    document.getElementById('explain-gradcam').src = data.gradcam_overlay;
    document.getElementById('explain-note').textContent =
      "Warmer areas influenced the diagnosis most. Check that they sit on the lesions, not the background.";
  } else {
    document.getElementById('explain-gradcam').src = document.getElementById('preview-img').src;
    document.getElementById('explain-note').textContent =
      "No heatmap for this model, so your photo is shown twice. " +
      "Models with Grad-CAM shade the parts of the leaf that drove the diagnosis.";
  }

  // Model transparency
  const ood = data.ood;
  document.getElementById('t-rice-score').textContent = ood ? `${ood.rice_score}/100` : 'N/A';
  document.getElementById('t-source').textContent =
    data.model_label || (data.model_source === 'mock' ? 'Demo' : data.model_source);

  const top3 = d.top3 || [];
  if (top3.length >= 2) {
    const margin = (top3[0].confidence - top3[1].confidence).toFixed(1);
    document.getElementById('t-margin').textContent = margin + ' pts';
  } else {
    document.getElementById('t-margin').textContent = 'N/A';
  }

  // Sourced advice and weather risk
  renderAdvice('result-advice', data.scan_id, d.name);

  // Food security stats
  document.getElementById('food-sec-stats').innerHTML = `
    <div class="stat-card">
      <div class="big-num">${(fs.global_production_mt || 0).toLocaleString()}<span style="font-size:1rem">Mt</span></div>
      <div class="stat-desc">Global annual production</div>
    </div>
    <div class="stat-card">
      <div class="big-num">${((fs.countries_dependent || 0) / 1e9).toFixed(1)}<span style="font-size:1rem">B</span></div>
      <div class="stat-desc">People dependent on rice</div>
    </div>
    <div class="stat-card">
      <div class="big-num">${fs.annual_loss_pct || 0}<span style="font-size:1rem">%</span></div>
      <div class="stat-desc">Annual yield lost to disease</div>
    </div>
    <div class="stat-card">
      <div class="big-num">$${fs.annual_loss_billion_usd || 0}<span style="font-size:1rem">B</span></div>
      <div class="stat-desc">Economic loss per year (USD)</div>
    </div>
  `;

  const shareEl = document.getElementById('result-share');
  shareEl.innerHTML = shareToggleHtml(data.scan_id, data.visibility, false) +
    (data.share_note ? `<p class="form-note">${escapeHtml(data.share_note)}</p>` : '');

  document.getElementById('results-section').classList.add('visible');
  setAnalyzeLook(true);
  openTab('res', 'diag');
  if (data.found_nearby_outbreak && data.field) {
    notice(`This matches the ${sentence(data.disease.name).toLowerCase()} shared near ${data.field.name}. The alert is marked as found.`);
  }
  document.getElementById('results-section').scrollIntoView({ behavior: 'smooth', block: 'start' });
  refreshAlertBadge();
}

// ── OOD Modal ─────────────────────────────────────
function showOODModal(data) {
  // The title already says it is not rice; the server's message repeats that,
  // so the dialog says only what to do next.
  document.getElementById('ood-message').textContent =
    'Nothing was saved. Try a clear close-up of a single rice leaf.';
  const score = Math.round(data.rice_score || 0);
  document.getElementById('ood-score-text').textContent = score + '/100';
  setTimeout(() => { document.getElementById('ood-score-fill').style.width = score + '%'; }, 100);
  document.getElementById('ood-overlay').classList.add('active');
}

function dismissOOD() {
  document.getElementById('ood-overlay').classList.remove('active');
  document.getElementById('ood-score-fill').style.width = '0%';
}
