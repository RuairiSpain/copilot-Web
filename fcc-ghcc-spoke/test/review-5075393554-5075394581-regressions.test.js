'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var h = require('./helpers');

test('kill switch is rechecked before a retried write while reads remain available', function () {
    var killed = false;
    var requests = [];
    var client = new lib.GHCCClient({
        enterprise: 'acme',
        transport: function (req) {
            requests.push(req);
            if (req.method === 'GET') {
                return { status: 200, headers: {}, body: { costCenters: [] } };
            }
            return { status: 429, headers: { 'retry-after': '1' }, body: { message: 'rate limited' } };
        },
        changeLog: lib.createMemoryChangeLog(),
        killSwitch: function () { return killed; },
        sleep: function () { killed = true; }
    });

    assert.throws(function () {
        client.createCostCenter({ name: 'Platform' }, h.REQ);
    }, function (e) {
        return e.kind === 'kill_switch';
    });
    assert.equal(requests.filter(function (req) { return req.method === 'POST'; }).length, 1);
});

test('does not automatically replay a mutation after an ambiguous 5xx response', function () {
    var t = h.setup();
    t.mock.addFault({ status: 503, method: 'POST', times: 1 });

    assert.throws(function () {
        t.client.createCostCenter({ name: 'Platform' }, h.REQ);
    }, function (e) {
        return e.kind === 'transient' && e.status === 503;
    });
    assert.equal(t.mock.requests.filter(function (req) { return req.method === 'POST'; }).length, 1);
});

test('preserves rate-limit retry behavior for POST and 5xx retry behavior for PATCH', function () {
    var t = h.setup({}, { baseDelayMs: 10 });
    t.mock.addFault({ status: 429, method: 'POST', headers: { 'retry-after': '1' }, times: 1 });
    var created = t.client.createCostCenter({ name: 'Platform' }, h.REQ);
    assert.equal(created.created, true);
    assert.equal(t.mock.requests.filter(function (req) { return req.method === 'POST'; }).length, 2);

    t.mock.addFault({ status: 503, method: 'PATCH', times: 1 });
    t.client.updateCostCenter(created.costCenter.id, { name: 'Platform Updated' }, h.REQ);
    assert.equal(t.mock.requests.filter(function (req) { return req.method === 'PATCH'; }).length, 2);
});

test('requires a synchronous sleep adapter only when a retry needs to wait', function () {
    var requests = 0;
    var client = new lib.GHCCClient({
        enterprise: 'acme',
        transport: function () {
            requests++;
            return { status: 503, headers: {}, body: { message: 'unavailable' } };
        }
    });

    assert.throws(function () {
        client.listCostCenters();
    }, function (e) {
        return e.kind === 'precondition' && e.status === 503;
    });
    assert.equal(requests, 1);
});

test('rejects a thenable sleep result before starting another transport attempt', function () {
    var requests = 0;
    var client = new lib.GHCCClient({
        enterprise: 'acme',
        transport: function () {
            requests++;
            return { status: 503, headers: {}, body: { message: 'unavailable' } };
        },
        sleep: function () {
            return Promise.resolve();
        }
    });

    assert.throws(function () {
        client.listCostCenters();
    }, function (e) {
        return e.kind === 'precondition' && /complete synchronously/.test(e.message);
    });
    assert.equal(requests, 1);
});

test('rejects redirects instead of treating them as successful reads or writes', function () {
    var reads = 0;
    var readClient = new lib.GHCCClient({
        enterprise: 'acme',
        transport: function () {
            reads++;
            return { status: 302, headers: { location: 'https://elsewhere.invalid' }, body: { message: 'redirect' } };
        }
    });

    assert.throws(function () {
        readClient.listCostCenters();
    }, function (e) {
        return e.kind === 'unknown' && e.status === 302;
    });
    assert.equal(reads, 1);

    var t = h.setup();
    t.client.transport = function (req) {
        if (req.method === 'GET') {
            return { status: 200, headers: {}, body: { costCenters: [] } };
        }
        return { status: 302, headers: { location: 'https://elsewhere.invalid' }, body: { message: 'redirect' } };
    };
    assert.throws(function () {
        t.client.createCostCenter({ name: 'Platform' }, h.REQ);
    }, function (e) {
        return e.kind === 'unknown' && e.status === 302;
    });
    assert.equal(t.changeLog.entries[t.changeLog.entries.length - 1].status, 302);
    assert.equal(t.changeLog.entries[t.changeLog.entries.length - 1].state, 'error');
});

test('rejects malformed successful inventories before creating an item', function () {
    var requests = [];
    var client = new lib.GHCCClient({
        enterprise: 'acme',
        transport: function (req) {
            requests.push(req);
            return { status: 200, headers: {}, body: { unexpected: [] } };
        }
    });

    assert.throws(function () {
        client.createCostCenter({ name: 'Platform' }, h.REQ);
    }, function (e) {
        return e.kind === 'unknown' && /unexpected response shape/.test(e.message);
    });
    assert.equal(requests.length, 1);
    assert.equal(requests[0].method, 'GET');
});

test('omitted budget identity fields use creation defaults rather than matching as wildcards', function () {
    var t = h.setup();
    t.client.createBudget({
        budget_scope: 'enterprise',
        budget_amount: 100,
        budget_type: 'ProductPricing',
        budget_product_sku: 'SKU-A'
    }, h.REQ);

    var created = t.client.createBudget({
        budget_scope: 'enterprise',
        budget_amount: 200
    }, h.REQ);

    assert.equal(created.created, true);
    assert.equal(t.mock.requests.filter(function (req) { return req.method === 'POST'; }).length, 2);
});

test('omitted and null budget identity fields and omitted stop-usage match creation defaults', function () {
    var t = h.setup();
    t.client.createBudget({
        budget_scope: 'enterprise',
        budget_amount: 100,
        budget_entity_name: '',
        budget_type: 'ProductPricing',
        budget_product_sku: '',
        prevent_further_usage: false
    }, h.REQ);

    var existing = t.client.createBudget({
        budget_scope: 'enterprise',
        budget_amount: 100
    }, h.REQ);

    assert.equal(existing.created, false);
    assert.equal(existing.differs, false);
    var nullDefaults = t.client.createBudget({
        budget_scope: 'enterprise',
        budget_amount: 100,
        budget_entity_name: null,
        budget_type: null,
        budget_product_sku: null
    }, h.REQ);
    assert.equal(nullDefaults.created, false);
    assert.equal(nullDefaults.differs, false);
    assert.equal(t.mock.requests.filter(function (req) { return req.method === 'POST'; }).length, 1);
});

test('does not treat an omitted existing stop-usage field as false', function () {
    var requests = 0;
    var client = new lib.GHCCClient({
        enterprise: 'acme',
        transport: function () {
            requests++;
            return {
                status: 200,
                headers: {},
                body: {
                    budgets: [{
                        id: 'existing',
                        budget_scope: 'enterprise',
                        budget_entity_name: '',
                        budget_type: 'ProductPricing',
                        budget_product_sku: '',
                        budget_amount: 100
                    }],
                    has_next_page: false
                }
            };
        }
    });

    var existing = client.createBudget({
        budget_scope: 'enterprise',
        budget_amount: 100
    });

    assert.equal(existing.created, false);
    assert.equal(existing.differs, true);
    assert.equal(existing.budget.prevent_further_usage, undefined);
    assert.equal(requests, 1);
});

test('throttled write errors preserve the response body in the change log', function () {
    var t = h.setup();
    var body = { message: 'secondary limit', secret_token: 'do-not-log' };
    var throttleEvents = [];
    t.client.retryOpts.onThrottle = function (info) { throttleEvents.push(info); };
    t.mock.addFault({
        status: 429,
        method: 'POST',
        headers: { 'retry-after': '600' },
        body: body,
        times: 1
    });

    assert.throws(function () {
        t.client.createCostCenter({ name: 'Platform' }, h.REQ);
    }, function (e) {
        return e.kind === 'throttled' && e.details.body.message === body.message;
    });

    var entry = t.changeLog.entries[t.changeLog.entries.length - 1];
    assert.equal(entry.status, 429);
    assert.deepEqual(entry.response, { message: 'secondary limit', secret_token: '[redacted]' });
    assert.deepEqual(throttleEvents, [{ status: 429, retryAfterMs: 600000, attempts: 1 }]);
});
