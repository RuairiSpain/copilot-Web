'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var h = require('./helpers');
var f = require('./plan-fixtures');

test('universal user budget needs an explicit scope mapping', function () {
    var d = f.desired();
    d.budgets = [{ scope: 'universal_user', amount: 100, preventUsage: true }];
    var blocked = lib.plan(d, f.observedEmpty(), f.policy(), f.TODAY);
    assert.ok(f.codes(blocked.errors).indexOf('budget_scope_unmapped') !== -1);
    var policy = f.policy({ budgetScopeMap: { universal_user: 'enterprise' } });
    var mapped = lib.plan(d, f.observedEmpty(), policy, f.TODAY);
    assert.equal(mapped.blocked, false, JSON.stringify(mapped.errors));
});

test('an exception without preventUsage remains idempotent after apply', function () {
    var t = h.setup({ supportTeams: true });
    var d = f.desired();
    d.budgets[0].exception = true;
    delete d.budgets[0].preventUsage;
    var plan = lib.plan(d, lib.observe(t.client), f.policy(), f.TODAY);
    assert.equal(plan.blocked, false, JSON.stringify(plan.errors));
    assert.equal(lib.apply(plan, t.client, { requestNumber: 'RITM0100' }).ok, true);
    assert.deepEqual(lib.plan(d, lib.observe(t.client), f.policy(), f.TODAY).operations, []);
});

test('repository properties resolve observed centers and still require move approval', function () {
    var d = f.desired();
    d.repos[0].costCenterValue = 'Data';
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'Platform', state: 'active', resources: [{ type: 'Repo', name: 'acme-platform/api' }] },
            { id: 'cc-2', name: 'Data', state: 'active', resources: [] }
        ],
        budgets: []
    };
    var plan = lib.plan(d, observed, f.policy(), f.TODAY);
    assert.ok(f.codes(plan.errors).indexOf('move_not_approved') !== -1);
    assert.equal(f.codes(plan.warnings).indexOf('repo_invalid_property'), -1);
    assert.equal(plan.operations.some(function (op) {
        return op.kind === 'remove_resources' && op.resources.some(function (r) { return r.name === 'acme-platform/api'; });
    }), false);
});

test('Constructor is a valid repository-property center name', function () {
    var d = f.desired();
    d.costCenters.push({ name: 'Constructor', state: 'approved', managed: true });
    d.repos[0].costCenterValue = 'Constructor';
    var plan = lib.plan(d, f.observedEmpty(), f.policy(), f.TODAY);
    assert.equal(f.codes(plan.warnings).indexOf('repo_invalid_property'), -1);
});
