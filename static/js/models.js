// PhytoScan · models.js
// Choosing a model for new scans, and the model comparison in Profile.

// ── Model selector ─────────────────────────────────
let availableModels = [];

let selectedModel = null;

function fmtParams(n) {
  if (!n) return '—';
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M params';
  if (n >= 1e3) return (n / 1e3).toFixed(0) + 'K params';
  return n + ' params';
}

async function loadModels() {
  const panel  = document.getElementById('model-panel');
  const select = document.getElementById('model-select');
  try {
    const data = await getJSON('/models');
    availableModels = data.models || [];
    selectedModel = data.default || (availableModels[0] || {}).key || null;

    // One model is not a choice - a selector would be noise.
    if (availableModels.length < 2) {
      panel.style.display = 'none';
      document.getElementById('try-model-btn').style.display = 'none';
      updateModelHint();
      return;
    }
    panel.style.display = 'block';
    select.innerHTML = availableModels.map(m =>
      `<option value="${escapeHtml(m.key)}" ${m.key === selectedModel ? 'selected' : ''}>` +
      `${escapeHtml(m.label)}${m.is_default ? ' (default)' : ''}</option>`).join('');
    select.addEventListener('change', () => { selectedModel = select.value; updateModelHint(); });
    updateModelHint();
  } catch (err) {
    panel.style.display = 'none';
  }
}

function updateModelHint() {
  const m = availableModels.find(x => x.key === selectedModel);
  const hint = document.getElementById('model-hint');
  const meta = document.getElementById('model-meta');
  if (!m) { hint.textContent = ''; meta.textContent = ''; return; }
  document.getElementById('header-model').textContent = m.label.replace(/\s*\(.*\)\s*$/, '');
  const bits = [];
  if (m.accuracy_pct != null) bits.push(m.accuracy_pct + '% test accuracy');
  if (m.params) bits.push(fmtParams(m.params));
  if (!m.gradcam) bits.push('no heatmap');
  meta.textContent = bits.join(' · ');
  hint.classList.toggle('warn', !m.ood_enabled);
  hint.textContent = m.ood_enabled ? ''
    : 'This model has no rice check, so it will give a rice diagnosis for any photo.';
}

// ── Model comparison (Profile) ─────────────────────
async function loadComparison() {
  const el = document.getElementById('model-comparison');
  try {
    const data = await getJSON('/model-comparison');
    if (!data.available) {
      el.innerHTML = emptyState(data.message || 'No benchmark has been run yet.');
      return;
    }
    const rows = data.results || [];
    const bestAcc = data.summary ? data.summary.most_accurate : null;
    const bestF1  = data.summary ? data.summary.best_macro_f1 : null;

    let html = `<div class="cmp-scroll"><table class="cmp">
      <thead><tr>
        <th>Model</th><th>Acc %</th><th>Macro F1</th><th>ms/img</th><th>Params</th>
      </tr></thead><tbody>` +
      rows.map(r => `
        <tr class="${r.key === bestAcc ? 'best' : ''}">
          <td>${escapeHtml(r.label || r.key)}</td>
          <td class="num">${r.accuracy_pct != null ? r.accuracy_pct.toFixed(2) : '—'}</td>
          <td class="num">${r.macro_f1 != null ? r.macro_f1.toFixed(4) : '—'}</td>
          <td class="num">${r.ms_per_image != null ? r.ms_per_image.toFixed(1) : '—'}</td>
          <td class="num">${r.params ? r.params.toLocaleString() : '—'}</td>
        </tr>`).join('') +
      `</tbody></table></div>`;

    html += `<p class="cmp-note">Every model evaluated on the same
      ${data.test_images} held-out test images, with the same preprocessing.
      Benchmark run ${escapeHtml((data.generated_at || '').slice(0, 10))}.</p>`;

    if (bestAcc && bestF1 && bestAcc !== bestF1) {
      html += `<p class="cmp-warn"><strong>Accuracy and macro F1 disagree.</strong>
        ${escapeHtml(bestAcc)} has the higher accuracy but ${escapeHtml(bestF1)} has the
        better macro F1, which usually means the accuracy leader is winning on
        common classes and losing on rare ones. Check per-class recall before
        treating either as the better model.</p>`;
    }
    el.innerHTML = html;
  } catch (err) {
    el.innerHTML = emptyState('Could not load the comparison: ' + err.message);
  }
}
