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

test('matching assignments do not create duplicate User resources', function () {
    var d = f.desired();
    d.moves = [{ type: 'User', name: 'linus', from: 'Data', to: 'Platform', approvals: { from: true, to: true } }];
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-3', name: 'Data', state: 'active', resources: [{ type: 'User', name: 'linus' }] }
        ],
        budgets: []
    };
    var p = run(d, observed);
    var move = kind(p, 'move_resources');
    assert.ok(move);
    assert.equal(move.resources.filter(function (r) { return r.type === 'User' && r.name === 'linus'; }).length, 1);
});

test('team-resolved observed users require approval before leaving another center', function () {
    var d = f.desired();
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-3', name: 'Data', state: 'active', resources: [{ type: 'User', name: 'ada' }] }
        ],
        budgets: []
    };
    var p = run(d, observed);
    assert.ok(f.codes(p.errors).indexOf('move_not_approved') !== -1);
    assert.equal(kind(p, 'remove_resources'), undefined);
});

test('a repo assigned to conflicting centers is blocked without add or move operations', function () {
    var d = f.desired();
    d.costCenters.push({ name: 'Data', managed: true });
    d.repos.push({ org: 'acme-platform', repo: 'api', costCenterValue: 'Data' });
    var p = run(d);
    assert.equal(p.blocked, true);
    assert.ok(f.codes(p.errors).indexOf('conflicting_resource_assignment') !== -1);
    var repoAdds = p.operations.filter(function (op) {
        return op.kind === 'add_resources' && op.resources.some(function (r) {
            return r.type === 'Repo' && r.name === 'acme-platform/api';
        });
    });
    assert.equal(repoAdds.length, 0);
    assert.equal(kind(p, 'move_resources'), undefined);
});

test('one user in multiple teams in the same center produces one add', function () {
    var d = f.desired();
    d.fundingTeams.push({ slug: 'platform-data', costCenter: 'Platform' });
    d.teamMembers['platform-data'] = ['ada'];
    var p = lib.plan(d, f.observedEmpty(), f.policy({ teamsSupported: false }), f.TODAY);
    var add = kind(p, 'add_resources');
    assert.ok(add);
    var ada = add.resources.filter(function (r) { return r.type === 'User' && r.name === 'ada'; });
    assert.equal(ada.length, 1);
});

test('case-insensitive duplicate observed names block instead of hiding the source', function () {
    var d = f.desired();
    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [] },
            { id: 'cc-3', name: 'Data', state: 'active', resources: [{ type: 'User', name: 'linus' }] },
            { id: 'cc-4', name: 'data', state: 'active', resources: [] }
        ],
        budgets: []
    };
    d.moves = [{ type: 'User', name: 'linus', from: 'Data', to: 'Platform', approvals: { from: true, to: true } }];
    var p = run(d, observed);
    assert.equal(p.blocked, true);
    assert.ok(f.codes(p.errors).indexOf('duplicate_observed_cost_center_names') !== -1);
    assert.equal(kind(p, 'move_resources'), undefined);
});
