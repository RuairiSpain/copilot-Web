'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var f = require('./plan-fixtures');

function override(user, amount, expiry) {
    return { scope: 'override', user: user, amount: amount, preventUsage: true, expiry: expiry || '2026-11-30' };
}

function observedBudget(user, amount) {
    return { id: 'b-' + user, budget_scope: 'user', budget_entity_name: '', user: user, budget_amount: amount, prevent_further_usage: true };
}

function run(budgets, observedBudgets, cap, centers) {
    var desired = f.desired();
    desired.budgets = budgets;
    return lib.plan(desired, {
        costCenters: centers || [{ id: 'cc-1', name: 'Platform', resources: [
            { type: 'Team', name: 'platform-eng' }, { type: 'User', name: 'linus' }
        ] }],
        budgets: observedBudgets
    }, { teamsSupported: true, totalOverrideCap: cap }, f.TODAY);
}

function has(plan, code) {
    return f.codes(plan.errors).indexOf(code) !== -1;
}

test('observed-only overrides and creates share the cap', function () {
    assert.ok(has(run([override('grace', 300)], [observedBudget('ada', 300)], 500), 'total_overrides_above_cap'));
    assert.equal(has(run([override('grace', 200)], [observedBudget('ada', 300)], 500), 'total_overrides_above_cap'), false);
});

test('an expired observed override remains counted until its deletion after creates', function () {
    var budgets = [override('ada', 300, '2026-10-31'), override('grace', 300)];
    var plan = run(budgets, [observedBudget('ada', 300)], 500);
    assert.ok(has(plan, 'total_overrides_above_cap'));
    assert.deepEqual(plan.operations.filter(function (op) { return /budget/.test(op.kind); }).map(function (op) { return op.kind; }),
        ['create_budget', 'delete_budget']);
});

test('updates use planner order and replacements are not counted twice', function () {
    var observed = [observedBudget('ada', 300), observedBudget('grace', 200)];
    assert.equal(has(run([override('ada', 100), override('grace', 400)], observed, 500), 'total_overrides_above_cap'), false);
    assert.ok(has(run([override('ada', 400), override('grace', 100)], observed, 500), 'total_overrides_above_cap'));
    assert.equal(has(run([override('ada', 300), override('grace', 200)], observed, 500), 'total_overrides_above_cap'), false);
});

test('creates precede reductions, even if the final total would fit', function () {
    var plan = run([override('ada', 100), override('grace', 300)], [observedBudget('ada', 300)], 500);
    assert.ok(has(plan, 'total_overrides_above_cap'));
    assert.deepEqual(plan.operations.filter(function (op) { return /budget/.test(op.kind); }).map(function (op) { return op.kind; }),
        ['create_budget', 'update_budget']);
});

test('observed overrides with unknown allocation, missing user or invalid amount block', function () {
    assert.ok(has(run([], [observedBudget('unknown', 100)], 500), 'observed_override_unattributable'));
    assert.ok(has(run([], [observedBudget('', 100)], 500), 'observed_override_unattributable'));
    assert.ok(has(run([], [observedBudget('ada', NaN)], 500), 'observed_override_unattributable'));
    assert.ok(has(run([], [observedBudget('ada', 100)], 500, []), 'observed_override_unattributable'));
});

test('ambiguous observed overrides block even if desired state would delete them', function () {
    assert.ok(has(run([override('ada', 100, '2026-10-31')],
        [observedBudget('ada', 100), observedBudget('ADA', 100)], 500), 'observed_override_ambiguous'));
});

test('a budget is conservatively counted in both centers during a user move', function () {
    var centers = [
        { id: 'cc-1', name: 'Data', resources: [{ type: 'User', name: 'ada' }] },
        { id: 'cc-2', name: 'Platform', resources: [{ type: 'Team', name: 'platform-eng' }] }
    ];
    assert.ok(has(run([override('grace', 300)], [observedBudget('ada', 300)], 500, centers), 'total_overrides_above_cap'));
});
