/* P V R G E // v3 interface controller */
document.addEventListener('DOMContentLoaded', () => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const MAX_BATCH = 12;

  const MODES = {
    quick: {
      label: 'QUICK LOSSLESS',
      steps: [
        [25, 'Auditing container...'],
        [55, 'Bitexact remux...'],
        [80, 'Sanitizing provenance boxes...'],
        [94, 'Verifying output...'],
      ],
    },
    deep: {
      label: 'DEEP LAUNDER',
      steps: [
        [20, 'Auditing container...'],
        [45, 'Laundering pixel lattice...'],
        [75, 'Sanitizing container...'],
        [93, 'Verifying output...'],
      ],
    },
    paranoid: {
      label: 'PARANOID',
      steps: [
        [18, 'Auditing container...'],
        [40, 'Geometry + timing jitter...'],
        [70, 'Re-encoding CRF 18...'],
        [92, 'Verifying output...'],
      ],
    },
  };

  const state = {
    mode: 'quick',
    processing: false,
    auditBusy: false,
    activeCleanResult: null,
    activeOriginalUrl: null,
  };

  const els = {
    tabQuick: $('tabQuick'),
    tabDeep: $('tabDeep'),
    tabParanoid: $('tabParanoid'),
    dropzone: $('dropzone'),
    fileInput: $('fileInput'),
    progressBox: $('progressBox'),
    progressBar: $('progressBar'),
    progressMsg: $('progressMsg'),
    progressPct: $('progressPct'),
    outputSurface: $('outputSurface'),
    batchSurface: $('batchSurface'),
    verdictDot: $('verdictDot'),
    verdictLabel: $('verdictLabel'),
    verdictTime: $('verdictTime'),
    btnReset: $('btnReset'),
    btnResetBatch: $('btnResetBatch'),
    auditC2pa: $('auditC2pa'),
    auditAi: $('auditAi'),
    auditSynthid: $('auditSynthid'),
    auditMuxer: $('auditMuxer'),
    auditBoxes: $('auditBoxes'),
    auditFinal: $('auditFinal'),
    verifyStrip: $('verifyStrip'),
    verifyBadge: $('verifyBadge'),
    verifyNote: $('verifyNote'),
    verifySha: $('verifySha'),
    verifySigs: $('verifySigs'),
    verifyScan: $('verifyScan'),
    verifyBoxes: $('verifyBoxes'),
    verifyDevice: $('verifyDevice'),
    verifyRisk: $('verifyRisk'),
    actionsList: $('actionsList'),
    stageName: $('stageName'),
    btnShowClean: $('btnShowClean'),
    btnShowOriginal: $('btnShowOriginal'),
    resultVideo: $('resultVideo'),
    resultImage: $('resultImage'),
    btnDownload: $('btnDownload'),
    btnDownloadText: $('btnDownloadText'),
    batchDot: $('batchDot'),
    batchCountLabel: $('batchCountLabel'),
    batchSubLabel: $('batchSubLabel'),
    batchList: $('batchList'),
    btnBatchZip: $('btnBatchZip'),
    btnSpec: $('btnSpec'),
    specModal: $('specModal'),
    btnCloseSpec: $('btnCloseSpec'),
    btnHistory: $('btnHistory'),
    historyModal: $('historyModal'),
    btnCloseHistory: $('btnCloseHistory'),
    historyList: $('historyList'),
    btnAudit: $('btnAudit'),
    auditModal: $('auditModal'),
    btnCloseAudit: $('btnCloseAudit'),
    btnAuditPick: $('btnAuditPick'),
    auditInput: $('auditInput'),
    auditReport: $('auditReport'),
  };

  let progressTimers = [];

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[ch]));
  }

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return `${value} B`;
    let size = value / 1024;
    const units = ['KB', 'MB', 'GB', 'TB'];
    for (const unit of units) {
      if (size < 1024 || unit === 'TB') return `${size.toFixed(size < 10 ? 1 : 0)} ${unit}`;
      size /= 1024;
    }
    return `${size.toFixed(1)} TB`;
  }

  function shortHash(hash) {
    if (!hash) return '—';
    return `${hash.slice(0, 14)}…`;
  }

  async function apiFetch(url, options) {
    const response = await fetch(url, options);
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      let detail = data && data.detail;
      if (Array.isArray(detail)) {
        detail = detail.map((item) => item.msg || JSON.stringify(item)).join('; ');
      }
      throw new Error(detail || `Request failed (${response.status})`);
    }
    return data;
  }

  function setMode(mode) {
    if (!MODES[mode] || state.processing) return;
    state.mode = mode;
    document.querySelectorAll('.mode-pill[data-mode]').forEach((button) => {
      button.classList.toggle('active', button.dataset.mode === mode);
    });
  }

  document.querySelectorAll('.mode-pill[data-mode]').forEach((button) => {
    button.addEventListener('click', () => setMode(button.dataset.mode));
  });

  function startProgress() {
    stopProgress();
    const steps = (MODES[state.mode] || MODES.quick).steps;
    els.progressBox.classList.remove('hidden');
    els.progressBar.style.width = '6%';
    els.progressPct.textContent = '6%';
    els.progressMsg.textContent = 'Forensic audit...';
    steps.forEach(([percent, message], index) => {
      progressTimers.push(setTimeout(() => {
        els.progressBar.style.width = `${percent}%`;
        els.progressPct.textContent = `${percent}%`;
        els.progressMsg.textContent = message;
      }, 180 + index * 280));
    });
  }

  function stopProgress() {
    progressTimers.forEach((timer) => clearTimeout(timer));
    progressTimers = [];
    els.progressBar.style.width = '100%';
    els.progressPct.textContent = '100%';
    setTimeout(() => {
      if (!state.processing) els.progressBox.classList.add('hidden');
    }, 350);
  }

  function resetUI(showDropzone = true) {
    els.outputSurface.classList.add('hidden');
    els.batchSurface.classList.add('hidden');
    if (showDropzone) els.dropzone.classList.remove('hidden');
    els.progressBox.classList.add('hidden');
    els.progressBar.style.width = '0%';
    els.progressPct.textContent = '0%';
    els.resultVideo.pause();
    els.resultVideo.removeAttribute('src');
    els.resultVideo.load();
    els.resultImage.removeAttribute('src');
    els.actionsList.innerHTML = '';
    if (state.activeOriginalUrl) {
      URL.revokeObjectURL(state.activeOriginalUrl);
      state.activeOriginalUrl = null;
    }
    state.activeCleanResult = null;
  }

  function anyModalOpen() {
    return [els.specModal, els.historyModal, els.auditModal]
      .some((modal) => modal && !modal.classList.contains('hidden'));
  }

  function closeAllModals() {
    [els.specModal, els.historyModal, els.auditModal].forEach((modal) => {
      if (modal) modal.classList.add('hidden');
    });
  }

  function openModal(modal) {
    if (modal) modal.classList.remove('hidden');
  }

  function setAuditStatus(element, flagged, flaggedText, cleanText) {
    if (flagged) {
      element.textContent = flaggedText;
      element.className = 'audit-status clean';
    } else {
      element.textContent = cleanText;
      element.className = 'audit-status good';
    }
  }

  function setStage(showClean) {
    const result = state.activeCleanResult;
    if (!result) return;
    const src = showClean ? result.output_url : state.activeOriginalUrl;
    els.btnShowClean.classList.toggle('active', showClean);
    els.btnShowOriginal.classList.toggle('active', !showClean);
    if (result.is_video) {
      els.resultVideo.src = src;
      els.resultVideo.load();
    } else {
      els.resultImage.src = src;
    }
  }

  function renderSingle(result, originalFile) {
    const before = result.before_audit || {};
    const assessment = result.assessment || {};
    const verification = result.verification || {};
    const contaminated = Boolean(assessment.was_contaminated);
    const verified = Boolean(verification.verified_clean);

    state.activeCleanResult = result;
    if (state.activeOriginalUrl) URL.revokeObjectURL(state.activeOriginalUrl);
    state.activeOriginalUrl = URL.createObjectURL(originalFile);

    els.verdictDot.className = 'verdict-dot' + (contaminated ? '' : ' good');
    els.verdictLabel.className = 'verdict-label' + (contaminated ? '' : ' good');
    els.verdictLabel.textContent = contaminated
      ? 'BEFORE: CONTAMINATED (TRACKING DETECTED)'
      : 'BEFORE: NO PROVENANCE DETECTED';
    els.verdictTime.textContent = `Processed in ${Number(result.elapsed_seconds || 0).toFixed(2)}s · ${(MODES[result.mode] || {}).label || result.mode}`;

    setAuditStatus(els.auditC2pa, Boolean(before.c2pa_detected), 'FLAGGED → STRIPPED', 'NONE FOUND');
    if (before.ai_signatures_detected) {
      els.auditAi.textContent = 'FOUND → PURGED';
      els.auditAi.className = 'audit-status clean';
    } else if (before.xmp_detected) {
      els.auditAi.textContent = 'XMP → PURGED';
      els.auditAi.className = 'audit-status clean';
    } else {
      els.auditAi.textContent = 'NONE FOUND';
      els.auditAi.className = 'audit-status good';
    }
    if (result.mode === 'quick') {
      els.auditSynthid.textContent = 'CONTAINER ONLY (PIXEL MARK MAY PERSIST)';
      els.auditSynthid.className = 'audit-status clean';
    } else {
      els.auditSynthid.textContent = 'PIXEL LATTICE PERTURBED (PROBABILISTIC)';
      els.auditSynthid.className = 'audit-status good';
    }
    setAuditStatus(els.auditMuxer, Boolean(before.muxer_traces_detected), 'TRACES → NEUTRALIZED', 'NONE FOUND');

    const metadataCount = (before.metadata_boxes || []).length;
    if (metadataCount) {
      els.auditBoxes.textContent = `${metadataCount} → PURGED`;
      els.auditBoxes.className = 'audit-status clean';
    } else {
      els.auditBoxes.textContent = 'NONE FOUND';
      els.auditBoxes.className = 'audit-status good';
    }
    els.auditFinal.textContent = verified ? 'VERIFIED CLEAN' : 'RESIDUAL RISK';
    els.auditFinal.className = 'audit-status' + (verified ? ' good' : '');

    els.verifyStrip.classList.toggle('residual', !verified);
    els.verifyBadge.textContent = verified ? 'VERIFIED CLEAN' : 'RESIDUAL RISK';
    els.verifyBadge.className = 'verify-badge' + (verified ? '' : ' bad');
    els.verifyNote.textContent = verified
      ? 'post-clean forensic audit passed'
      : 'residual container signals remain — review before upload';
    els.verifySha.textContent = shortHash(verification.sha256);
    els.verifySha.title = verification.sha256 || '';
    els.verifySigs.textContent = String(verification.signatures_remaining || 0);
    els.verifySigs.className = 'verify-v ' + ((verification.signatures_remaining || 0) === 0 ? 'good' : 'bad');
    els.verifyScan.textContent = formatBytes(verification.bytes_scanned || 0);
    els.verifyBoxes.textContent = `${verification.suspicious_boxes_remaining || 0} suspicious`;
    els.verifyBoxes.className = 'verify-v ' + ((verification.suspicious_boxes_remaining || 0) === 0 ? 'good' : 'bad');
    els.verifyDevice.textContent = result.device || 'auto';
    els.verifyRisk.textContent = verification.risk_level || 'Unknown';
    els.verifyRisk.className = 'verify-v ' + (verified ? 'good' : 'bad');

    const actions = assessment.actions_taken || [];
    els.actionsList.innerHTML = actions.length
      ? actions.map((action) => `<li>${escapeHtml(action)}</li>`).join('')
      : '<li>No actions recorded.</li>';

    els.stageName.textContent = result.output_filename;
    els.btnShowClean.classList.add('active');
    els.btnShowOriginal.classList.remove('active');
    els.resultVideo.classList.toggle('hidden', !result.is_video);
    els.resultImage.classList.toggle('hidden', Boolean(result.is_video));
    if (result.is_video) {
      els.resultVideo.src = result.output_url;
      els.resultVideo.load();
    } else {
      els.resultImage.src = result.output_url;
    }

    els.btnDownload.href = result.output_url;
    els.btnDownload.download = result.output_filename;
    els.btnDownloadText.textContent = `DOWNLOAD ${String(result.output_filename).toUpperCase()}`;

    els.dropzone.classList.add('hidden');
    els.batchSurface.classList.add('hidden');
    els.outputSurface.classList.remove('hidden');
  }

  function renderBatch(data) {
    const items = data.items || [];
    const errors = data.errors || [];
    const total = items.length + errors.length;
    const allVerified = items.length > 0 && items.every((item) => item.verification && item.verification.verified_clean);

    els.batchDot.className = 'verdict-dot' + (allVerified ? ' good' : '');
    els.batchCountLabel.textContent = `${items.length} OF ${total} FILES CLEANED`;
    els.batchSubLabel.textContent = allVerified
      ? 'Every output passed post-clean verification'
      : 'Some outputs need review';

    const cards = items.map((item) => {
      const verified = Boolean(item.verification && item.verification.verified_clean);
      const risk = (item.verification && item.verification.risk_level) || 'Unknown';
      return `<div class="batch-card">
        <div class="batch-card-main">
          <div class="batch-filename">${escapeHtml(item.output_filename)}</div>
          <div class="batch-meta">${escapeHtml(item.device || 'auto')} · ${escapeHtml(item.mode || state.mode)} · ${Number(item.elapsed_seconds || 0).toFixed(2)}s · ${escapeHtml(risk)}</div>
        </div>
        <span class="batch-badge ${verified ? 'good' : 'bad'}">${verified ? 'VERIFIED' : 'RESIDUAL'}</span>
        <a class="batch-dl" href="${escapeHtml(item.output_url)}" download="${escapeHtml(item.output_filename)}">↓</a>
      </div>`;
    });

    const errorCards = errors.map((error) => `<div class="batch-card batch-error">
      <div class="batch-card-main">
        <div class="batch-filename">${escapeHtml(error.filename || 'file')}</div>
        <div class="batch-meta">${escapeHtml(error.error || 'failed')}</div>
      </div>
      <span class="batch-badge bad">FAILED</span>
    </div>`);

    els.batchList.innerHTML = cards.concat(errorCards).join('');
    els.dropzone.classList.add('hidden');
    els.outputSurface.classList.add('hidden');
    els.batchSurface.classList.remove('hidden');
  }

  async function cleanSingle(file) {
    const form = new FormData();
    form.append('file', file);
    form.append('mode', state.mode);
    form.append('device', 'auto');
    const data = await apiFetch('/api/clean', { method: 'POST', body: form });
    if (!data || !data.success) throw new Error('Clean failed.');
    renderSingle(data, file);
  }

  async function cleanBatch(files) {
    const form = new FormData();
    files.forEach((file) => form.append('files', file));
    form.append('mode', state.mode);
    form.append('device', 'auto');
    const data = await apiFetch('/api/clean-batch', { method: 'POST', body: form });
    if (!data || (!(data.items || []).length && !(data.errors || []).length)) {
      throw new Error('Batch failed.');
    }
    renderBatch(data);
  }

  async function processFiles(files) {
    if (state.processing) return;
    let selected = Array.from(files || []);
    if (!selected.length) return;
    if (selected.length > MAX_BATCH) {
      alert(`Maximum ${MAX_BATCH} files per batch.`);
      selected = selected.slice(0, MAX_BATCH);
    }
    state.processing = true;
    resetUI(false);
    els.dropzone.classList.add('hidden');
    startProgress();
    try {
      if (selected.length === 1) {
        await cleanSingle(selected[0]);
      } else {
        await cleanBatch(selected);
      }
    } catch (error) {
      alert(error.message || 'Unexpected error');
      resetUI();
    } finally {
      state.processing = false;
      stopProgress();
    }
  }

  els.fileInput.addEventListener('change', () => {
    const files = Array.from(els.fileInput.files || []);
    els.fileInput.value = '';
    if (files.length) processFiles(files);
  });

  ['dragenter', 'dragover'].forEach((eventName) => {
    document.addEventListener(eventName, (event) => {
      event.preventDefault();
      if (!state.processing && !anyModalOpen()) els.dropzone.classList.add('dragover');
    });
  });
  ['dragleave', 'drop'].forEach((eventName) => {
    document.addEventListener(eventName, (event) => {
      event.preventDefault();
      els.dropzone.classList.remove('dragover');
    });
  });
  document.addEventListener('drop', (event) => {
    if (state.processing || anyModalOpen()) return;
    const files = Array.from((event.dataTransfer && event.dataTransfer.files) || []);
    if (files.length) processFiles(files);
  });

  els.btnReset.addEventListener('click', () => resetUI());
  els.btnResetBatch.addEventListener('click', () => resetUI());
  els.btnShowClean.addEventListener('click', () => setStage(true));
  els.btnShowOriginal.addEventListener('click', () => setStage(false));

  els.btnSpec.addEventListener('click', () => {
    closeAllModals();
    openModal(els.specModal);
  });
  els.btnCloseSpec.addEventListener('click', () => els.specModal.classList.add('hidden'));

  els.btnHistory.addEventListener('click', () => {
    closeAllModals();
    openModal(els.historyModal);
    loadHistory();
  });
  els.btnCloseHistory.addEventListener('click', () => els.historyModal.classList.add('hidden'));

  els.btnAudit.addEventListener('click', () => {
    closeAllModals();
    openModal(els.auditModal);
    els.auditReport.innerHTML = '<p class="dim-text">Read-only inspection. Choose a file to scan for C2PA, JUMBF, XMP, AI generator tags, and muxer fingerprints.</p>';
  });
  els.btnCloseAudit.addEventListener('click', () => els.auditModal.classList.add('hidden'));
  els.btnAuditPick.addEventListener('click', () => els.auditInput.click());
  els.auditInput.addEventListener('change', () => {
    const file = els.auditInput.files && els.auditInput.files[0];
    els.auditInput.value = '';
    if (file) runAudit(file);
  });

  [els.specModal, els.historyModal, els.auditModal].forEach((modal) => {
    modal.addEventListener('click', (event) => {
      if (event.target === modal) modal.classList.add('hidden');
    });
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (anyModalOpen()) {
      closeAllModals();
    } else if (!state.processing) {
      resetUI();
    }
  });

  async function loadHistory() {
    els.historyList.innerHTML = '<p class="dim-text">Loading...</p>';
    try {
      const data = await apiFetch('/api/history');
      const items = (data && data.items) || [];
      if (!items.length) {
        els.historyList.innerHTML = '<p class="dim-text">No cleaned files yet.</p>';
        return;
      }
      els.historyList.innerHTML = items.map((item) => {
        const verified = Boolean(item.verified_clean);
        return `<div class="history-card">
          <div class="history-card-main">
            <div class="history-card-name">${escapeHtml(item.filename)}</div>
            <div class="history-card-meta">${escapeHtml(item.size || '')} · ${escapeHtml(item.device || 'auto')} · ${escapeHtml(item.mode || '')}</div>
          </div>
          <span class="batch-badge ${verified ? 'good' : 'bad'}">${verified ? 'VERIFIED' : 'RESIDUAL'}</span>
          <a class="history-dl" href="${escapeHtml(item.url)}" download="${escapeHtml(item.filename)}">↓</a>
        </div>`;
      }).join('');
    } catch (error) {
      els.historyList.innerHTML = `<p class="dim-text">${escapeHtml(error.message)}</p>`;
    }
  }

  async function runAudit(file) {
    if (state.auditBusy) return;
    state.auditBusy = true;
    els.auditReport.innerHTML = `<p class="dim-text">Scanning ${escapeHtml(file.name)}...</p>`;
    try {
      const form = new FormData();
      form.append('file', file);
      const audit = await apiFetch('/api/verify', { method: 'POST', body: form });
      renderAudit(audit);
    } catch (error) {
      els.auditReport.innerHTML = `<p class="dim-text">${escapeHtml(error.message)}</p>`;
    } finally {
      state.auditBusy = false;
    }
  }

  function renderAudit(audit) {
    const signatures = audit.signatures || [];
    const suspicious = audit.suspicious_boxes || [];
    const tags = Object.entries(audit.raw_tags || {});
    const contaminated = Boolean(audit.contaminated);
    const scan = audit.scan || {};

    let html = `<div class="audit-report-head">
      <span class="risk-pill ${contaminated ? 'bad' : 'good'}">${escapeHtml(audit.risk_level || 'Unknown')}</span>
      <span class="dim-text">${escapeHtml(audit.format || 'unknown')} · ${formatBytes(audit.size_bytes || 0)}</span>
    </div>
    <div class="verify-grid">
      <div class="verify-cell"><span class="verify-k">SHA-256</span><span class="verify-v" title="${escapeHtml(audit.sha256 || '')}">${escapeHtml(shortHash(audit.sha256))}</span></div>
      <div class="verify-cell"><span class="verify-k">SCANNED</span><span class="verify-v">${formatBytes(scan.bytes || 0)}</span></div>
      <div class="verify-cell"><span class="verify-k">SIGNATURES</span><span class="verify-v ${signatures.length ? 'bad' : 'good'}">${signatures.length}</span></div>
      <div class="verify-cell"><span class="verify-k">SUSPICIOUS BOXES</span><span class="verify-v ${suspicious.length ? 'bad' : 'good'}">${suspicious.length}</span></div>
    </div>
    <p class="dim-text">Scope: ${escapeHtml(scan.scope || 'unknown')}</p>`;

    if (signatures.length) {
      html += `<table class="sig-table"><thead><tr><th>Signature</th><th>Category</th><th>Count</th><th>Offset</th></tr></thead><tbody>`;
      html += signatures.map((sig) => `<tr>
        <td>${escapeHtml(sig.label || sig.key)}</td>
        <td>${escapeHtml(sig.category || '')}</td>
        <td>${sig.count || 1}</td>
        <td>${sig.offset >= 0 ? sig.offset : 'tag'}</td>
      </tr>`).join('');
      html += '</tbody></table>';
    } else {
      html += '<p class="dim-text">No provenance signatures found.</p>';
    }

    if (suspicious.length) {
      html += `<table class="sig-table"><thead><tr><th>Box</th><th>Path</th><th>Offset</th><th>Size</th></tr></thead><tbody>`;
      html += suspicious.map((box) => `<tr>
        <td>${escapeHtml(box.type)}${box.uuid_kind ? ` (${escapeHtml(box.uuid_kind)})` : ''}</td>
        <td>${escapeHtml(box.path || '')}</td>
        <td>${box.offset}</td>
        <td>${box.size}</td>
      </tr>`).join('');
      html += '</tbody></table>';
    }

    if (tags.length) {
      html += `<table class="sig-table"><thead><tr><th>Tag</th><th>Value</th></tr></thead><tbody>`;
      html += tags.slice(0, 40).map(([key, value]) => `<tr>
        <td>${escapeHtml(key)}</td>
        <td>${escapeHtml(value)}</td>
      </tr>`).join('');
      html += '</tbody></table>';
    }

    els.auditReport.innerHTML = html;
  }

  els.btnBatchZip.addEventListener('click', async () => {
    const links = Array.from(els.batchList.querySelectorAll('.batch-dl'));
    const filenames = links.map((link) => link.getAttribute('download')).filter(Boolean);
    if (!filenames.length) return;
    const original = els.btnBatchZip.innerHTML;
    els.btnBatchZip.disabled = true;
    els.btnBatchZip.innerHTML = '<span class="btn-arrow">…</span><span>BUILDING ZIP...</span>';
    try {
      const data = await apiFetch('/api/export-zip', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filenames }),
      });
      const link = document.createElement('a');
      link.href = data.zip_url;
      link.download = data.zip_filename || 'cleaned.zip';
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch (error) {
      alert(error.message || 'ZIP export failed.');
    } finally {
      els.btnBatchZip.disabled = false;
      els.btnBatchZip.innerHTML = original;
    }
  });
});
