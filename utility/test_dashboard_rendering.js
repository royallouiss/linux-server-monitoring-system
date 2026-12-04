// Run with node utility/test_dashboard_rendering.js.
const assert = require('assert').strict;
const { readFileSync } = require('fs');
const { join } = require('path');
const { runInNewContext } = require('vm');

async function testDashboardRendering() {
  const markup = '<b title="sample">literal text</b>';
  const server = { id: 1, server_name: markup, hostname: markup, status: 'DOWN' };
  const handlers = {};
  const select = {
    addEventListener() {},
    replaceChildren(...options) { this.options = options; },
  };
  const sshOutput = {};
  const toastMessage = {};
  const toasts = {
    insertAdjacentHTML(position, html) { this.html = html; },
    lastElementChild: { querySelector: () => toastMessage },
  };
  const elements = {
    'dashboard-app': { dataset: { canOperate: 'true' }, setAttribute() {} },
    'chart-server-select': select,
    'btn-modal-test-ssh': { addEventListener(event, handler) { handlers.ssh = handler; } },
    'modal-ssh-output': sshOutput,
    'dashboard-toast-container': toasts,
    'activity-table-body': {},
    'btn-generate-report': { addEventListener(event, handler) { handlers.report = handler; } },
  };
  const document = {
    cookie: '',
    body: { setAttribute() {} },
    addEventListener(event, callback) {
      if (event === 'DOMContentLoaded') callback();
    },
    getElementById: id => elements[id] || null,
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  const responses = {
    '/api/dashboard/stats/': { recent_activity: [] },
    '/api/servers/': [server],
    '/api/alerts/': [],
    '/api/servers/1/test_connection/': { success: true, message: markup, hostname: markup },
  };
  runInNewContext(
    readFileSync(join(__dirname, '../linux_server_monitoring_system/static/js/dashboard.js'), 'utf8'),
    {
      document,
      bootstrap: { Modal: { getOrCreateInstance: () => ({ hide() {} }) } },
      window: { jspdf: { jsPDF: class { constructor() { throw new Error(markup); } } } },
      localStorage: { getItem: () => null, setItem() {} },
      Option: class { constructor(text, value) { this.text = text; this.value = value; } },
      fetch: async url => ({ ok: true, json: async () => responses[url] || {} }),
      setInterval() {},
      setTimeout() {},
      console,
    },
  );

  await new Promise(resolve => setImmediate(resolve));
  assert.equal(select.options[0].text, `${markup} (${markup})`);
  assert.match(elements['activity-table-body'].innerHTML, /No monitoring activity recorded/);
  await handlers.ssh();
  assert.ok(sshOutput.textContent.includes(`Message: ${markup}`));
  assert.ok(sshOutput.textContent.includes(`Remote Hostname: ${markup}`));
  assert.equal(sshOutput.innerHTML, undefined);
  await handlers.report();
  assert.equal(toastMessage.textContent, `Report error: ${markup}`);
  assert.ok(!toasts.html.includes(markup));
  console.log('Dashboard rendering regression checks passed.');
}

async function testAlertPageRendering() {
  const template = readFileSync(
    join(__dirname, '../linux_server_monitoring_system/templates/pages/alerts.html'), 'utf8',
  );
  const [, script] = template.match(/<script>([\s\S]*?)<\/script>/);
  const markup = '<b>literal alert text</b>';
  const shared = { title: markup, message: markup, server_name: markup, severity: 'WARNING' };
  const alerts = [
    { ...shared, id: 1, kind: 'CPU', kind_display: 'CPU threshold', status: 'ACTIVE', status_display: 'Active' },
    { ...shared, id: 2, kind: 'DISK', status: 'ACKNOWLEDGED', status_display: 'Acknowledged' },
    { ...shared, id: 3, kind: 'MANUAL', status: 'ACTIVE', status_display: 'Active' },
  ];
  for (const canManageAlerts of ['true', 'false']) {
    const requests = [];
    const list = { dataset: { canManageAlerts }, querySelectorAll: () => [] };
    const elements = {
      'alerts-list-container': list,
      'alerts-empty-state': { classList: { toggle() {} } },
      'alerts-count': {},
    };
    runInNewContext(script, {
      URLSearchParams,
      window: { location: { search: '' } },
      document: {
        getElementById: id => elements[id] || null,
        querySelectorAll: () => [],
      },
      fetch: async (url, options) => {
        requests.push([url, options.method || 'GET']);
        return { ok: true, json: async () => alerts };
      },
    });
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(requests, [['/api/alerts/', 'GET']]);
    assert.ok(list.innerHTML.includes('&lt;b&gt;literal alert text&lt;/b&gt;'));
    assert.ok(!list.innerHTML.includes(markup));
    assert.match(list.innerHTML, /Acknowledged<\/span>/);
    assert.doesNotMatch(list.innerHTML, /data-alert-action="resolve" data-id="1"/);
    assert.doesNotMatch(list.innerHTML, /data-alert-action="acknowledge" data-id="2"/);
    if (canManageAlerts === 'true') {
      assert.match(list.innerHTML, /data-alert-action="acknowledge" data-id="1"/);
      assert.match(list.innerHTML, /data-alert-action="resolve" data-id="3"/);
    } else {
      assert.doesNotMatch(list.innerHTML, /data-alert-action=/);
    }
  }
  console.log('Alert rendering and read-only page load regression checks passed.');
}

testDashboardRendering().then(testAlertPageRendering).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
