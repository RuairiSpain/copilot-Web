'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var harness = require('../spikes/_lib');
var audit = require('../spikes/audit-log-actor');
var app = require('../spikes/github-app-auth');

function context(t, options, call) {
    var cleanups = [];
    var calls = [];
    var ctx = {
        enterprise: 'acme',
        optional: function (name, fallback) { return options[name] || fallback; },
        need: function (name) { return options[name]; },
        unique: function () { return 'spike-name'; },
        addCleanup: function (name, fn) { cleanups.push(fn); },
        cleanup: async function () {
            while (cleanups.length) {
                try { await cleanups.pop()(); } catch (err) { /* harness records cleanup errors */ }
            }
        },
        createCostCenter: async function () {
            ctx.addCleanup('center', function () { return ctx.call('cleanup center', 'DELETE', '/center'); });
            return { id: 'cc-1', name: 'center' };
        },
        call: async function (step, method, path, body, opts) {
            calls.push({ step: step, method: method, path: path, opts: opts });
            return call(step, method, path, body, opts);
        },
        sleep: async function () {},
        finish: function (name, verdict, summary, details) { return { verdict: verdict, summary: summary, details: details }; }
    };
    t.mock.method(harness, 'createContext', function () { return ctx; });
    return calls;
}

function ok(body) { return { ok: true, status: 200, body: body || {} }; }

test('audit cleans the budget before the center after an update exception', async function (t) {
    var calls = context(t, {}, function (step) {
        if (step === 'create a budget') { return ok({ budget: { id: 'bud-1' } }); }
        if (step === 'update the budget') { throw new Error('network'); }
        return ok();
    });
    await assert.rejects(audit.run({}), /network/);
    assert.deepEqual(calls.slice(-2).map(function (c) { return c.step; }), ['cleanup: delete budget', 'cleanup center']);
});

test('audit retries an unsuccessful inline budget delete before center cleanup', async function (t) {
    var calls = context(t, { SPIKE_AUDIT_WAIT_SECONDS: '0' }, function (step) {
        if (step === 'create a budget') { return ok({ id: 'bud-1' }); }
        if (step === 'delete the budget') { return { ok: false, status: 503 }; }
        if (step.indexOf('read the audit') === 0) { return ok([]); }
        return ok();
    });
    await audit.run({});
    var steps = calls.map(function (c) { return c.step; });
    assert.ok(steps.indexOf('delete the budget') < steps.indexOf('cleanup: delete budget'));
    assert.ok(steps.indexOf('cleanup: delete budget') < steps.indexOf('cleanup center'));
});

test('audit rejects invalid polling settings before any request', async function (t) {
    var options = {};
    var calls = context(t, options, function () { throw new Error('unexpected request'); });
    for (var entry of [
        ['SPIKE_AUDIT_WAIT_SECONDS', 'NaN'],
        ['SPIKE_AUDIT_WAIT_SECONDS', '-1'],
        ['SPIKE_AUDIT_WAIT_SECONDS', '1x'],
        ['SPIKE_AUDIT_INTERVAL_MS', '0'],
        ['SPIKE_AUDIT_INTERVAL_MS', 'NaN'],
        ['SPIKE_AUDIT_LOOKBACK_SECONDS', '-1']
    ]) {
        options[entry[0]] = entry[1];
        await assert.rejects(audit.run({}), new RegExp(entry[0]));
        delete options[entry[0]];
    }
    assert.equal(calls.length, 0);
});

test('audit-only requires a matching action, target, actor and lookback', async function (t) {
    var options = { SPIKE_AUDIT_ONLY: 'yes', SPIKE_AUDIT_WAIT_SECONDS: '0', SPIKE_AUDIT_TARGET: 'target-123', SPIKE_AUDIT_ACTION: 'billing.budget_update' };
    var timestamp = Date.now() - 5 * 60 * 1000;
    var events = [
        { action: 'org.update', actor: 'admin', target_id: 'target-123', '@timestamp': timestamp },
        { action: 'billing.budget_update', actor: 'admin', target_id: 'another', '@timestamp': timestamp },
        { action: 'billing.budget_update', target_id: 'target-123', '@timestamp': timestamp },
        { action: 'billing.budget_update', actor: 'target-123', target_id: 'another', '@timestamp': timestamp },
        { action: 'billing.budget_update', actor: 'admin', target_id: 'target-123', created_at: new Date(timestamp).toISOString() }
    ];
    context(t, options, function () { return ok(events); });
    assert.equal((await audit.run({})).verdict, 'inconclusive');
    options.SPIKE_AUDIT_LOOKBACK_SECONDS = '600';
    var result = await audit.run({});
    assert.equal(result.verdict, 'inconclusive');
    assert.equal(result.details.events.length, 1);
    assert.equal(result.details.events[0].actor, 'admin');
    assert.match(result.summary, /does not uniquely identify/);
    delete options.SPIKE_AUDIT_TARGET;
    assert.equal((await audit.run({})).verdict, 'inconclusive');
    options.SPIKE_AUDIT_TARGET = 'target-123';
    delete options.SPIKE_AUDIT_ACTION;
    assert.equal((await audit.run({})).verdict, 'inconclusive');
    options.SPIKE_AUDIT_ACTION = 'org.update';
    assert.equal((await audit.run({})).verdict, 'inconclusive');
});

test('audit-only does not attribute concurrent edits sharing a target', async function (t) {
    var options = { SPIKE_AUDIT_ONLY: 'yes', SPIKE_AUDIT_WAIT_SECONDS: '0', SPIKE_AUDIT_TARGET: 'target-123', SPIKE_AUDIT_ACTION: 'billing.budget_update' };
    context(t, options, function () {
        return ok([
            { action: 'billing.budget_update', actor: 'other-admin', target_id: 'target-123', '@timestamp': Date.now() },
            { action: 'billing.budget_update', actor: 'ui-admin', target_id: 'target-123', '@timestamp': Date.now() }
        ]);
    });
    var result = await audit.run({});
    assert.equal(result.verdict, 'inconclusive');
    assert.equal(result.details.events.length, 2);
    assert.match(result.summary, /actor cannot be attributed safely/);
});

test('audit does not accept a matching object event without an actor', async function (t) {
    context(t, { SPIKE_AUDIT_WAIT_SECONDS: '0' }, function (step) {
        if (step === 'create a budget') { return ok({ id: 'bud-1' }); }
        if (step.indexOf('read the audit') === 0) {
            return ok([{ action: 'budget.update', budget_id: 'bud-1', '@timestamp': Date.now() }]);
        }
        return ok();
    });
    assert.equal((await audit.run({})).verdict, 'inconclusive');
});

test('app deletion failure uses main-token cleanup and yields partial verdict', async function (t) {
    var calls = context(t, { SPIKE_APP_TOKEN: 'app-token' }, function (step) {
        if (step === 'create a cost center with the app token') { return ok({ id: 'cc-1' }); }
        if (step === 'delete that cost center with the app token') { return { ok: false, status: 403 }; }
        return ok();
    });
    var result = await app.run({});
    assert.equal(result.verdict, 'inconclusive');
    assert.equal(result.details.results.deleteCostCenter, 403);
    assert.equal(calls[calls.length - 1].step, 'cleanup: delete with the main token');
    assert.equal(calls[calls.length - 1].opts, undefined);
});

test('app create and delete success remains accepted without fallback cleanup', async function (t) {
    var calls = context(t, { SPIKE_APP_TOKEN: 'app-token' }, function (step) {
        if (step === 'create a cost center with the app token') { return ok({ id: 'cc-1' }); }
        return ok();
    });
    var result = await app.run({});
    assert.equal(result.verdict, 'accepted');
    assert.equal(calls.some(function (c) { return c.step === 'cleanup: delete with the main token'; }), false);
});

test('app deletion exception still runs main-token cleanup', async function (t) {
    var calls = context(t, { SPIKE_APP_TOKEN: 'app-token' }, function (step) {
        if (step === 'create a cost center with the app token') { return ok({ id: 'cc-1' }); }
        if (step === 'delete that cost center with the app token') { throw new Error('network'); }
        return ok();
    });
    await assert.rejects(app.run({}), /network/);
    assert.equal(calls[calls.length - 1].step, 'cleanup: delete with the main token');
});
