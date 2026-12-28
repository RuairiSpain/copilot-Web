'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var f = require('./plan-fixtures');
var util = require('../lib/util');

/* GitHub as desired(), plus the budget the UNALLOCATED fallback also needs (PRD: every cost center has a budget). */
function clean() {
    var o = f.observedMatching();
    o.budgets.push({ id: 'b-2', budget_scope: 'cost_center', budget_entity_name: 'UNALLOCATED-acme-platform', budget_amount: 100, prevent_further_usage: true });
    return o;
}

function detect(observed, usage, options, desired) {
    var opts = { today: f.TODAY, policy: f.policy() };
    var k;
    for (k in options || {}) { if (Object.prototype.hasOwnProperty.call(options, k)) { opts[k] = options[k]; } }
    return lib.detectAnomalies(desired || f.desired(), observed, usage || {}, opts);
}

function checks(items) { return items.map(function (i) { return i.check; }); }
function one(items, check) { return items.filter(function (i) { return i.check === check; })[0]; }

function range(from, to) {
    var out = [];
    var d = new Date(from + 'T00:00:00Z');
    var end = new Date(to + 'T00:00:00Z');
    while (d <= end) { out.push(d.toISOString().slice(0, 10)); d = new Date(d.getTime() + 86400000); }
    return out;
}

test('a clean estate has no anomalies', function () {
    assert.deepEqual(detect(clean()), []);
});

test('today is required, because the engine never reads a clock', function () {
    assert.throws(function () { lib.detectAnomalies(f.desired(), clean(), {}, {}); }, /detectAnomalies: today is required/);
});

test('today must be a real canonical calendar date', function () {
    ['2026-2-01', '2026-02-29', '2026-04-31', '2026-13-01', '2026-01-00', '2026-01-01T00:00:00Z', 20261031].forEach(function (today) {
        assert.throws(function () { detect(clean(), {}, { today: today }); }, /valid YYYY-MM-DD/);
    });
    assert.doesNotThrow(function () { detect(clean(), {}, { today: '2024-02-29' }); });
});

test('a cost center with no budget is high severity', function () {
    var o = clean();
    o.budgets = o.budgets.filter(function (b) { return b.budget_entity_name !== 'Platform'; });
    var items = detect(o);
    assert.deepEqual(checks(items), ['cost_center_budget']);
    assert.equal(items[0].severity, 'high');
    assert.equal(items[0].subject, 'CostCenter:Platform');
    assert.equal(items[0].details.reason, 'no_budget');
});

test('a cost center whose budget does not stop usage is high severity', function () {
    var o = clean();
    o.budgets[0].prevent_further_usage = false;
    var d = detect(o)[0];
    assert.equal(d.details.reason, 'stop_usage_off');
    assert.equal(d.severity, 'high');
});

test('the UNALLOCATED fallback needs a budget like any other cost center', function () {
    var o = f.observedMatching();
    var items = detect(o);
    assert.deepEqual(items.map(function (i) { return i.subject; }), ['CostCenter:UNALLOCATED-acme-platform']);
});

test('a licensed user in no cost center is high severity; an unlicensed one is ignored', function () {
    var d = f.desired();
    d.users.push({ login: 'nobody', licensed: true });
    d.users.push({ login: 'contractor', licensed: false });
    var items = detect(clean(), null, null, d);
    assert.deepEqual(items.map(function (i) { return i.subject; }), ['User:nobody']);
    assert.equal(items[0].severity, 'high');
    assert.match(items[0].message, /is in no cost center/);
});

test('a licensed user sitting in an UNALLOCATED cost center is high severity', function () {
    var o = clean();
    o.costCenters[0].resources.push({ type: 'User', name: 'parked' });
    var d = f.desired();
    d.users.push({ login: 'parked', licensed: true });
    var item = detect(o, null, null, d)[0];
    assert.equal(item.check, 'licensed_user_unallocated');
    assert.match(item.message, /fallback cost center UNALLOCATED-acme-platform/);
});

test('a licensed user with no placement of their own falls back to their org, which counts as UNALLOCATED', function () {
    var d = f.desired();
    d.users.push({ login: 'newbie', licensed: true, org: 'acme-platform' });
    var item = detect(clean(), null, null, d)[0];
    assert.equal(item.details.center, 'UNALLOCATED-acme-platform');
});

test('a user is placed through the team they belong to, as GitHub sees it', function () {
    var o = clean();
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.type !== 'Team'; });
    assert.deepEqual(detect(o).map(function (i) { return i.subject; }), ['User:ada', 'User:grace']);
});

test('a user in funding teams of two cost centers is high severity', function () {
    var d = f.desired();
    d.costCenters.push({ name: 'Data' });
    d.fundingTeams.push({ slug: 'data-sci', costCenter: 'Data' });
    d.teamMembers['data-sci'] = ['ada'];
    var o = clean();
    o.costCenters.push({ id: 'cc-3', name: 'Data', state: 'active', resources: [{ type: 'Team', name: 'data-sci' }] });
    o.budgets.push({ id: 'b-3', budget_scope: 'cost_center', budget_entity_name: 'Data', budget_amount: 10, prevent_further_usage: true });
    var item = one(detect(o, null, null, d), 'user_in_teams_of_two_cost_centers');
    assert.equal(item.severity, 'high');
    assert.equal(item.subject, 'User:ada');
});

test('two budgets for the same target are medium severity, with their ids', function () {
    var o = clean();
    o.budgets.push({ id: 'b-9', budget_scope: 'cost_center', budget_entity_name: 'platform', budget_amount: 5000, prevent_further_usage: true });
    var item = detect(o)[0];
    assert.equal(item.check, 'overlapping_budgets');
    assert.equal(item.severity, 'medium');
    assert.deepEqual(item.details.budgetIds, ['b-1', 'b-9']);
});

test('a per-user budget of $0 is medium severity', function () {
    var o = clean();
    o.budgets.push({ id: 'b-5', budget_scope: 'user', budget_entity_name: '', user: 'ada', budget_amount: 0, prevent_further_usage: true });
    o.budgets.push({ id: 'b-6', budget_scope: 'multi_user', budget_entity_name: 'Platform', budget_amount: 0, prevent_further_usage: true });
    o.budgets.push({ id: 'b-7', budget_scope: 'cost_center', budget_entity_name: 'Other', budget_amount: 0, prevent_further_usage: true });
    var zeros = detect(o).filter(function (i) { return i.check === 'user_budget_zero'; });
    assert.deepEqual(zeros.map(function (i) { return i.details.budgetId; }).sort(), ['b-5', 'b-6']);
    zeros.forEach(function (z) { assert.equal(z.severity, 'medium'); });
});

test('repos with no property or an invalid value are medium severity, and a likely fix is proposed', function () {
    var o = clean();
    o.repoProperties = [
        { org: 'acme-platform', repo: 'fine', value: 'platform' },
        { org: 'acme-platform', repo: 'bare', value: '' },
        { org: 'acme-platform', repo: 'typo', value: 'Platfrom' },
        { org: 'acme-platform', repo: 'wild', value: 'Marketing' }
    ];
    var items = detect(o).filter(function (i) { return i.check === 'repo_property'; });
    var by = {};
    items.forEach(function (i) { by[i.subject] = i; });
    assert.deepEqual(Object.keys(by).sort(), ['Repo:acme-platform/bare', 'Repo:acme-platform/typo', 'Repo:acme-platform/wild']);
    assert.equal(by['Repo:acme-platform/typo'].details.proposed, 'Platform');
    assert.match(by['Repo:acme-platform/typo'].message, /did you mean "Platform"/);
    assert.equal(by['Repo:acme-platform/wild'].details.proposed, null);
    assert.match(by['Repo:acme-platform/bare'].message, /no cost_center property/);
});

test('repo-property keys distinguish colliding values and migrate only from verified history', function () {
    var o = clean();
    o.repoProperties = [{ org: 'acme-platform', repo: 'app', value: 'ab' }];
    var first = one(detect(o), 'repo_property');
    o.repoProperties[0].value = 'bA';
    var second = one(detect(o), 'repo_property');
    assert.equal(util.hash('ab'), util.hash('bA'));
    assert.notEqual(first.key, second.key);
    var legacy = 'repo_property:Repo:acme-platform/app:' + util.hash('ab');
    assert.throws(function () { lib.reconcileAnomalies([second], [{ key: legacy, state: 'dismissed' }]); },
        function (e) { return e.kind === 'precondition'; });
    assert.equal(lib.migrateRepoPropertyAnomalyKey(legacy, 'ab'), first.key);
    assert.throws(function () { lib.migrateRepoPropertyAnomalyKey(legacy, 'different'); },
        function (e) { return e.kind === 'precondition'; });
    assert.throws(function () { lib.migrateRepoPropertyAnomalyKey(null, 'ab'); },
        function (e) { return e.kind === 'precondition'; });
    var existing = [{ key: lib.migrateRepoPropertyAnomalyKey(legacy, 'ab'), state: 'dismissed' }];
    assert.equal(lib.reconcileAnomalies([first], existing).unchanged.length, 1);
    assert.equal(lib.reconcileAnomalies([second], existing).create.length, 1);
    o.repoProperties.push({ org: 'acme-platform', repo: 'app', value: 'ab' });
    assert.equal(detect(o).filter(function (item) { return item.check === 'repo_property'; }).length, 2);
});

test('an override past its expiry that is still in GitHub is medium severity', function () {
    var d = f.desired();
    d.budgets.push({ scope: 'override', user: 'ada', amount: 100, preventUsage: true, expiry: '2026-10-28', override: true, costCenter: 'Platform' });
    var o = clean();
    o.budgets.push({ id: 'b-8', budget_scope: 'user', budget_entity_name: '', user: 'ada', budget_amount: 100, prevent_further_usage: true });
    var item = detect(o, null, null, d)[0];
    assert.equal(item.check, 'expired_override_active');
    assert.equal(item.severity, 'medium');
    assert.equal(item.details.budgetId, 'b-8');
    d.budgets[1].expiry = '2026-11-30';
    assert.deepEqual(detect(o, null, null, d), []);
    d.budgets[1].expiry = '2026-10-28';
    o.budgets.pop();
    assert.deepEqual(detect(o, null, null, d), []);
});

test('duplicate expired overrides yield only one detected and created anomaly', function () {
    var d = f.desired();
    var o = clean();
    var override = { scope: 'override', user: 'ada', amount: 100, preventUsage: true, expiry: '2026-10-28' };
    d.budgets.push(Object.assign({ state: 'approved' }, override));
    d.budgets.push(Object.assign({ state: 'retired' }, override));
    o.budgets.push({ id: 'b-8', budget_scope: 'user', user: 'ada', budget_amount: 100, prevent_further_usage: true });
    var items = detect(o, {}, {}, d).filter(function (item) { return item.check === 'expired_override_active'; });
    assert.equal(items.length, 1);
    assert.equal(lib.reconcileAnomalies(items, []).create.length, 1);
});

test('threshold alerts report only the highest level crossed, and nothing below 75%', function () {
    function alertFor(spend) {
        var usage = { daily: [{ date: '2026-10-15', costCenter: 'Platform', usd: spend }] };
        return one(detect(clean(), usage), 'budget_threshold');
    }
    assert.equal(alertFor(700), undefined);
    assert.equal(alertFor(750).details.level, 75);
    assert.equal(alertFor(899).details.level, 75);
    assert.equal(alertFor(900).details.level, 90);
    assert.equal(alertFor(1000).details.level, 100);
    assert.equal(alertFor(1400).details.level, 100);
    assert.equal(alertFor(910).severity, 'alert');
    assert.match(alertFor(910).message, /"Platform" is at 91% of its \$1000 budget \(\$910\.00 spent this month\)/);
});

test('spend counts only this month, and only up to today', function () {
    var usage = { daily: [
        { date: '2026-09-30', costCenter: 'Platform', usd: 5000 },
        { date: '2026-10-10', costCenter: 'Platform', usd: 400 },
        { date: '2026-10-20', costCenter: 'Platform', usd: 400 },
        { date: '2026-11-01', costCenter: 'Platform', usd: 9000 }
    ] };
    assert.equal(one(detect(clean(), usage), 'budget_threshold').details.spent, 800);
});

test('a new level in the same month is a new alert; the same level is the same alert', function () {
    function key(spend, today) {
        return one(detect(clean(), { daily: [{ date: today, costCenter: 'Platform', usd: spend }] }, { today: today }), 'budget_threshold').key;
    }
    assert.equal(key(760, '2026-10-15'), key(780, '2026-10-20'));
    assert.notEqual(key(760, '2026-10-15'), key(950, '2026-10-20'));
});

test('thresholds can be changed, and a pool is checked the same way', function () {
    var usage = { daily: [{ date: '2026-10-15', costCenter: 'Platform', usd: 600 }], pools: { Platform: 700 } };
    assert.equal(one(detect(clean(), usage), 'budget_threshold'), undefined);
    var pool = one(detect(clean(), usage), 'pool_threshold');
    assert.equal(pool.details.level, 75);
    assert.match(pool.message, /of its \$700 pool/);
    assert.equal(one(detect(clean(), usage, { thresholds: [50] }), 'budget_threshold').details.level, 50);
});

test('a spend spike is the latest day against the daily average of the 28 days before it', function () {
    var rows = range('2026-10-03', '2026-10-30').map(function (d) { return { date: d, login: 'dmurphy', usd: 10 }; });
    rows.push({ date: '2026-10-31', login: 'dmurphy', usd: 90 });
    var items = detect(clean(), { userDaily: rows });
    var spike = one(items, 'spend_spike');
    assert.equal(spike.subject, 'User:dmurphy');
    assert.equal(spike.severity, 'medium');
    assert.equal(spike.details.average, 10);
    assert.match(spike.message, /dmurphy spent \$90\.00 on 2026-10-31, 9x the 28-day daily average of \$10\.00/);
});

test('no spike for an ordinary day, a small amount, or too little history', function () {
    var base = range('2026-10-03', '2026-10-30').map(function (d) { return { date: d, login: 'dmurphy', usd: 10 }; });
    function run(today, rows) { return one(detect(clean(), { userDaily: rows }), 'spend_spike'); }
    assert.equal(run(0, base.concat([{ date: '2026-10-31', login: 'dmurphy', usd: 25 }])), undefined, 'under 3x');
    var quiet = range('2026-10-03', '2026-10-30').map(function (d) { return { date: d, login: 'q', usd: 0.5 }; });
    assert.equal(run(0, quiet.concat([{ date: '2026-10-31', login: 'q', usd: 20 }])), undefined, 'under the minimum amount');
    assert.equal(run(0, [{ date: '2026-10-29', login: 'new', usd: 1 }, { date: '2026-10-31', login: 'new', usd: 300 }]), undefined, 'not enough history');
});

test('spend spikes cover cost centers too, and the multiplier is configurable', function () {
    var rows = range('2026-10-03', '2026-10-30').map(function (d) { return { date: d, costCenter: 'Platform', usd: 40 }; });
    rows.push({ date: '2026-10-31', costCenter: 'Platform', usd: 130 });
    var spike = one(detect(clean(), { daily: rows }), 'spend_spike');
    assert.equal(spike.subject, 'CostCenter:Platform');
    assert.equal(spike.details.kind, 'center');
    assert.equal(one(detect(clean(), { daily: rows }, { spike: { multiplier: 4 } }), 'spend_spike'), undefined, '3.25x is under 4x');
});

test('a spike below the multiplier is not reported and one above it takes the configured severity', function () {
    var rows = range('2026-10-03', '2026-10-30').map(function (d) { return { date: d, costCenter: 'Platform', usd: 40 }; });
    rows.push({ date: '2026-10-31', costCenter: 'Platform', usd: 150 });
    var s = one(detect(clean(), { daily: rows }, { spike: { severity: 'high' } }), 'spend_spike');
    assert.equal(s.subject, 'CostCenter:Platform');
    assert.equal(s.severity, 'high');
});

test('items are ordered high, medium, then alert, and detection is deterministic', function () {
    var o = clean();
    o.budgets = o.budgets.filter(function (b) { return b.budget_entity_name !== 'Platform'; });
    o.budgets.push({ id: 'b-5', budget_scope: 'user', budget_entity_name: '', user: 'ada', budget_amount: 0, prevent_further_usage: true });
    var usage = { daily: [{ date: '2026-10-15', costCenter: 'UNALLOCATED-acme-platform', usd: 95 }] };
    var a = detect(o, usage);
    assert.deepEqual(a.map(function (i) { return i.severity; }), ['high', 'medium', 'alert']);
    assert.equal(JSON.stringify(a), JSON.stringify(detect(o, usage)));
    assert.equal(new Set(a.map(function (i) { return i.key; })).size, a.length);
});

test('checks that need usage or repo data are skipped when it is not supplied', function () {
    assert.deepEqual(detect(clean(), undefined), []);
    assert.deepEqual(detect(clean(), {}), []);
});

test('reconcile: open, dismissed and accepted anomalies are not raised again; resolved ones can recur', function () {
    var o = clean();
    o.budgets[0].prevent_further_usage = false;
    var d = detect(o);
    assert.equal(lib.reconcileAnomalies(d, []).create.length, 1);
    ['open', 'dismissed', 'accepted'].forEach(function (state) {
        var r = lib.reconcileAnomalies(d, [{ key: d[0].key, state: state }]);
        assert.equal(r.create.length, 0, state);
        assert.equal(r.unchanged.length, 1, state);
    });
    assert.equal(lib.reconcileAnomalies(d, [{ key: d[0].key, state: 'resolved' }]).create.length, 1);
});

test('reconcile: an open anomaly resolves when the condition goes, but a dismissed one is left alone', function () {
    var o = clean();
    o.budgets[0].prevent_further_usage = false;
    var d = detect(o);
    var fixed = detect(clean());
    assert.deepEqual(lib.reconcileAnomalies(fixed, [{ key: d[0].key, state: 'open' }]).resolve, [d[0].key]);
    assert.deepEqual(lib.reconcileAnomalies(fixed, [{ key: d[0].key, state: 'dismissed' }]).resolve, []);
    assert.deepEqual(lib.reconcileAnomalies(fixed, [{ key: d[0].key, state: 'accepted' }]).resolve, []);
});

test('usage dated later in the same month than today is ignored', function () {
    var usage = { daily: [
        { date: '2026-10-10', costCenter: 'Platform', usd: 400 },
        { date: '2026-10-25', costCenter: 'Platform', usd: 9000 }
    ] };
    assert.equal(one(detect(clean(), usage, { today: '2026-10-20' }), 'budget_threshold'), undefined);
    assert.equal(one(detect(clean(), usage, { today: '2026-10-25' }), 'budget_threshold').details.level, 100);
});

test('a repo ServiceNow has a record for is reported once, as drift, not also as an anomaly', function () {
    var o = clean();
    o.repoProperties = [
        { org: 'acme-platform', repo: 'api', value: 'Platfrom' },
        { org: 'acme-platform', repo: 'stray', value: 'Platfrom' }
    ];
    var items = detect(o).filter(function (i) { return i.check === 'repo_property'; });
    assert.deepEqual(items.map(function (i) { return i.subject; }), ['Repo:acme-platform/stray']);
    var drift = lib.detectDrift(f.desired(), o, { policy: f.policy(), today: f.TODAY }).filter(function (i) { return i.type === 'repo_property_drift'; });
    assert.deepEqual(drift.map(function (i) { return i.subject; }), ['Repo:acme-platform/api']);
});

test('a known repo whose missing or invalid property matches ServiceNow is still an anomaly, because drift is silent', function () {
    var o = clean();
    var d = f.desired();
    d.repos = [{ org: 'acme-platform', repo: 'api', costCenterValue: '' }, { org: 'acme-platform', repo: 'web', costCenterValue: 'Platfrom' }];
    o.repoProperties = [{ org: 'acme-platform', repo: 'api', value: '' }, { org: 'acme-platform', repo: 'web', value: 'Platfrom' }];
    var items = detect(o, {}, undefined, d).filter(function (i) { return i.check === 'repo_property'; });
    assert.deepEqual(items.map(function (i) { return i.subject; }).sort(), ['Repo:acme-platform/api', 'Repo:acme-platform/web']);
    var drift = lib.detectDrift(d, o, { policy: f.policy(), today: f.TODAY }).filter(function (i) { return i.type === 'repo_property_drift'; });
    assert.deepEqual(drift, []);
});

test('usage and duplicate-budget keys are stable across case and input order', function () {
    var first = clean();
    var second = clean();
    var usageA = { daily: [
        { date: '2026-10-15', costCenter: 'Platform', usd: 400 },
        { date: '2026-10-15', costCenter: 'PLATFORM', usd: 350 }
    ] };
    var usageB = { daily: [
        { date: '2026-10-15', costCenter: 'platform', usd: 350 },
        { date: '2026-10-15', costCenter: 'platform', usd: 400 }
    ] };
    var foundA, foundB;
    first.budgets.push(
        { id: 'b-9', budget_scope: 'cost_center', budget_entity_name: 'platform', budget_amount: 1200, prevent_further_usage: true },
        { id: 'b-3', budget_scope: 'cost_center', budget_entity_name: 'PLATFORM', budget_amount: 1300, prevent_further_usage: true }
    );
    second.budgets.push(
        { id: 'b-3', budget_scope: 'cost_center', budget_entity_name: 'Platform', budget_amount: 1300, prevent_further_usage: true },
        { id: 'b-9', budget_scope: 'cost_center', budget_entity_name: 'PLATFORM', budget_amount: 1200, prevent_further_usage: true }
    );
    foundA = detect(first, usageA);
    foundB = detect(second, usageB);
    assert.equal(one(foundA, 'budget_threshold').key, one(foundB, 'budget_threshold').key);
    assert.equal(one(foundA, 'overlapping_budgets').key, one(foundB, 'overlapping_budgets').key);
    assert.deepEqual(one(foundA, 'overlapping_budgets').details.budgetIds, ['b-1', 'b-3', 'b-9']);
});

test('a cost center finding includes every duplicate budget that leaves usage enabled', function () {
    var o = clean();
    o.budgets.push(
        { id: 'b-10', budget_scope: 'cost_center', budget_entity_name: 'Platform', budget_amount: 900, prevent_further_usage: false },
        { id: 'b-11', budget_scope: 'cost_center', budget_entity_name: 'platform', budget_amount: 800, prevent_further_usage: false }
    );
    var item = one(detect(o), 'cost_center_budget');
    assert.deepEqual(item.details.budgetIds, ['b-10', 'b-11']);
    assert.equal(item.details.budgetId, 'b-10');
});

test('a configured custom fallback center is recognized for licensed users', function () {
    var d = f.desired();
    var o = clean();
    d.orgs[0].fallbackCostCenter = 'Shared Services';
    d.users.push({ login: 'shared-user', licensed: true, org: 'acme-platform' });
    o.costCenters[0].name = 'Shared Services';
    var item = detect(o, null, null, d).filter(function (i) {
        return i.check === 'licensed_user_unallocated' && i.subject === 'User:shared-user';
    })[0];
    assert.equal(item.subject, 'User:shared-user');
    assert.equal(item.details.center, 'Shared Services');
});

test('team placement uses sorted team precedence, independent of member-map insertion order', function () {
    var d = f.desired();
    var o = clean();
    d.fundingTeams = [
        { slug: 'z-team', costCenter: 'Platform' },
        { slug: 'a-team', costCenter: 'Platform' }
    ];
    d.teamMembers = { 'z-team': ['new-user'], 'a-team': ['new-user'] };
    d.users.push({ login: 'new-user', licensed: true });
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.type !== 'Team'; });
    o.costCenters[1].resources.push({ type: 'Team', name: 'z-team' });
    o.costCenters[0].resources.push({ type: 'Team', name: 'a-team' });
    var item = detect(o, null, null, d).filter(function (i) {
        return i.check === 'licensed_user_unallocated' && i.subject === 'User:new-user';
    })[0];
    assert.equal(item.subject, 'User:new-user');
    assert.equal(item.details.center, 'UNALLOCATED-acme-platform');
});

test('zero user-budget detection honors the configured GitHub scope names', function () {
    var o = clean();
    o.budgets = [
        { id: 'scope-override', budget_scope: 'person_limit', user: 'ada', budget_amount: 0 },
        { id: 'scope-all', budget_scope: 'all_people', budget_entity_name: 'Platform', budget_amount: 0 },
        { id: 'scope-center', budget_scope: 'center_person', budget_entity_name: 'Platform', budget_amount: 0 },
        { id: 'scope-default', budget_scope: 'user', user: 'grace', budget_amount: 0 }
    ];
    var items = detect(o, null, { policy: f.policy({ budgetScopeMap: {
        override: 'person_limit',
        universal_user: 'all_people',
        cost_center_user: 'center_person'
    } }) }).filter(function (i) { return i.check === 'user_budget_zero'; });
    assert.deepEqual(items.map(function (i) { return i.details.budgetId; }).sort(),
        ['scope-all', 'scope-center', 'scope-override']);
});

test('pool names compare case-insensitively and use the lowest matching limit', function () {
    var usage = {
        daily: [{ date: '2026-10-15', costCenter: 'Platform', usd: 600 }],
        pools: { platform: 900, PLATFORM: 700 }
    };
    var pool = one(detect(clean(), usage), 'pool_threshold');
    assert.equal(pool.details.pool, 700);
    assert.equal(pool.details.level, 75);
});

test('spike history is per series and a zero average uses the configured floor', function () {
    var rows = range('2026-10-24', '2026-10-30').map(function (date) {
        return { date: date, login: 'quiet-user', usd: 0 };
    });
    rows.push({ date: '2026-10-31', login: 'quiet-user', usd: 25 });
    rows.push({ date: '2026-10-30', login: 'new-user', usd: 0 });
    rows.push({ date: '2026-10-31', login: 'new-user', usd: 300 });
    var spikes = detect(clean(), { userDaily: rows }).filter(function (i) { return i.check === 'spend_spike'; });
    assert.deepEqual(spikes.map(function (i) { return i.subject; }), ['User:quiet-user']);
    assert.equal(spikes[0].details.average, 0);
    assert.match(spikes[0].message, /using a \$5\.00 floor/);
});

test('reconciliation preserves open findings when the required source data is unavailable', function () {
    var o = clean();
    o.repoProperties = [{ org: 'acme-platform', repo: 'bad', value: 'unknown' }];
    var usage = {
        daily: [{ date: '2026-10-15', costCenter: 'Platform', usd: 800 }],
        pools: { Platform: 700 }
    };
    var found = detect(o, usage);
    var existing = found.map(function (i) { return { key: i.key, state: 'open' }; });
    var partial = detect(clean(), {});
    assert.deepEqual(lib.reconcileAnomalies(partial, existing).resolve, []);
});

test('resolved budget and pool threshold findings stay suppressed while thresholds remain active', function () {
    var usage = {
        daily: [{ date: '2026-10-15', costCenter: 'Platform', usd: 800 }],
        pools: { Platform: 700 }
    };
    var found = detect(clean(), usage);
    var thresholds = found.filter(function (i) {
        return i.check === 'budget_threshold' || i.check === 'pool_threshold';
    });
    var reconciled = lib.reconcileAnomalies(thresholds, thresholds.map(function (i) {
        return { key: i.key, state: 'resolved' };
    }));
    assert.equal(reconciled.create.length, 0);
    assert.deepEqual(reconciled.unchanged.map(function (i) { return i.key; }).sort(),
        thresholds.map(function (i) { return i.key; }).sort());
});

test('funding-team conflict keys do not depend on team declaration order', function () {
    var first = f.desired();
    first.costCenters.push({ name: 'Data' });
    first.fundingTeams = [
        { slug: 'alpha-team', costCenter: 'Platform' },
        { slug: 'zeta-team', costCenter: 'Data' }
    ];
    first.teamMembers = { 'alpha-team': ['ada'], 'zeta-team': ['ada'] };
    var second = f.clone(first);
    second.fundingTeams.reverse();
    second.teamMembers = { 'zeta-team': ['ada'], 'alpha-team': ['ada'] };
    var oneConflict = one(detect(clean(), null, null, first), 'user_in_teams_of_two_cost_centers');
    var otherConflict = one(detect(clean(), null, null, second), 'user_in_teams_of_two_cost_centers');
    assert.equal(oneConflict.key, otherConflict.key);
});

test('expired overrides ignore drafts, superseded entries, and mismatching observed budgets', function () {
    function override(state, expiry, amount) {
        return {
            scope: 'override', state: state, user: 'ada', amount: amount,
            preventUsage: true, expiry: expiry, costCenter: 'Platform'
        };
    }
    function observedBudget(amount, stop) {
        var o = clean();
        o.budgets.push({
            id: 'override-budget', budget_scope: 'user', budget_entity_name: '',
            user: 'ada', budget_amount: amount, prevent_further_usage: stop
        });
        return o;
    }
    var draft = f.desired();
    draft.budgets.push(override('draft', '2026-10-01', 100));
    assert.equal(one(detect(observedBudget(100, true), null, null, draft), 'expired_override_active'), undefined);

    var superseded = f.desired();
    superseded.budgets.push(override('approved', '2026-10-01', 100));
    superseded.budgets.push(override('approved', '2026-11-30', 100));
    assert.equal(one(detect(observedBudget(100, true), null, null, superseded), 'expired_override_active'), undefined);

    var expired = f.desired();
    expired.budgets.push(override('approved', '2026-10-01', 100));
    assert.equal(one(detect(observedBudget(200, true), null, null, expired), 'expired_override_active'), undefined);
    assert.equal(one(detect(observedBudget(100, false), null, null, expired), 'expired_override_active'), undefined);
});

test('usage series safely accept prototype-named logins', function () {
    var rows = [];
    ['__proto__', 'constructor'].forEach(function (login) {
        range('2026-10-24', '2026-10-30').forEach(function (date) {
            rows.push({ date: date, login: login, usd: 0 });
        });
        rows.push({ date: '2026-10-31', login: login, usd: 25 });
    });
    var spikes = detect(clean(), { userDaily: rows }).filter(function (i) { return i.check === 'spend_spike'; });
    assert.deepEqual(spikes.map(function (i) { return i.subject; }), ['User:__proto__', 'User:constructor']);
});

test('a repo that was read and has no property row is a missing-property anomaly when drift is silent', function () {
    var o = clean();
    var d = f.desired();
    d.repos = [{ org: 'acme-platform', repo: 'api', costCenterValue: '' }];
    o.checkedRepos = [{ org: 'acme-platform', repo: 'api' }, { org: 'acme-platform', repo: 'stray' }];
    var items = detect(o, {}, undefined, d).filter(function (i) { return i.check === 'repo_property'; });
    assert.deepEqual(items.map(function (i) { return i.subject; }).sort(), ['Repo:acme-platform/api', 'Repo:acme-platform/stray']);
    assert.equal(items[0].details.value, null);
    assert.equal(detect(o, {}, undefined, d).availability.repo, true, 'the repo check counts as run, so reconcile can resolve its findings');
});

test('a repo listed both as a row and as checked is reported once', function () {
    var o = clean();
    o.repoProperties = [{ org: 'acme-platform', repo: 'stray', value: 'Nowhere' }];
    o.checkedRepos = [{ org: 'acme-platform', repo: 'stray' }];
    var items = detect(o).filter(function (i) { return i.check === 'repo_property'; });
    assert.equal(items.length, 1);
    assert.equal(items[0].details.value, 'Nowhere');
});

test('a repo property finding resolves only for a repo that was read in the later sync', function () {
    var first = clean();
    first.repoProperties = [{ org: 'acme-platform', repo: 'a', value: 'Nowhere' }, { org: 'acme-platform', repo: 'b', value: 'Elsewhere' }];
    var open = detect(first).filter(function (i) { return i.check === 'repo_property'; }).map(function (i) { return { key: i.key, state: 'open' }; });
    assert.equal(open.length, 2);

    var later = clean();
    later.checkedRepos = [{ org: 'acme-platform', repo: 'b' }];
    var result = lib.reconcileAnomalies(detect(later), open);
    var resolved = result.resolve.filter(function (k) { return k.indexOf('repo_property:') === 0; });
    assert.equal(resolved.length, 1, 'b was read and now has no property row, so its old finding resolves (a new missing-property one is raised)');
    assert.match(resolved[0], /^repo_property:Repo:acme-platform\/b:/);
    assert.ok(result.resolve.every(function (k) { return k.indexOf('Repo:acme-platform/a:') === -1; }), 'a was never read, so its finding stays open');
});

test('budget and pool thresholds use accurate fractional monthly sums at boundaries', function () {
    var o = clean();
    var rows = range('2026-10-01', '2026-10-30').map(function (date) {
        return { date: date, costCenter: 'Platform', usd: 0.7 };
    });
    o.budgets[0].budget_amount = 28;
    var items = detect(o, { daily: rows, pools: { Platform: 21 } });
    var budget = one(items, 'budget_threshold');
    var pool = one(items, 'pool_threshold');
    assert.equal(budget.details.level, 75);
    assert.equal(budget.details.percent, 75);
    assert.match(budget.message, /at 75%/);
    assert.equal(pool.details.level, 100);
    assert.equal(pool.details.percent, 100);
    assert.match(pool.message, /at 100%/);
    rows[0].usd = 0.699999;
    items = detect(o, { daily: rows, pools: { Platform: 21 } });
    assert.equal(one(items, 'budget_threshold'), undefined);
    assert.equal(one(items, 'pool_threshold').details.level, 90);
    assert.equal(one(items, 'pool_threshold').details.percent, 99);
});

test('null and undefined team member lists are treated as empty', function () {
    var d = f.desired();
    var o = clean();
    d.teamMembers['platform-eng'] = null;
    d.teamMembers.empty = undefined;
    d.fundingTeams.push({ slug: 'empty', costCenter: 'Platform' });
    o.costCenters[1].resources.push({ type: 'Team', name: 'empty' });
    [true, false].forEach(function (teamsSupported) {
        var opts = { policy: f.policy({ teamsSupported: teamsSupported }) };
        assert.doesNotThrow(function () { detect(o, {}, opts, d); });
        assert.doesNotThrow(function () { lib.plan(d, o, opts.policy, f.TODAY); });
    });
});
