// SYSAI UI: source switch, upload with progress, microphone toggle, live status.
(function () {
  const form = document.getElementById('upload-form');
  if (form) {
    const input = document.getElementById('file'), drop = document.getElementById('drop'), text = document.getElementById('drop-text');
    const error = document.getElementById('upload-error'), placeholder = text.innerHTML;
    let uploading = false;
    const showError = message => {
      error.textContent = message;
      error.classList.remove('hidden');
      error.focus();
    };
    const validate = () => {
      const file = input.files[0];
      if (!file) return 'Выберите аудиофайл';
      const ext = '.' + file.name.split('.').pop().toLowerCase();
      if (!input.accept.split(',').includes(ext)) return 'Неподдерживаемый формат. Выберите аудиофайл: ' + input.accept;
      if (file.size > Number(input.dataset.maxMb) * 1048576) return 'Файл больше ' + input.dataset.maxMb + ' МБ. Выберите запись меньшего размера.';
      return '';
    };
    // file / microphone switch
    document.querySelectorAll('#src-switch input').forEach(r => r.addEventListener('change', () => {
      document.querySelectorAll('.pane').forEach(p => p.classList.toggle('on', p.dataset.pane === r.value));
      input.required = r.value === 'file';
      history.replaceState(null, '', '?source=' + r.value);
    }));
    const show = () => {
      error.classList.add('hidden');
      if (!input.files[0]) { text.innerHTML = placeholder; return; }
      const name = document.createElement('b'), size = document.createElement('small');
      name.textContent = input.files[0].name;
      size.className = 'muted';
      size.textContent = (input.files[0].size / 1048576).toFixed(1) + ' МБ';
      text.replaceChildren(name, document.createElement('br'), size);
      const message = validate();
      if (message) showError(message);
    };
    input.addEventListener('change', show);
    ['dragover', 'dragenter'].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.add('over'); }));
    ['dragleave', 'drop'].forEach(e => drop.addEventListener(e, () => drop.classList.remove('over')));
    drop.addEventListener('drop', ev => { ev.preventDefault(); input.files = ev.dataTransfer.files; show(); });
    form.addEventListener('submit', ev => {
      if (uploading) { ev.preventDefault(); return; }
      const target = (ev.submitter && ev.submitter.getAttribute('formaction')) || form.getAttribute('action');
      if (target !== '/upload') return; // demo / microphone simulation: normal submit
      ev.preventDefault();
      const message = validate();
      if (message) { showError(message); return; }
      const bar = document.getElementById('up-progress'), btn = document.getElementById('upload-btn');
      error.classList.add('hidden');
      uploading = true;
      bar.firstElementChild.style.width = '0%';
      bar.classList.remove('hidden'); btn.disabled = true; btn.textContent = 'Загрузка…';
      const failed = message => {
        uploading = false;
        bar.classList.add('hidden');
        btn.disabled = false;
        btn.textContent = 'Загрузить и обработать';
        showError(message);
      };
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/upload');
      xhr.setRequestHeader('Accept', 'application/json');
      xhr.upload.onprogress = e => { if (e.lengthComputable) bar.firstElementChild.style.width = (100 * e.loaded / e.total) + '%'; };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 400) { location = xhr.responseURL; return; }
        let message = 'Не удалось загрузить запись. Попробуйте ещё раз.';
        try {
          const detail = JSON.parse(xhr.responseText).detail;
          if (typeof detail === 'string') message = detail;
        } catch (e) { }
        failed(message);
      };
      xhr.onerror = () => failed('Ошибка сети. Проверьте соединение и попробуйте ещё раз.');
      xhr.onabort = () => failed('Загрузка прервана. Попробуйте ещё раз.');
      xhr.send(new FormData(form));
    });
  }
  const mic = document.getElementById('mic-toggle');
  if (mic) mic.addEventListener('change', async () => {
    const r = await fetch('/settings/mic', { method: 'POST', headers: { 'content-type': 'application/json', accept: 'application/json' }, body: JSON.stringify({ on: mic.checked }) });
    if (r.ok) location.reload(); else { mic.checked = !mic.checked; alert('Не удалось сохранить'); }
  });
  const pill = document.getElementById('status-pill');
  const dialogues = document.getElementById('employee-dialogues');
  const board = document.getElementById('progressboard');
  let editing = false;
  document.querySelectorAll('form[action$="/save"] input, form[action$="/save"] textarea, form[action$="/save"] select').forEach(el => el.addEventListener('input', () => { editing = true; }));
  if (pill && !board && (dialogues || ['queued', 'transcribing', 'analyzing', 'sending', 'delivery_queued', 'delivery_retry'].includes(pill.dataset.status))) {
    const tick = async () => {
      try {
        const r = await fetch('/meetings/' + pill.dataset.id + '/status', { headers: { accept: 'application/json' } });
        const j = await r.json();
        if (!editing && (j.status !== pill.dataset.status || (dialogues && JSON.stringify(j.dialogue_version) !== JSON.stringify(JSON.parse(dialogues.dataset.version))))) return location.reload();
        document.getElementById('progress').textContent = j.progress;
      } catch (e) { }
      setTimeout(tick, 3000);
    };
    setTimeout(tick, 3000);
  }
  let boardVersion, refreshing = false;
  document.addEventListener('sysai:board-update', async event => {
    if (!pill) return;
    const meeting = event.detail.meeting;
    pill.textContent = meeting.label;
    const colors = { error: 'red', delivery_failed: 'red', done: 'green', ready: 'green', awaiting_approval: 'amber', delivery_retry: 'amber', rejected: 'gray' };
    pill.className = 'pill ' + (colors[meeting.status] || 'blue');
    pill.dataset.status = meeting.status;
    document.getElementById('progress').textContent = meeting.progress;
    if (boardVersion !== event.detail.version && !refreshing) {
      refreshing = true;
      try {
        const response = await fetch(location.pathname, { headers: { accept: 'text/html' } });
        if (response.ok) {
          const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
          ['employee-dialogues', 'delivery-region', 'versions-region', 'meeting-live-status', ...(!editing ? ['report-editor'] : [])].forEach(id => {
            const current = document.getElementById(id), updated = doc.getElementById(id);
            if (current && updated && !current.contains(document.activeElement)) {
              const open = [...current.querySelectorAll('details[open]')].map(el => el.id);
              current.replaceWith(updated);
              if (id === 'report-editor') updated.querySelectorAll('input,textarea,select').forEach(el => el.addEventListener('input', () => { editing = true; }));
              open.forEach(detail => { const el = document.getElementById(detail); if (el) el.open = true; });
              document.dispatchEvent(new CustomEvent('sysai:region-updated', { detail: { id } }));
            }
          });
          openDialogue();
        }
      } catch (_) { }
      finally { refreshing = false; }
    }
    boardVersion = event.detail.version;
  });
  function openDialogue() {
    if (!location.hash.startsWith('#dialogue-')) return;
    const target = document.getElementById(location.hash.slice(1));
    if (target?.tagName === 'DETAILS') target.open = true;
  }
  window.addEventListener('hashchange', openDialogue);
  openDialogue();
})();

// TicNote tab: light up while a device recording is being taken, list the latest ones
(function () {
  const pane = document.getElementById('ticnote-pane');
  if (!pane) return;
  const card = document.getElementById('tn-card'), state = document.getElementById('tn-state'), hint = document.getElementById('tn-hint');
  const last = document.getElementById('tn-last'), recent = document.getElementById('tn-recent'), scan = document.getElementById('tn-scan');
  const tab = document.querySelector('#src-switch input[value="ticnote"]').closest('label');
  const TEXT = {
    off: ['Режим TicNote выключен', 'Включите режим и вставьте ключ в настройках.'],
    nokey: ['Нет ключа TicNote', 'Вставьте AppKey в настройках.'],
    waiting: ['Ждём запись с TicNote', 'Нажмите кнопку на устройстве в начале совещания и стоп в конце. Запись сама попадёт сюда и пойдёт в отчёт.'],
    busy: ['Забираю запись с TicNote', 'Запись уже у нас: расшифровка и отчёт идут сами.'],
  };
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; };
  const render = data => {
    let mode = data.mode;
    if (mode === 'waiting' && data.last_error) mode = 'error';
    card.dataset.mode = mode;
    tab.classList.toggle('tn-busy', mode === 'busy');
    const [title, text] = mode === 'error' ? ['TicNote не отвечает', data.last_error] : TEXT[mode];
    state.textContent = title;
    hint.textContent = text;
    scan.disabled = !(data.enabled && data.has_key);
    last.textContent = data.last_scan_at ? 'Проверено в ' + new Date(data.last_scan_at * 1000).toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit'}) : '';
    recent.replaceChildren(...data.recent.map(r => {
      const row = el('div', 'tn-row'), left = el('div'), right = el('div', 'tn-actions');
      const name = el(r.meeting_id ? 'a' : 'b', '', r.title);
      if (r.meeting_id) name.href = '/meetings/' + r.meeting_id;
      left.append(name, el('small', 'muted', r.error || r.progress || ''));
      right.append(el('span', 'pill ' + r.color, r.label));
      const act = (action, text, cls, ask) => {
        const b = el('button', 'btn sm ' + cls, text); b.type = 'button';
        b.addEventListener('click', () => {
          if (ask && !confirm(ask)) return;
          b.disabled = true;
          fetch('/ticnote/imports/' + encodeURIComponent(r.record_id) + '/' + action, {method: 'POST'})
            .then(res => res.ok ? null : res.json().then(j => alert(j.detail || 'Не получилось')))
            .finally(() => setTimeout(poll, 1500));
        });
        right.append(b);
      };
      if (r.can_stop) act('stop', 'Остановить', 'danger', 'Остановить эту запись? Потом её можно повторить.');
      if (r.can_retry) act('retry', 'Повторить', '');
      row.append(left, right);
      return row;
    }));
  };
  let timer;
  const poll = () => fetch('/ticnote/status', {headers: {Accept: 'application/json'}})
    .then(r => r.ok ? r.json() : null).then(d => { if (d) render(d); }).catch(() => {})
    .finally(() => { clearTimeout(timer); timer = setTimeout(poll, card.dataset.mode === 'busy' ? 5000 : 15000); });
  scan.addEventListener('click', () => {
    scan.disabled = true; last.textContent = 'Проверяю…';
    fetch('/ticnote/scan', {method: 'POST'}).finally(() => setTimeout(poll, 3000));
  });
  poll();
})();

// TicNote card on the dashboard: the same light as on the TicNote tab
(function () {
  const card = document.getElementById('tn-dash');
  if (!card) return;
  const text = document.getElementById('tn-dash-text');
  const TEXT = {
    off: 'Режим выключен · включить в настройках',
    nokey: 'Нет ключа TicNote · вставьте AppKey в настройках',
    waiting: 'Ждём запись: нажмите кнопку на устройстве — после стопа запись придёт сама',
    busy: 'Забираю запись с TicNote — расшифровка и отчёт идут сами',
  };
  let timer;
  const poll = () => fetch('/ticnote/status', {headers: {Accept: 'application/json'}})
    .then(r => r.ok ? r.json() : null)
    .then(d => {
      if (!d) return;
      const mode = d.mode === 'waiting' && d.last_error ? 'error' : d.mode;
      card.dataset.mode = mode;
      text.textContent = mode === 'error' ? 'TicNote не отвечает: ' + d.last_error : TEXT[mode];
    }).catch(() => {})
    .finally(() => { clearTimeout(timer); timer = setTimeout(poll, card.dataset.mode === 'busy' ? 5000 : 15000); });
  poll();
})();

// Тема: светлая или тёмная. Выбор помним и в localStorage, и в cookie — cookie нужна серверу, чтобы страница
// отрисовалась сразу в нужной теме и не мигала на первой загрузке.
(function () {
  const btns = document.querySelectorAll('[data-theme-tog]');
  if (!btns.length) return;
  const flip = () => {
    const now = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    const next = now === 'light' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('sysai_theme', next); } catch (e) { /* приватный режим — обойдёмся без памяти */ }
    document.cookie = 'sysai_theme=' + next + '; path=/; max-age=31536000; samesite=lax';
  };
  // Кнопок две: в боковом меню (видна на большом экране) и в верхней панели (на телефоне).
  btns.forEach((btn) => btn.addEventListener('click', flip));
})();

// Быстрый выбор в группе чипов: «Всех», «Никого», «Будни»… Кнопка с data-pick-set="all|none|0,1,2"
// и data-pick-for="имя поля" отмечает нужные галочки в своей форме.
document.addEventListener('click', (event) => {
  const btn = event.target.closest('[data-pick-set]');
  if (!btn) return;
  const scope = btn.closest('form') || document;
  const want = btn.dataset.pickSet;
  const values = want === 'all' || want === 'none' ? null : want.split(',');
  scope.querySelectorAll(`input[name="${btn.dataset.pickFor}"]:not(:disabled)`).forEach((box) => {
    box.checked = values ? values.includes(box.value) : want === 'all';
    box.dispatchEvent(new Event('change', { bubbles: true }));
  });
});
