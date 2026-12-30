<style>
#falconbackup td, #falconbackup th { vertical-align: middle; }
#falconbackup .falconbackup-wrap { overflow-wrap: anywhere; min-width: 7rem; }
</style>

<div id="falconbackup" class="container-fluid">
  <h2>Controller Backup</h2>
  <p class="text-muted">Backs up the configuration of Falcon V4/V5 and Genius controllers, and the channel inputs and outputs of FPP systems, including those behind another FPP. It only reads from them.</p>

  <div class="d-flex flex-wrap gap-2 align-items-center mb-3">
    <button id="falconbackupAll" class="buttons btn-success">Back up all</button>
    <button id="falconbackupFind" class="buttons">Find controllers</button>
    <a id="falconbackupZip" class="buttons d-none" href="api/plugin/fpp-plugin-falconbackup/latest.zip">Download latest (zip)</a>
  </div>

  <div id="falconbackupSummary" class="fw-bold" role="status">Loading&hellip;</div>
  <div class="progress my-2 d-none" id="falconbackupProgress" style="height:.5rem"><div class="progress-bar" id="falconbackupBar"></div></div>
  <ul id="falconbackupNotes" class="text-muted small my-2"></ul>
  <div id="falconbackupOut"></div>

  <h3>Add by address</h3>
  <p class="text-muted small mb-2">Only needed if a controller isn't found. If it is behind another FPP, it must be on that FPP's Proxies page.</p>
  <form id="falconbackupAdd" class="d-flex flex-wrap gap-2 align-items-center">
    <input id="falconbackupIp" class="form-control w-auto" placeholder="Controller address" aria-label="Controller address" required>
    <input id="falconbackupVia" class="form-control w-auto" placeholder="Behind FPP (optional)" aria-label="Address of the FPP it is behind" list="falconbackupFpps">
    <datalist id="falconbackupFpps"></datalist>
    <button class="buttons" type="submit">Add</button>
  </form>
</div>

<script>
(function () {
  var API = 'api/plugin/fpp-plugin-falconbackup/';
  var LOOK = { ok: ['text-bg-success', 'OK'], warn: ['text-bg-warning', 'Partial'], error: ['text-bg-danger', 'Problem'] };
  var KIND = { falcon: 'Falcon', genius: 'Genius', fpp: 'FPP' };
  var timer = null, open = {};

  function byId(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
    });
  }
  function toggle(id, on) { byId(id).classList.toggle('d-none', !on); }
  function stamp(s) { return s.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)$/, '$1-$2-$3 $4:$5:$6'); }
  function button(act, c, text, more) {
    return '<button class="buttons btn-sm" data-act="' + act + '" data-id="' + esc(c.id) + '"' + (more || '') + '>' + text + '</button>';
  }

  function row(c, busy) {
    var look = LOOK[c.result] || ['text-bg-secondary', 'Not backed up'];
    var url = c.local ? 'index.php' : c.via ? 'http://' + c.via + '/proxy/' + c.ip + '/' : 'http://' + c.ip + '/';
    var n = c.backups.length, off = busy ? ' disabled' : '';
    var html = '<tr><td class="falconbackup-wrap"><a href="' + esc(url) + '" target="_blank">' + esc(c.name) + '</a>' +
      '<div class="small text-muted">' + (KIND[c.kind || 'falcon']) + ' \u00b7 ' + (c.local ? 'This FPP' : esc(c.ip)) + (c.via ? ' behind ' + esc(c.via_name) : '') + '<br>' + esc(c.firmware) + '</div></td>' +
      '<td class="falconbackup-wrap"><span class="badge ' + look[0] + '">' + look[1] + '</span>' +
      '<div class="small text-muted">' + esc(c.message) + (c.checked ? '<br>Last read ' + new Date(c.checked * 1000).toLocaleString() : '') + '</div></td>' +
      '<td><div class="d-flex flex-wrap gap-1">' + button('backup', c, 'Back up', off) +
      (n ? button('toggle', c, n + (n === 1 ? ' backup' : ' backups')) : '') + button('remove', c, 'Remove', off) + '</div></td></tr>';
    if (n && open[c.id]) {
      html += '<tr><td colspan="3"><ul class="list-unstyled mb-0">' + c.backups.map(function (b) {
        return '<li class="d-flex flex-wrap gap-2 align-items-center mb-1"><a href="' + API + 'download?id=' + encodeURIComponent(c.id) +
          '&amp;file=' + encodeURIComponent(b.file) + '">' + esc(stamp(b.stamp)) + '</a><span class="small text-muted">' +
          (b.size < 1048576 ? Math.max(1, Math.round(b.size / 1024)) + ' KB' : (b.size / 1048576).toFixed(1) + ' MB') + '</span>' + button('delete', c, 'Delete', ' data-file="' + esc(b.file) + '"' + off) + '</li>';
      }).join('') + '</ul></td></tr>';
    }
    return html;
  }

  function summary(st) {
    if (st.state === 'running') return st.step + '\u2026 ' + (st.total ? st.done + ' of ' + st.total : '');
    if (st.state === 'failed') return 'The last run failed. ' + st.message;
    var n = st.controllers.length;
    if (!n) return st.state === 'idle' ? 'Press Back up all to find and back up your controllers.' : 'Nothing found.';
    var bad = st.controllers.filter(function (c) { return c.result === 'error'; }).length;
    return n + (n === 1 ? ' device' : ' devices') + (bad ? ', ' + bad + ' with a problem' : '');
  }

  var last = null;
  function show(st) {
    last = st;
    var busy = st.state === 'running';
    byId('falconbackupAll').disabled = byId('falconbackupFind').disabled = busy;
    byId('falconbackupAdd').querySelector('button').disabled = busy;
    toggle('falconbackupProgress', busy);
    toggle('falconbackupZip', !busy && st.controllers.some(function (c) { return c.backups.length; }));
    byId('falconbackupBar').style.width = (st.total ? Math.round(100 * st.done / st.total) : 0) + '%';
    byId('falconbackupSummary').textContent = summary(st);
    byId('falconbackupNotes').innerHTML = st.notes.map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('');
    byId('falconbackupFpps').innerHTML = st.fpps.map(function (f) { return '<option value="' + esc(f.host) + '">' + esc(f.name) + '</option>'; }).join('');
    byId('falconbackupOut').innerHTML = !st.controllers.length ? '' :
      '<div class="table-responsive mb-4"><table class="table table-sm"><thead><tr><th>Controller</th><th>Last backup</th><th></th></tr></thead><tbody>' +
      st.controllers.map(function (c) { return row(c, busy); }).join('') + '</tbody></table></div>';
    clearTimeout(timer);
    if (busy) timer = setTimeout(poll, 1000);
  }

  function poll() {
    $.get(API + 'status').done(show).fail(function () { clearTimeout(timer); timer = setTimeout(poll, 5000); });
  }
  function send(what, data) {
    return $.ajax({ url: API + what, type: 'POST', contentType: 'application/json', data: JSON.stringify(data) })
      .done(poll).fail(function (x) {
        var msg = (x.responseJSON && x.responseJSON.message) || x.statusText;
        if ($.jGrowl) $.jGrowl(msg, { themeState: 'danger' }); else byId('falconbackupSummary').textContent = msg;
      });
  }

  byId('falconbackupAll').addEventListener('click', function () { send('run', { action: 'backup' }); });
  byId('falconbackupFind').addEventListener('click', function () { send('run', { action: 'find' }); });
  byId('falconbackupAdd').addEventListener('submit', function (e) {
    e.preventDefault();
    send('add', { ip: byId('falconbackupIp').value, via: byId('falconbackupVia').value }).done(function () { byId('falconbackupAdd').reset(); });
  });
  byId('falconbackupOut').addEventListener('click', function (e) {
    var b = e.target.closest('button[data-act]');
    if (!b) return;
    var id = b.dataset.id, c = last.controllers.find(function (x) { return x.id === id; });
    if (b.dataset.act === 'backup') send('run', { action: 'backup', id: id });
    if (b.dataset.act === 'toggle') { open[id] = !open[id]; show(last); }
    if (b.dataset.act === 'delete' && confirm('Delete this backup?')) send('delete', { id: id, file: b.dataset.file });
    if (b.dataset.act === 'remove' && confirm('Remove ' + c.name + ' from the list' +
        (c.backups.length ? ' and delete its ' + c.backups.length + ' backup(s)' : '') + '?')) send('remove', { id: id });
  });
  poll();
})();
</script>
