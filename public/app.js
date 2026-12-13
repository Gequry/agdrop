(function () {
  'use strict';

  var state = {
    peerId: '',
    room: '',
    me: null,
    peers: [],
    primaryUrl: '',
    qrUrl: '',
    urls: [],
    maxFileMB: 2048,
    selectedTarget: null, // { id, name, deviceLabel } or { id: 'all', name: 'Tum Cihazlar' }
    inbox: [],
    unreadCount: 0,
    activeIncomingFile: null,
    activeIncomingMsg: null,
    uploadQueue: [],
    uploading: false,
    currentUploadXhr: null,
    es: null,
    pollTimer: null,
    reconnectTimer: null,
    reconnectDelay: 1200,
    connected: false
  };

  // --- Yardimci Fonksiyonlar ---

  function $(id) {
    return document.getElementById(id);
  }

  function safeStorageGet(store, key) {
    try {
      return store.getItem(key) || '';
    } catch (e) {
      return '';
    }
  }

  function safeStorageSet(store, key, val) {
    try {
      store.setItem(key, val);
    } catch (e) {}
  }

  function generateId() {
    var chars = 'abcdef0123456789';
    var out = '';
    for (var i = 0; i < 16; i++) {
      out += chars.charAt(Math.floor(Math.random() * chars.length));
    }
    return out;
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return '0 B';
    var units = ['B', 'KB', 'MB', 'GB'];
    var idx = 0;
    var val = bytes;
    while (val >= 1024 && idx < units.length - 1) {
      val = val / 1024;
      idx++;
    }
    return (idx === 0 ? val : val.toFixed(val >= 100 ? 0 : 1)) + ' ' + units[idx];
  }

  function formatTime(ts) {
    var d = new Date(ts || Date.now());
    var h = d.getHours();
    var m = d.getMinutes();
    return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
  }

  function deviceIconSvg(type, size) {
    var s = size || 28;
    if (type === 'phone') {
      return (
        '<svg viewBox="0 0 24 24" width="' + s + '" height="' + s + '" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<rect x="6" y="2" width="12" height="20" rx="2" ry="2"/>' +
        '<line x1="12" y1="18" x2="12.01" y2="18"/>' +
        '</svg>'
      );
    }
    if (type === 'tablet') {
      return (
        '<svg viewBox="0 0 24 24" width="' + s + '" height="' + s + '" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<rect x="4" y="2" width="16" height="20" rx="2" ry="2"/>' +
        '<line x1="12" y1="18" x2="12.01" y2="18"/>' +
        '</svg>'
      );
    }
    return (
      '<svg viewBox="0 0 24 24" width="' + s + '" height="' + s + '" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
      '<rect x="2" y="3" width="20" height="14" rx="2" ry="2"/>' +
      '<line x1="8" y1="21" x2="16" y2="21"/>' +
      '<line x1="12" y1="17" x2="12" y2="21"/>' +
      '</svg>'
    );
  }

  function detectClientDeviceType() {
    var ua = (navigator.userAgent || '').toLowerCase();
    var w = Math.min(window.screen ? window.screen.width : 1024, window.screen ? window.screen.height : 768);
    if (ua.indexOf('ipad') !== -1 || ua.indexOf('tablet') !== -1) return 'tablet';
    if (ua.indexOf('iphone') !== -1 || ua.indexOf('mobile') !== -1 || ua.indexOf('windows phone') !== -1) return 'phone';
    if (ua.indexOf('android') !== -1) return w >= 600 ? 'tablet' : 'phone';
    return 'desktop';
  }

  function apiPostJson(url, payload, cb) {
    var xhr = new XMLHttpRequest();
    xhr.open('POST', url, true);
    xhr.setRequestHeader('Content-Type', 'application/json; charset=utf-8');
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      var data = null;
      try {
        data = JSON.parse(xhr.responseText || '{}');
      } catch (e) {
        data = { ok: false, error: 'Sunucu yaniti okunamadi.' };
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        if (cb) cb(null, data);
      } else {
        if (cb) cb((data && data.error) || ('Hata: ' + xhr.status), data);
      }
    };
    xhr.onerror = function () {
      if (cb) cb('Ağ bağlantısı kurulamadı.', null);
    };
    try {
      xhr.send(JSON.stringify(payload || {}));
    } catch (e) {
      if (cb) cb('İstek gönderilemedi.', null);
    }
  }

  function copyToClipboard(text, okMsg) {
    if (!text) return;
    function fallback() {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      var copied = false;
      try {
        copied = document.execCommand('copy');
      } catch (e) {}
      document.body.removeChild(ta);
      showToast(copied ? (okMsg || 'Kopyalandı') : 'Kopyalama desteklenmiyor', copied ? 'ok' : 'err');
    }

    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        showToast(okMsg || 'Kopyalandı', 'ok');
      }, fallback);
    } else {
      fallback();
    }
  }

  function renderTextWithLinks(container, text) {
    container.innerHTML = '';
    var str = String(text || '');
    var regex = /(https?:\/\/[^\s<>"']+)/gi;
    var lastIndex = 0;
    var match;
    while ((match = regex.exec(str)) !== null) {
      if (match.index > lastIndex) {
        container.appendChild(document.createTextNode(str.slice(lastIndex, match.index)));
      }
      var url = match[0];
      var a = document.createElement('a');
      a.href = url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.appendChild(document.createTextNode(url));
      container.appendChild(a);
      lastIndex = regex.lastIndex;
    }
    if (lastIndex < str.length) {
      container.appendChild(document.createTextNode(str.slice(lastIndex)));
    }
  }

  // --- Bildirimler & Modallar ---

  function showToast(message, type) {
    var container = $('toast-container');
    var el = document.createElement('div');
    el.className = 'toast' + (type === 'ok' ? ' toast-ok' : type === 'err' ? ' toast-err' : '');
    el.appendChild(document.createTextNode(message));
    container.appendChild(el);
    setTimeout(function () {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 3600);
  }

  function openModal(id) {
    var el = $(id);
    if (el) el.className = el.className.replace(/\bhidden\b/g, '').trim();
  }

  function closeModal(id) {
    var el = $(id);
    if (el && el.className.indexOf('hidden') === -1) {
      el.className += ' hidden';
    }
  }

  function closeAllModals() {
    var ids = [
      'modal-send', 'modal-incoming-file', 'modal-incoming-msg',
      'modal-qr', 'modal-inbox', 'modal-rename', 'modal-room'
    ];
    for (var i = 0; i < ids.length; i++) closeModal(ids[i]);
  }

  // --- Canlilik ve Baglanti Durumu ---

  function setStatus(mode, text) {
    var pill = $('status-pill');
    var label = $('status-text');
    pill.className = 'status-pill status-' + mode;
    label.textContent = text;
    state.connected = (mode === 'online');
  }

  function pulseHeartbeat() {
    var dot = $('status-dot');
    if (!dot) return;
    dot.className = 'status-dot beat';
    setTimeout(function () {
      dot.className = 'status-dot';
    }, 260);
  }

  // --- Tema ---

  function applyTheme(theme) {
    var isLight = (theme === 'light');
    document.body.className = isLight ? 'theme-light' : '';
    var sun = $('icon-sun');
    var moon = $('icon-moon');
    if (sun) sun.style.display = isLight ? 'none' : 'inline-block';
    if (moon) moon.style.display = isLight ? 'inline-block' : 'none';
    safeStorageSet(window.localStorage, 'agdrop_theme', isLight ? 'light' : 'dark');
  }

  // --- Arayuz Guncelleme ---

  function sanitizeRoom(raw) {
    return String(raw || '').toLowerCase().replace(/[^a-z0-9_-]/g, '').slice(0, 24);
  }

  function readQueryRoom() {
    var qs = window.location.search || '';
    var m = qs.match(/[?&](?:oda|room)=([^&]+)/i);
    if (!m) return '';
    try {
      return sanitizeRoom(decodeURIComponent(m[1]));
    } catch (e) {
      return sanitizeRoom(m[1]);
    }
  }

  function updateRoomBadge() {
    var lbl = $('room-btn-label');
    if (lbl) {
      lbl.textContent = state.room ? ('Oda: ' + state.room) : 'Oda';
    }
  }

  function updateLanUrls(primaryUrl, friendlyUrl, urls) {
    var host = window.location.hostname || '';
    var isLocal = (host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]');
    var baseUrl = (!isLocal && window.location.origin) ? window.location.origin : (primaryUrl || window.location.origin);
    var suffix = state.room ? ('/?oda=' + encodeURIComponent(state.room)) : '';
    var mainUrl = baseUrl.replace(/\/$/, '') + suffix;
    state.primaryUrl = mainUrl;
    state.qrUrl = mainUrl;

    var list = [mainUrl];
    if (urls && urls.length) {
      for (var i = 0; i < urls.length; i++) {
        var u = urls[i].replace(/\/$/, '') + suffix;
        if (list.indexOf(u) === -1) list.push(u);
      }
    }
    state.urls = list;
    $('empty-lan-url').textContent = state.primaryUrl;
    $('footer-url').textContent = state.primaryUrl;
    $('qr-url-text').textContent = state.primaryUrl;

    var alt = $('qr-alt-urls');
    if (state.urls.length > 1) {
      alt.textContent = 'Alternatif (destekleyen cihazlarda): ' + state.urls.slice(1).join('  •  ');
      alt.className = 'qr-alt-urls';
    } else {
      alt.className = 'qr-alt-urls hidden';
    }
  }

  function updateMeBar(me) {
    state.me = me;
    $('me-name').textContent = me.name;
    $('me-device-label').textContent = me.deviceLabel || 'Yerel Ağ';
    $('me-icon').innerHTML = deviceIconSvg(me.deviceType, 20);
  }

  function renderPeers(peers) {
    state.peers = peers || [];
    var grid = $('peers-grid');
    var empty = $('empty-state');
    var bbar = $('broadcast-bar');

    grid.innerHTML = '';

    if (state.peers.length === 0) {
      empty.className = 'empty-state';
      bbar.className = 'broadcast-bar hidden';
      return;
    }

    empty.className = 'empty-state hidden';
    if (state.peers.length >= 2) {
      $('peer-count').textContent = String(state.peers.length);
      bbar.className = 'broadcast-bar';
    } else {
      bbar.className = 'broadcast-bar hidden';
    }

    for (var i = 0; i < state.peers.length; i++) {
      (function (peer) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'peer-node';
        btn.setAttribute('data-peer-id', peer.id);
        btn.title = peer.name + ' (' + peer.deviceLabel + ') — Tıkla veya dosya sürükle';

        var av = document.createElement('div');
        av.className = 'peer-avatar type-' + (peer.deviceType || 'desktop');
        av.innerHTML = deviceIconSvg(peer.deviceType, 28);

        var nameEl = document.createElement('div');
        nameEl.className = 'peer-name';
        nameEl.appendChild(document.createTextNode(peer.name));

        var subEl = document.createElement('div');
        subEl.className = 'peer-sub';
        subEl.appendChild(document.createTextNode(peer.deviceLabel || peer.ip || 'Cihaz'));

        btn.appendChild(av);
        btn.appendChild(nameEl);
        btn.appendChild(subEl);

        btn.onclick = function () {
          openSendModal(peer, 'file');
        };

        // Masaustu icin dogrudan cihazin ustune dosya surukleyip birakma
        btn.ondragover = function (e) {
          e.preventDefault();
          if (btn.className.indexOf('drag-over') === -1) btn.className += ' drag-over';
        };
        btn.ondragleave = function () {
          btn.className = btn.className.replace(/\bdrag-over\b/g, '').trim();
        };
        btn.ondrop = function (e) {
          e.preventDefault();
          btn.className = btn.className.replace(/\bdrag-over\b/g, '').trim();
          var files = e.dataTransfer && e.dataTransfer.files;
          if (files && files.length > 0) {
            enqueueFiles(peer, files);
          }
        };

        grid.appendChild(btn);
      })(state.peers[i]);
    }
  }

  // --- Gonderme Modali ---

  function setSendTab(tabName) {
    var isFile = (tabName === 'file');
    $('tab-file').className = 'tab-btn' + (isFile ? ' active' : '');
    $('tab-msg').className = 'tab-btn' + (isFile ? '' : ' active');
    $('tab-file').setAttribute('aria-selected', isFile ? 'true' : 'false');
    $('tab-msg').setAttribute('aria-selected', isFile ? 'false' : 'true');
    $('panel-file').className = 'tab-panel' + (isFile ? '' : ' hidden');
    $('panel-msg').className = 'tab-panel' + (isFile ? ' hidden' : '');
    if (!isFile) {
      setTimeout(function () {
        try { $('msg-input').focus(); } catch (e) {}
      }, 40);
    }
  }

  function openSendModal(target, defaultTab) {
    state.selectedTarget = target;
    $('send-modal-title').textContent = target.id === 'all'
      ? 'Tüm Cihazlara Gönder'
      : target.name;
    $('send-modal-sub').textContent = target.id === 'all'
      ? ('Ağdaki ' + state.peers.length + ' cihaza birden gönderilecek')
      : (target.deviceLabel || 'Yerel ağ cihazı');
    $('file-input').value = '';
    setSendTab(defaultTab || 'file');
    openModal('modal-send');
  }

  // --- Dosya Yukleme Kuyrugu (Akisli / Dusuk RAM) ---

  function enqueueFiles(target, fileList) {
    if (!target || !fileList || !fileList.length) return;
    for (var i = 0; i < fileList.length; i++) {
      state.uploadQueue.push({ target: target, file: fileList[i] });
    }
    if (!state.uploading) {
      processNextUpload();
    } else {
      showToast(fileList.length + ' dosya sıraya eklendi.', 'ok');
    }
  }

  function showTransferBar(visible) {
    var bar = $('transfer-bar');
    bar.className = visible ? 'transfer-bar' : 'transfer-bar hidden';
  }

  function processNextUpload() {
    if (state.uploadQueue.length === 0) {
      state.uploading = false;
      state.currentUploadXhr = null;
      showTransferBar(false);
      return;
    }

    state.uploading = true;
    var job = state.uploadQueue.shift();
    var file = job.file;
    var target = job.target;

    var maxBytes = state.maxFileMB * 1024 * 1024;
    if (file.size > maxBytes) {
      showToast('Dosya çok büyük (en fazla ' + state.maxFileMB + ' MB): ' + file.name, 'err');
      processNextUpload();
      return;
    }

    var remainingCount = state.uploadQueue.length;
    var prefix = remainingCount > 0 ? ('(+' + remainingCount + ') ') : '';
    $('transfer-label').textContent = prefix + file.name + ' -> ' + target.name;
    $('transfer-stats').textContent = '0%';
    $('transfer-fill').style.width = '0%';
    showTransferBar(true);

    var url = '/api/upload?from=' + encodeURIComponent(state.peerId) +
      '&to=' + encodeURIComponent(target.id) +
      '&name=' + encodeURIComponent(file.name || 'dosya') +
      '&type=' + encodeURIComponent(file.type || 'application/octet-stream');

    var xhr = new XMLHttpRequest();
    state.currentUploadXhr = xhr;
    var startedAt = Date.now();

    xhr.open('POST', url, true);
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');

    if (xhr.upload) {
      xhr.upload.onprogress = function (ev) {
        if (!ev.lengthComputable || ev.total <= 0) return;
        var pct = Math.min(100, Math.round((ev.loaded / ev.total) * 100));
        var elapsed = (Date.now() - startedAt) / 1000;
        var speedText = '';
        if (elapsed > 0.25 && ev.loaded > 0) {
          speedText = ' • ' + formatBytes(ev.loaded / elapsed) + '/sn';
        }
        $('transfer-fill').style.width = pct + '%';
        $('transfer-stats').textContent = '%' + pct + speedText;
      };
    }

    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      state.currentUploadXhr = null;
      if (xhr.status >= 200 && xhr.status < 300) {
        $('transfer-fill').style.width = '100%';
        showToast('Gönderildi: ' + file.name, 'ok');
      } else if (xhr.status !== 0) {
        var msg = 'Gönderim başarısız.';
        try {
          var parsed = JSON.parse(xhr.responseText || '{}');
          if (parsed && parsed.error) msg = parsed.error;
        } catch (e) {}
        showToast(msg, 'err');
      }
      processNextUpload();
    };

    xhr.onabort = function () {
      state.currentUploadXhr = null;
      showToast('Dosya gönderimi iptal edildi.', 'err');
      processNextUpload();
    };

    xhr.onerror = function () {
      state.currentUploadXhr = null;
      showToast('Ağ hatası: ' + file.name, 'err');
      processNextUpload();
    };

    xhr.send(file);
  }

  // --- Gelen Kutusu & Gelen Olaylar ---

  function updateInboxBadge() {
    var badge = $('inbox-badge');
    if (state.unreadCount > 0) {
      badge.textContent = state.unreadCount > 99 ? '99+' : String(state.unreadCount);
      badge.className = 'badge';
    } else {
      badge.className = 'badge hidden';
    }
  }

  function pushInboxItem(item) {
    state.inbox.unshift(item);
    if (state.inbox.length > 50) state.inbox.pop();
    state.unreadCount += 1;
    updateInboxBadge();
  }

  function renderInbox() {
    var list = $('inbox-list');
    list.innerHTML = '';
    if (state.inbox.length === 0) {
      var empty = document.createElement('div');
      empty.className = 'inbox-empty';
      empty.textContent = 'Henüz gelen mesaj veya dosya yok.';
      list.appendChild(empty);
      return;
    }

    for (var i = 0; i < state.inbox.length; i++) {
      (function (item) {
        var card = document.createElement('div');
        card.className = 'inbox-item';

        var top = document.createElement('div');
        top.className = 'inbox-item-top';
        var who = document.createElement('strong');
        who.appendChild(document.createTextNode(item.fromName + (item.broadcast ? ' (Herkese)' : '')));
        var when = document.createElement('span');
        when.appendChild(document.createTextNode(formatTime(item.ts)));
        top.appendChild(who);
        top.appendChild(when);
        card.appendChild(top);

        var body = document.createElement('div');
        body.className = 'inbox-item-body';
        var actions = document.createElement('div');
        actions.className = 'inbox-item-actions';

        if (item.kind === 'file') {
          body.appendChild(document.createTextNode('Dosya: ' + item.filename + ' (' + formatBytes(item.size) + ')'));
          var dl = document.createElement('a');
          dl.className = 'btn btn-sm btn-primary';
          dl.href = '/api/download/' + encodeURIComponent(item.id) + '?peer=' + encodeURIComponent(state.peerId);
          dl.setAttribute('download', item.filename);
          dl.textContent = 'İndir';
          actions.appendChild(dl);
        } else {
          renderTextWithLinks(body, item.text);
          var cp = document.createElement('button');
          cp.type = 'button';
          cp.className = 'btn btn-sm btn-secondary';
          cp.textContent = 'Kopyala';
          cp.onclick = function () {
            copyToClipboard(item.text, 'Mesaj kopyalandı');
          };
          actions.appendChild(cp);
        }

        card.appendChild(body);
        card.appendChild(actions);
        list.appendChild(card);
      })(state.inbox[i]);
    }
  }

  function handleIncomingFile(offer) {
    pushInboxItem({
      kind: 'file',
      id: offer.id,
      fromId: offer.fromId,
      fromName: offer.fromName,
      broadcast: offer.broadcast,
      filename: offer.filename,
      size: offer.size,
      ts: offer.ts
    });

    state.activeIncomingFile = offer;
    $('inc-file-sender').textContent = offer.fromName + (offer.broadcast ? ' (tüm ağa gönderdi)' : ' size dosya gönderdi');
    $('inc-file-name').textContent = offer.filename;
    $('inc-file-size').textContent = formatBytes(offer.size);
    var dlBtn = $('btn-download-file');
    dlBtn.href = '/api/download/' + encodeURIComponent(offer.id) + '?peer=' + encodeURIComponent(state.peerId);
    dlBtn.setAttribute('download', offer.filename);
    openModal('modal-incoming-file');
  }

  function handleIncomingMessage(msg) {
    pushInboxItem({
      kind: 'message',
      id: msg.id,
      fromId: msg.fromId,
      fromName: msg.fromName,
      broadcast: msg.broadcast,
      text: msg.text,
      ts: msg.ts
    });

    state.activeIncomingMsg = msg;
    $('inc-msg-sender').textContent = msg.fromName + ' • ' + formatTime(msg.ts) + (msg.broadcast ? ' (Herkese)' : '');
    renderTextWithLinks($('inc-msg-body'), msg.text);
    openModal('modal-incoming-msg');
  }

  function handleServerEvent(eventName, data) {
    if (!data) return;
    if (eventName === 'peers') {
      renderPeers(data.peers || []);
    } else if (eventName === 'heartbeat') {
      pulseHeartbeat();
    } else if (eventName === 'file_offer') {
      handleIncomingFile(data);
    } else if (eventName === 'message') {
      handleIncomingMessage(data);
    } else if (eventName === 'transfer_ack') {
      if (data.status === 'downloaded') {
        showToast(data.byName + ' dosyayı indirdi: ' + data.filename, 'ok');
      } else if (data.status === 'declined') {
        showToast(data.byName + ' dosyayı reddetti: ' + data.filename, 'err');
      }
    }
  }

  // --- Baglanti Katmani (SSE + Eski Tarayici Polling Yedegi) ---

  function stopTransport() {
    if (state.es) {
      try { state.es.close(); } catch (e) {}
      state.es = null;
    }
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function scheduleReconnect() {
    stopTransport();
    if (state.reconnectTimer) return;
    setStatus('connecting', 'Yeniden bağlanıyor...');
    var delay = state.reconnectDelay;
    state.reconnectDelay = Math.min(4500, Math.round(state.reconnectDelay * 1.5));
    state.reconnectTimer = setTimeout(function () {
      state.reconnectTimer = null;
      connectAndRegister();
    }, delay);
  }

  function startSse() {
    stopTransport();
    var es = new EventSource('/api/events?id=' + encodeURIComponent(state.peerId));
    state.es = es;

    es.onopen = function () {
      state.reconnectDelay = 1200;
      setStatus('online', 'Canlı');
      pulseHeartbeat();
    };

    var events = ['peers', 'heartbeat', 'file_offer', 'message', 'transfer_ack'];
    for (var i = 0; i < events.length; i++) {
      (function (evName) {
        es.addEventListener(evName, function (e) {
          try {
            handleServerEvent(evName, JSON.parse(e.data || '{}'));
          } catch (err) {}
        });
      })(events[i]);
    }

    es.onerror = function () {
      scheduleReconnect();
    };
  }

  function startPollingFallback() {
    stopTransport();
    setStatus('online', 'Canlı (Uyumlu)');
    state.pollTimer = setInterval(function () {
      var xhr = new XMLHttpRequest();
      xhr.open('GET', '/api/poll?id=' + encodeURIComponent(state.peerId) + '&_=' + Date.now(), true);
      xhr.onreadystatechange = function () {
        if (xhr.readyState !== 4) return;
        if (xhr.status === 200) {
          try {
            var res = JSON.parse(xhr.responseText || '{}');
            if (res.ok) {
              pulseHeartbeat();
              renderPeers(res.peers || []);
              var evs = res.events || [];
              for (var i = 0; i < evs.length; i++) {
                handleServerEvent(evs[i].event, evs[i].data);
              }
            }
          } catch (e) {}
        } else {
          scheduleReconnect();
        }
      };
      xhr.onerror = function () {
        scheduleReconnect();
      };
      xhr.send();
    }, 2200);
  }

  function connectAndRegister() {
    setStatus('connecting', 'Bağlanıyor...');
    var savedName = safeStorageGet(window.localStorage, 'agdrop_name');
    apiPostJson('/api/register', {
      id: state.peerId,
      name: savedName,
      room: state.room,
      deviceType: detectClientDeviceType()
    }, function (err, data) {
      if (err || !data || !data.ok) {
        scheduleReconnect();
        return;
      }
      state.maxFileMB = data.maxFileMB || 2048;
      state.room = (data.room !== undefined) ? data.room : state.room;
      updateRoomBadge();
      updateMeBar(data.me);
      updateLanUrls(data.primaryUrl, data.friendlyUrl, data.urls);
      renderPeers(data.peers || []);
      state.reconnectDelay = 1200;

      if (typeof window.EventSource === 'function') {
        startSse();
      } else {
        startPollingFallback();
      }
    });
  }

  // --- Olay Dinleyicileri ---

  function bindEvents() {
    // Modal kapatma dugmeleri ve arkaplan tiklamasi
    var closeBtns = document.querySelectorAll('[data-close]');
    for (var i = 0; i < closeBtns.length; i++) {
      (function (btn) {
        btn.onclick = function () {
          closeModal(btn.getAttribute('data-close'));
        };
      })(closeBtns[i]);
    }

    var backdrops = document.querySelectorAll('.modal-backdrop');
    for (var j = 0; j < backdrops.length; j++) {
      (function (bd) {
        bd.onclick = function (e) {
          if (e.target === bd) closeModal(bd.id);
        };
      })(backdrops[j]);
    }

    document.onkeydown = function (e) {
      e = e || window.event;
      if (e.keyCode === 27) closeAllModals();
    };

    // Tema degistir
    $('btn-theme').onclick = function () {
      var isLight = document.body.className.indexOf('theme-light') !== -1;
      applyTheme(isLight ? 'dark' : 'light');
    };

    // Ozel oda modali
    function switchRoom(code) {
      state.room = sanitizeRoom(code);
      safeStorageSet(window.sessionStorage, 'agdrop_room', state.room);
      updateRoomBadge();
      closeModal('modal-room');
      stopTransport();
      connectAndRegister();
      showToast(state.room ? ('Odaya girildi: ' + state.room) : 'Aynı Ağ moduna dönüldü', 'ok');
    }

    $('btn-room').onclick = function () {
      $('room-input').value = state.room || '';
      openModal('modal-room');
      setTimeout(function () {
        try { $('room-input').focus(); $('room-input').select(); } catch (e) {}
      }, 40);
    };

    $('room-form').onsubmit = function (e) {
      e.preventDefault();
      switchRoom($('room-input').value);
    };

    $('btn-room-random').onclick = function () {
      var num = String(Math.floor(100000 + Math.random() * 900000));
      $('room-input').value = num;
      switchRoom(num);
    };

    $('btn-room-leave').onclick = function () {
      switchRoom('');
    };

    // Gelen kutusu
    $('btn-inbox').onclick = function () {
      state.unreadCount = 0;
      updateInboxBadge();
      renderInbox();
      openModal('modal-inbox');
    };

    $('btn-clear-inbox').onclick = function () {
      state.inbox = [];
      state.unreadCount = 0;
      updateInboxBadge();
      renderInbox();
    };

    // QR Kod modali
    function openQrModal() {
      var showUrl = state.primaryUrl || window.location.origin;
      var scanUrl = state.qrUrl || showUrl;
      $('qr-url-text').textContent = showUrl;
      $('qr-img').src = '/api/qr.svg?url=' + encodeURIComponent(scanUrl);
      openModal('modal-qr');
    }

    $('btn-qr').onclick = openQrModal;
    $('btn-empty-qr').onclick = openQrModal;
    $('btn-copy-url').onclick = function () {
      copyToClipboard(state.primaryUrl, 'Ağ adresi kopyalandı');
    };
    $('btn-qr-copy').onclick = function () {
      copyToClipboard(state.primaryUrl, 'Ağ adresi kopyalandı');
    };

    // Tum cihazlara gonder
    $('btn-broadcast').onclick = function () {
      openSendModal({ id: 'all', name: 'Tüm Cihazlar', deviceLabel: 'Toplu gönderim' }, 'file');
    };

    // Ad degistir
    $('btn-rename').onclick = function () {
      $('rename-input').value = state.me ? state.me.name : '';
      openModal('modal-rename');
      setTimeout(function () {
        try { $('rename-input').focus(); $('rename-input').select(); } catch (e) {}
      }, 40);
    };

    $('rename-form').onsubmit = function (e) {
      e.preventDefault();
      var newName = ($('rename-input').value || '').trim();
      if (!newName) return;
      apiPostJson('/api/rename', { id: state.peerId, name: newName }, function (err, data) {
        if (err || !data || !data.ok) {
          showToast(err || 'İsim değiştirilemedi.', 'err');
          return;
        }
        safeStorageSet(window.localStorage, 'agdrop_name', data.me.name);
        updateMeBar(data.me);
        closeModal('modal-rename');
        showToast('Cihaz adı güncellendi: ' + data.me.name, 'ok');
      });
    };

    // Gonderme modali sekmeleri
    $('tab-file').onclick = function () { setSendTab('file'); };
    $('tab-msg').onclick = function () { setSendTab('msg'); };

    // Dosya secme ve dropzone
    $('file-input').onchange = function () {
      var files = this.files;
      if (files && files.length > 0 && state.selectedTarget) {
        closeModal('modal-send');
        enqueueFiles(state.selectedTarget, files);
      }
    };

    var dz = $('dropzone');
    dz.ondragover = function (e) {
      e.preventDefault();
      if (dz.className.indexOf('drag-over') === -1) dz.className += ' drag-over';
    };
    dz.ondragleave = function () {
      dz.className = dz.className.replace(/\bdrag-over\b/g, '').trim();
    };
    dz.ondrop = function (e) {
      e.preventDefault();
      dz.className = dz.className.replace(/\bdrag-over\b/g, '').trim();
      var files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length > 0 && state.selectedTarget) {
        closeModal('modal-send');
        enqueueFiles(state.selectedTarget, files);
      }
    };

    // Mesaj gonderme
    function submitMessage() {
      var input = $('msg-input');
      var text = (input.value || '').trim();
      if (!text || !state.selectedTarget) return;
      var btn = $('btn-send-msg');
      btn.disabled = true;
      apiPostJson('/api/message', {
        from: state.peerId,
        to: state.selectedTarget.id,
        text: text
      }, function (err) {
        btn.disabled = false;
        if (err) {
          showToast(err, 'err');
          return;
        }
        input.value = '';
        closeModal('modal-send');
        showToast('Mesaj gönderildi: ' + state.selectedTarget.name, 'ok');
      });
    }

    $('msg-form').onsubmit = function (e) {
      e.preventDefault();
      submitMessage();
    };

    $('msg-input').onkeydown = function (e) {
      e = e || window.event;
      if (e.keyCode === 13 && !e.shiftKey) {
        e.preventDefault();
        submitMessage();
      }
    };

    // Aktif yukleme iptal
    $('btn-cancel-upload').onclick = function () {
      state.uploadQueue = [];
      if (state.currentUploadXhr) {
        state.currentUploadXhr.abort();
      }
    };

    // Gelen dosya indir / reddet
    $('btn-download-file').onclick = function () {
      closeModal('modal-incoming-file');
      showToast('İndirme başlatıldı...', 'ok');
    };

    $('btn-decline-file').onclick = function () {
      if (state.activeIncomingFile) {
        apiPostJson('/api/decline', {
          transferId: state.activeIncomingFile.id,
          peerId: state.peerId
        });
      }
      state.activeIncomingFile = null;
      closeModal('modal-incoming-file');
    };

    // Gelen mesaj kopyala / yanitla
    $('btn-copy-msg').onclick = function () {
      if (state.activeIncomingMsg) {
        copyToClipboard(state.activeIncomingMsg.text, 'Mesaj kopyalandı');
      }
    };

    $('btn-reply-msg').onclick = function () {
      var msg = state.activeIncomingMsg;
      closeModal('modal-incoming-msg');
      if (!msg) return;
      var target = null;
      for (var i = 0; i < state.peers.length; i++) {
        if (state.peers[i].id === msg.fromId) {
          target = state.peers[i];
          break;
        }
      }
      if (!target) {
        showToast('Gönderen cihaz artık çevrimdışı.', 'err');
        return;
      }
      openSendModal(target, 'msg');
    };

    // Sayfadan cikarken cihazi temiz sekilde dusur
    function sendLeave() {
      if (!state.peerId) return;
      var payload = JSON.stringify({ id: state.peerId });
      if (navigator.sendBeacon) {
        try {
          navigator.sendBeacon('/api/leave', new Blob([payload], { type: 'application/json' }));
          return;
        } catch (e) {}
      }
      try {
        var xhr = new XMLHttpRequest();
        xhr.open('POST', '/api/leave', false);
        xhr.setRequestHeader('Content-Type', 'application/json');
        xhr.send(payload);
      } catch (e) {}
    }

    if (window.addEventListener) {
      window.addEventListener('pagehide', sendLeave);
      window.addEventListener('beforeunload', sendLeave);
      window.addEventListener('online', function () {
        if (!state.connected) connectAndRegister();
      });
      document.addEventListener('visibilitychange', function () {
        if (!document.hidden && !state.connected) {
          connectAndRegister();
        }
      });
    }
  }

  // --- Baslangic ---

  function init() {
    var savedTheme = safeStorageGet(window.localStorage, 'agdrop_theme');
    applyTheme(savedTheme === 'light' ? 'light' : 'dark');

    state.peerId = safeStorageGet(window.sessionStorage, 'agdrop_peer_id');
    if (!state.peerId) {
      state.peerId = generateId();
      safeStorageSet(window.sessionStorage, 'agdrop_peer_id', state.peerId);
    }

    var qRoom = readQueryRoom();
    state.room = qRoom || safeStorageGet(window.sessionStorage, 'agdrop_room');
    if (qRoom) safeStorageSet(window.sessionStorage, 'agdrop_room', qRoom);
    updateRoomBadge();

    bindEvents();

    if (window.location.protocol === 'file:') {
      setStatus('offline', 'Sunucu gerekli');
      $('me-name').textContent = 'baslat.bat ile açın';
      showToast('Lütfen index.html dosyasını doğrudan açmayın; baslat.bat ile sunucuyu başlatın.', 'err');
      return;
    }

    connectAndRegister();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
