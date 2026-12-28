'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var f = require('./plan-fixtures');

function codes(plan) {
    return plan.errors.map(function (error) { return error.code; });
}

test('a constructor cost center is counted once, not as an inherited duplicate', function () {
    var d = f.desired();
    d.orgs[0].fallbackCostCenter = 'constructor';
    d.costCenters = [
        { name: 'UNALLOCATED-acme-platform', managed: true },
        { name: 'constructor', managed: true }
    ];
    d.fundingTeams[0].costCenter = 'constructor';
    d.users.forEach(function (user) {
        if (user.directCostCenter) {
            user.directCostCenter = 'constructor';
        }
    });
    d.repos[0].costCenterValue = 'constructor';
    d.budgets[0].entity = 'constructor';

    var p = lib.plan(d, f.observedEmpty(), f.policy({ allowLicensedUnallocated: true }), f.TODAY);

    assert.equal(p.blocked, false, JSON.stringify(p.errors));
    assert.equal(codes(p).indexOf('duplicate_cost_center'), -1);
});

test('a genuinely duplicated constructor cost center is still rejected once', function () {
    var d = f.desired();
    d.orgs[0].fallbackCostCenter = 'constructor';
    d.costCenters = [
        { name: 'constructor', managed: true },
        { name: 'constructor', managed: true }
    ];
    d.fundingTeams = [];
    d.teamMembers = {};
    d.users = [];
    d.repos = [];
    d.budgets = [];

    var p = lib.plan(d, f.observedEmpty(), f.policy(), f.TODAY);

    assert.equal(codes(p).filter(function (code) { return code === 'duplicate_cost_center'; }).length, 1);
});

test('planning resources into a constructor cost center uses an own-key map', function () {
    var d = f.desired();
    d.costCenters[1].name = 'constructor';
    d.fundingTeams[0].costCenter = 'constructor';
    d.users.forEach(function (user) {
        if (user.directCostCenter) {
            user.directCostCenter = 'constructor';
        }
    });
    d.repos[0].costCenterValue = 'constructor';
    d.budgets[0].entity = 'constructor';

    var p = lib.plan(d, f.observedEmpty(), f.policy(), f.TODAY);

    assert.equal(p.blocked, false, JSON.stringify(p.errors));
    assert.ok(p.operations.some(function (op) {
        return op.kind === 'add_resources' && op.costCenter === 'constructor';
    }));
});

test('an approved move into a constructor cost center is planned', function () {
    var d = f.desired();
    d.costCenters[1].name = 'constructor';
    d.fundingTeams[0].costCenter = 'constructor';
    d.users.forEach(function (user) {
        if (user.directCostCenter) {
            user.directCostCenter = 'constructor';
        }
    });
    d.repos[0].costCenterValue = 'constructor';
    d.budgets[0].entity = 'constructor';
    d.moves = [{
        type: 'User',
        name: 'linus',
        from: 'Data',
        to: 'constructor',
        approvals: { from: true, to: true }
    }];

    var observed = {
        costCenters: [
            { id: 'cc-1', name: 'UNALLOCATED-acme-platform', state: 'active', resources: [{ type: 'Org', name: 'acme-platform' }] },
            { id: 'cc-3', name: 'Data', state: 'active', resources: [{ type: 'User', name: 'linus' }] }
        ],
        budgets: []
    };

    var p = lib.plan(d, observed, f.policy(), f.TODAY);

    assert.equal(p.blocked, false, JSON.stringify(p.errors));
    assert.ok(p.operations.some(function (op) {
        return op.kind === 'move_resources' &&
            op.costCenter === 'constructor' &&
            op.resources.some(function (resource) {
                return resource.type === 'User' && resource.name === 'linus' && resource.from === 'Data';
            });
    }));
});

