'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var f = require('./plan-fixtures');

function clean() {
    var observed = f.observedMatching();
    observed.budgets.push({
        id: 'fallback-budget',
        budget_scope: 'cost_center',
        budget_entity_name: 'UNALLOCATED-acme-platform',
        budget_amount: 100,
        prevent_further_usage: true
    });
    return observed;
}

function detect(desired, observed, usage, options) {
    var settings = { today: f.TODAY, policy: f.policy() };
    var name;
    for (name in options || {}) {
        if (Object.prototype.hasOwnProperty.call(options, name)) { settings[name] = options[name]; }
    }
    return lib.detectAnomalies(desired, observed, usage || {}, settings);
}

function one(items, check) {
    return items.filter(function (item) { return item.check === check; })[0];
}

test('expired overrides correlate against the configured scope when entity duplicates user', function () {
    var desired = f.desired();
    var observed = clean();
    var policy = f.policy({ budgetScopeMap: {
        enterprise: 'enterprise',
        universal_user: 'multi_user',
        cost_center: 'cost_center',
        cost_center_user: 'multi_user',
        override: 'person_limit'
    } });
    desired.budgets.push({ scope: 'override', user: 'ada', amount: 100, preventUsage: true, expiry: '2026-10-01' });
    observed.budgets.push({
        id: 'expired-custom-scope',
        budget_scope: 'person_limit',
        budget_entity_name: 'ada',
        user: 'ada',
        budget_amount: 100,
        prevent_further_usage: true
    });

    assert.equal(one(detect(desired, observed, null, { policy: policy }), 'expired_override_active').details.budgetId,
        'expired-custom-scope');
});

test('a shared configured scope retains entity identity when an observed budget has no user', function () {
    var desired = f.desired();
    var observed = clean();
    var policy = f.policy({ budgetScopeMap: {
        enterprise: 'enterprise',
        universal_user: 'shared_limit',
        cost_center: 'shared_limit',
        cost_center_user: 'shared_limit',
        override: 'shared_limit'
    } });
    desired.budgets.push({ scope: 'override', user: 'ada', amount: 100, preventUsage: true, expiry: '2026-10-01' });
    observed.budgets.push(
        { id: 'center-platform', budget_scope: 'shared_limit', budget_entity_name: 'Platform', budget_amount: 500, prevent_further_usage: true },
        { id: 'center-data', budget_scope: 'shared_limit', budget_entity_name: 'Data', budget_amount: 600, prevent_further_usage: true },
        { id: 'expired-custom-scope', budget_scope: 'shared_limit', budget_entity_name: 'ada', user: 'ada', budget_amount: 100, prevent_further_usage: true }
    );

    var items = detect(desired, observed, null, { policy: policy });
    assert.equal(items.filter(function (item) { return item.check === 'overlapping_budgets'; }).length, 0);
    assert.equal(one(items, 'expired_override_active').details.budgetId, 'expired-custom-scope');
});

test('zero-user keys preserve the case-sensitive configured budget scope', function () {
    var observed = clean();
    var policy = f.policy({ budgetScopeMap: {
        enterprise: 'enterprise',
        universal_user: 'user',
        cost_center: 'cost_center',
        cost_center_user: 'center_user',
        override: 'USER'
    } });
    observed.budgets.push(
        { id: 'same-id', budget_scope: 'USER', user: 'Ada', budget_amount: 0 },
        { id: 'same-id', budget_scope: 'user', user: 'ada', budget_amount: 0 }
    );

    var zeros = detect(f.desired(), observed, null, { policy: policy }).filter(function (item) {
        return item.check === 'user_budget_zero';
    });
    assert.equal(zeros.length, 2);
    assert.notEqual(zeros[0].key, zeros[1].key);
});

test('conflicting-team identities are indexed per login and remain deterministic', function () {
    var desired = f.desired();
    var logins = [];
    var i;
    for (i = 0; i < 40; i++) { logins.push('member-' + i); }
    desired.fundingTeams = [
        { slug: 'alpha-team', costCenter: 'Platform' },
        { slug: 'data-team', costCenter: 'Data' }
    ];
    desired.teamMembers = { 'alpha-team': logins, 'data-team': logins };
    desired.costCenters.push({ name: 'Data' });
    var reversed = f.clone(desired);
    reversed.fundingTeams.reverse();
    reversed.teamMembers = { 'data-team': logins.slice(), 'alpha-team': logins.slice() };

    var first = detect(desired, clean()).filter(function (item) {
        return item.check === 'user_in_teams_of_two_cost_centers';
    });
    var second = detect(reversed, clean()).filter(function (item) {
        return item.check === 'user_in_teams_of_two_cost_centers';
    });
    assert.equal(first.length, logins.length);
    assert.deepEqual(first.map(function (item) { return item.key; }).sort(),
        second.map(function (item) { return item.key; }).sort());
});

test('a current override configuration suppresses only its matching expired override', function () {
    var desired = f.desired();
    var observed = clean();
    function override(user, expiry) {
        return { scope: 'override', user: user, amount: 100, preventUsage: true, expiry: expiry };
    }
    desired.budgets.push(
        override('ada', '2026-10-01'),
        override('grace', '2026-10-01'),
        override('ada', '2026-11-30')
    );
    observed.budgets.push(
        { id: 'ada-budget', budget_scope: 'user', user: 'ada', budget_amount: 100, prevent_further_usage: true },
        { id: 'grace-budget', budget_scope: 'user', user: 'grace', budget_amount: 100, prevent_further_usage: true }
    );

    var expired = detect(desired, observed).filter(function (item) {
        return item.check === 'expired_override_active';
    });
    assert.deepEqual(expired.map(function (item) { return item.details.budgetId; }), ['grace-budget']);
});
