'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var h = require('./helpers');

test('retries 503 with exponential backoff, then succeeds', function () {
    var t = h.setup({}, { baseDelayMs: 100 });
    t.mock.addFault({ status: 503, method: 'GET', times: 2 });
    var list = t.client.listCostCenters();
    assert.deepEqual(list, []);
    assert.deepEqual(t.sleeps, [100, 200]);
    assert.equal(t.mock.requests.length, 3);
});

test('honours retry-after on 429', function () {
    var t = h.setup({}, { baseDelayMs: 100 });
    t.mock.addFault({ status: 429, method: 'GET', headers: { 'retry-after': '3' }, times: 1 });
    t.client.listCostCenters();
    assert.deepEqual(t.sleeps, [3000]);
});

test('treats 403 with retry-after as a secondary rate limit and retries', function () {
    var t = h.setup({}, { baseDelayMs: 100 });
    t.mock.addFault({ status: 403, method: 'GET', headers: { 'retry-after': '2' }, times: 1 });
    t.client.listCostCenters();
    assert.deepEqual(t.sleeps, [2000]);
});

test('does not retry a plain 403 or 404', function () {
    var t = h.setup();
    t.mock.addFault({ status: 403, method: 'GET', times: 1 });
    assert.throws(function () { t.client.listCostCenters(); }, function (e) { return e.kind === 'credential'; });
    assert.equal(t.mock.requests.length, 1);
    assert.throws(function () { t.client.getCostCenter('nope'); }, function (e) { return e.kind === 'not_found'; });
});

test('gives up after maxAttempts and maps 5xx to transient', function () {
    var t = h.setup({}, { maxAttempts: 3, baseDelayMs: 10 });
    t.mock.addFault({ status: 502, method: 'GET', times: 10 });
    assert.throws(function () { t.client.listCostCenters(); }, function (e) { return e.kind === 'transient' && e.status === 502; });
    assert.equal(t.mock.requests.length, 3);
});

test('throws throttled without sleeping when the server asks for more than maxDelayMs, and signals onThrottle', function () {
    var seen = [];
    var t = h.setup({}, { maxDelayMs: 5000, onThrottle: function (info) { seen.push(info); } });
    t.mock.addFault({ status: 429, method: 'GET', headers: { 'retry-after': '600' }, times: 1 });
    assert.throws(function () { t.client.listCostCenters(); }, function (e) { return e.kind === 'throttled'; });
    assert.deepEqual(t.sleeps, []);
    assert.equal(seen.length, 1);
    assert.equal(seen[0].retryAfterMs, 600000);
});

test('maps 401 to a credential error', function () {
    var t = h.setup();
    var bad = new (require('../lib').GHCCClient)({
        enterprise: 'acme',
        transport: require('../mock/server').inProcessTransport(t.mock, 'wrong'),
        sleep: function () {}
    });
    assert.throws(function () { bad.listCostCenters(); }, function (e) { return e.kind === 'credential' && e.status === 401; });
});

test('a client without a sleep function is refused, so retries cannot fire back to back', function () {
    assert.throws(function () {
        new (require('../lib').GHCCClient)({ enterprise: 'acme', transport: function () {} });
    }, function (e) { return e.kind === 'precondition' && /sleep/.test(e.message); });
});

test('maxAttempts of 1 is honoured, not replaced by the default', function () {
    var t = h.setup({}, { maxAttempts: 1 });
    t.mock.addFault({ status: 503, method: 'GET', times: 1 });
    assert.throws(function () { t.client.listCostCenters(); }, function (e) { return e.kind === 'transient'; });
    assert.deepEqual(t.sleeps, []);
});

test('a 403 whose message names a rate limit is throttled, not a credential error', function () {
    var t = h.setup({}, { maxAttempts: 2 });
    t.mock.addFault({ status: 403, method: 'GET', times: 5, body: { message: 'You have exceeded a secondary rate limit.' } });
    assert.throws(function () { t.client.listCostCenters(); }, function (e) { return e.kind === 'throttled'; });
    t.mock.reset();
    t.mock.addFault({ status: 403, method: 'GET', times: 1, body: { message: 'Resource not accessible' } });
    assert.throws(function () { t.client.listCostCenters(); }, function (e) { return e.kind === 'credential'; });
});

test('a gateway error on POST is not retried; the create is read back and reported as recovered', function () {
    var t = h.setup();
    var real = require('../mock/server').inProcessTransport(t.mock);
    var failedOnce = false;
    var client = new (require('../lib').GHCCClient)({
        enterprise: 'acme',
        changeLog: t.changeLog,
        sleep: function () {},
        transport: function (req) {
            var res = real(req);
            if (req.method === 'POST' && !failedOnce) {
                failedOnce = true;
                return { status: 504, headers: {}, body: { message: 'gateway timeout' } };
            }
            return res;
        }
    });
    var out = client.createCostCenter({ name: 'Platform' }, h.REQ);
    assert.equal(out.recovered, true);
    assert.equal(t.mock.state.costCenters.filter(function (c) { return c.name === 'Platform'; }).length, 1);
});

test('a gateway error on POST with nothing created is surfaced, not swallowed', function () {
    var t = h.setup();
    t.mock.addFault({ status: 504, method: 'POST', times: 1 });
    assert.throws(function () { t.client.createCostCenter({ name: 'Platform' }, h.REQ); }, function (e) { return e.kind === 'transient'; });
    assert.equal(t.mock.state.costCenters.length, 0);
});

test('listCostCenters reads every page when there are more than 100 cost centers', function () {
    var t = h.setup();
    var i;
    for (i = 0; i < 150; i++) {
        t.client.createCostCenter({ name: 'cc-' + i }, h.REQ);
    }
    assert.equal(t.client.listCostCenters({ state: 'active' }).length, 150);
});

test('a repeated page with no paging signal is an error by default, not a list that looks complete', function () {
    var calls = 0;
    var client = new (require('../lib').GHCCClient)({
        enterprise: 'acme',
        sleep: function () {},
        transport: function () {
            calls++;
            return { status: 200, headers: {}, body: { costCenters: [{ id: 'cc-1', name: 'x', state: 'active', resources: [] }, { id: 'cc-2', name: 'y', state: 'active', resources: [] }] } };
        }
    });
    assert.throws(function () { client.listCostCenters(); }, function (e) { return e.kind === 'unknown' && /truncated/.test(e.message); });
    assert.equal(calls, 2);
});

test('trustUnpaginated accepts a repeated page as the whole list, after two requests', function () {
    var calls = 0;
    var client = new (require('../lib').GHCCClient)({
        enterprise: 'acme',
        sleep: function () {},
        trustUnpaginated: true,
        transport: function () {
            calls++;
            return { status: 200, headers: {}, body: { costCenters: [{ id: 'cc-1', name: 'x', state: 'active', resources: [] }, { id: 'cc-2', name: 'y', state: 'active', resources: [] }] } };
        }
    });
    assert.equal(client.listCostCenters().length, 2);
    assert.equal(calls, 2);
});

test('a list with no paging signal still reads every page when the server honours page and caps its size', function () {
    var all = [];
    var i;
    for (i = 0; i < 25; i++) { all.push({ id: 'cc-' + i, name: 'n' + i, state: 'active', resources: [] }); }
    var client = new (require('../lib').GHCCClient)({
        enterprise: 'acme',
        sleep: function () {},
        pageSize: 100,
        transport: function (req) {
            var page = parseInt(/[?&]page=(\d+)/.exec(req.path)[1], 10);
            return { status: 200, headers: {}, body: { costCenters: all.slice((page - 1) * 10, page * 10) } };
        }
    });
    assert.equal(client.listCostCenters().length, 25);
});

test('a rate-limited 403 with no wait hint is handed to the caller as a one minute throttle, not retried in a loop', function () {
    var seen = [];
    var t = h.setup({}, { onThrottle: function (info) { seen.push(info); } });
    t.mock.addFault({ status: 403, method: 'GET', times: 5, body: { message: 'You have exceeded a secondary rate limit.' } });
    assert.throws(function () { t.client.listCostCenters(); }, function (e) { return e.kind === 'throttled'; });
    assert.equal(seen.length, 1);
    assert.equal(seen[0].retryAfterMs, 60000);
    assert.deepEqual(t.sleeps, []);
});

test('a recovered create is logged as recovered with the original failure kept as a diagnostic', function () {
    var t = h.setup();
    var real = require('../mock/server').inProcessTransport(t.mock);
    var failedOnce = false;
    var client = new (require('../lib').GHCCClient)({
        enterprise: 'acme',
        changeLog: t.changeLog,
        sleep: function () {},
        transport: function (req) {
            var res = real(req);
            if (req.method === 'POST' && !failedOnce) {
                failedOnce = true;
                return { status: 504, headers: {}, body: { message: 'gateway timeout' } };
            }
            return res;
        }
    });
    client.createCostCenter({ name: 'Platform' }, h.REQ);
    var entry = t.changeLog.entries[0];
    assert.equal(entry.state, 'recovered');
    assert.equal(entry.error, null);
    assert.match(entry.diagnostic, /504/);
});

test('a budget read-back only counts as recovery when amount and stop usage match what was asked', function () {
    var t = h.setup();
    var real = require('../mock/server').inProcessTransport(t.mock);
    var asked = { budget_scope: 'cost_center', budget_entity_name: 'Platform', budget_amount: 500, prevent_further_usage: true };
    var mode = 'matching';
    var client = new (require('../lib').GHCCClient)({
        enterprise: 'acme',
        changeLog: t.changeLog,
        sleep: function () {},
        transport: function (req) {
            if (req.method === 'POST' && /budgets/.test(req.path)) {
                var other = mode === 'matching' ? asked : { budget_scope: 'cost_center', budget_entity_name: 'Platform', budget_amount: 9000, prevent_further_usage: false };
                real({ method: 'POST', path: req.path, headers: req.headers, body: other });
                return { status: 504, headers: {}, body: { message: 'gateway timeout' } };
            }
            return real(req);
        }
    });
    assert.equal(client.createBudget(asked, h.REQ).recovered, true);
    t.mock.reset();
    mode = 'different';
    assert.throws(function () { client.createBudget(asked, h.REQ); }, function (e) { return e.kind === 'transient'; });
    assert.equal(t.changeLog.entries[t.changeLog.entries.length - 1].state, 'error');
});
