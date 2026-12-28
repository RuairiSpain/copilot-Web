'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var f = require('./plan-fixtures');

function run(desired, observed) {
    return lib.plan(desired, observed || f.observedEmpty(), f.policy(), f.TODAY);
}

function kind(plan, name) {
    return plan.operations.filter(function (operation) { return operation.kind === name; })[0];
}

test('an approved move requires an explicit matching source cost center', function () {
    var d = f.desired();
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-3', name: 'Data', state: 'active', resources: [{ type: 'User', name: 'linus' }] }
        ],
        budgets: []
    };
    d.moves = [{ type: 'User', name: 'linus', to: 'Platform', approvals: { from: true, to: true } }];
    assert.ok(f.codes(run(d, observed).errors).indexOf('move_not_approved') !== -1);

    d.moves[0].from = 'Elsewhere';
    assert.ok(f.codes(run(d, observed).errors).indexOf('move_not_approved') !== -1);
});

test('removal reconciliation requires managed true explicitly', function () {
    var d = f.desired();
    d.costCenters[1].managed = undefined;
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-2', name: 'Platform', state: 'active', resources: [{ type: 'User', name: 'mallory' }] }
        ],
        budgets: []
    };
    assert.equal(kind(run(d, observed), 'remove_resources'), undefined);
});

test('a managed retired center is cleared of undesired resources before deletion', function () {
    var d = f.desired();
    d.costCenters.push({ name: 'Old', managed: true, state: 'retired' });
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-8', name: 'Old', state: 'active', resources: [{ type: 'User', name: 'mallory' }] }
        ],
        budgets: []
    };
    var p = run(d, observed);
    assert.ok(kind(p, 'remove_resources'));
    assert.equal(kind(p, 'remove_resources').costCenter, 'Old');
    assert.deepEqual(kind(p, 'remove_resources').resources, [{ type: 'User', name: 'mallory' }]);
    assert.ok(kind(p, 'delete_cost_center'));
});

test('an unmanaged retired center with resources is blocked and not deleted', function () {
    var d = f.desired();
    d.costCenters.push({ name: 'Old', managed: false, state: 'retired' });
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-8', name: 'Old', state: 'active', resources: [{ type: 'User', name: 'mallory' }] }
        ],
        budgets: []
    };
    var p = run(d, observed);
    assert.equal(p.blocked, true);
    assert.ok(f.codes(p.errors).indexOf('retired_cost_center_resources_remain') !== -1);
    assert.equal(kind(p, 'delete_cost_center'), undefined);
});

test('an explicitly approved move clears a managed retired center before deletion', function () {
    var d = f.desired();
    d.costCenters.push({ name: 'Old', managed: true, state: 'retired' });
    d.moves = [{ type: 'User', name: 'linus', from: 'Old', to: 'Platform', approvals: { from: true, to: true } }];
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-8', name: 'Old', state: 'active', resources: [{ type: 'User', name: 'linus' }] }
        ],
        budgets: []
    };
    var p = run(d, observed);
    assert.equal(p.blocked, false, JSON.stringify(p.errors));
    assert.ok(kind(p, 'move_resources'));
    assert.ok(kind(p, 'delete_cost_center'));
});
