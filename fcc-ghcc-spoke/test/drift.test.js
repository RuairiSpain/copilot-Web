'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var h = require('./helpers');
var f = require('./plan-fixtures');

function detect(observed, options, desired) {
    var opts = { policy: f.policy(), today: f.TODAY };
    var k;
    for (k in options || {}) { if (Object.prototype.hasOwnProperty.call(options, k)) { opts[k] = options[k]; } }
    return lib.detectDrift(desired || f.desired(), observed, opts);
}

function types(items) {
    return items.map(function (i) { return i.type; });
}

function find(items, type) {
    return items.filter(function (i) { return i.type === type; })[0];
}

test('no drift when GitHub matches what ServiceNow applied', function () {
    assert.deepEqual(detect(f.observedMatching()), []);
});

test('an edited budget is drift, with a revert and an accept option', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    var items = detect(o);
    assert.deepEqual(types(items), ['budget_changed']);
    var d = items[0];
    assert.equal(d.desired, '$1000, stop usage on');
    assert.equal(d.observed, '$5000, stop usage on');
    assert.deepEqual(d.actions, ['remediate', 'accept']);
    assert.equal(d.remediation.operations[0].kind, 'update_budget');
    assert.equal(d.remediation.operations[0].githubId, 'b-1');
    assert.deepEqual(d.accept.set, { budget: 'Budget:cost_center:Platform', amount: 5000, preventUsage: true });
});

test('stop usage switched off is drift too', function () {
    var o = f.observedMatching();
    o.budgets[0].prevent_further_usage = false;
    assert.equal(find(detect(o), 'budget_changed').observed, '$1000, stop usage off');
});

test('every org starts in report mode, so nothing remediates by itself (X1)', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    var d = detect(o)[0];
    assert.equal(d.mode, 'report');
    assert.equal(d.autoRemediate, false);
});

test('a budget change auto-remediates once its type is set to auto', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    var d = detect(o, { modes: { defaults: { budget_changed: 'auto' } } })[0];
    assert.equal(d.mode, 'auto');
    assert.equal(d.autoRemediate, true);
});

test('membership and move drift can never run above approve mode, and say why', function () {
    var o = f.observedMatching();
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.name !== 'linus'; });
    var d = detect(o, { modes: { defaults: { membership_changed: 'auto', resource_moved: 'auto' } } })[0];
    assert.equal(d.type, 'membership_changed');
    assert.equal(d.configuredMode, 'auto');
    assert.equal(d.mode, 'approve');
    assert.equal(d.autoRemediate, false);
    assert.match(d.modeNote, /lowered from auto/);
});

test('a user removed from a cost center outside the spoke is drift; the fix adds them back after approval', function () {
    var o = f.observedMatching();
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.name !== 'linus'; });
    var d = detect(o)[0];
    assert.equal(d.subject, 'User:linus');
    assert.equal(d.remediation.requiresApproval, true);
    assert.deepEqual(d.remediation.operations[0].resources, [{ type: 'User', name: 'linus' }]);
});

test('a resource added outside the spoke to a managed cost center is drift; the fix removes it', function () {
    var o = f.observedMatching();
    o.costCenters[1].resources.push({ type: 'User', name: 'mallory' });
    var d = detect(o)[0];
    assert.equal(d.type, 'membership_changed');
    assert.equal(d.subject, 'User:mallory');
    assert.equal(d.remediation.operations[0].kind, 'remove_resources');
});

test('extras in an unmanaged cost center are left alone', function () {
    var o = f.observedMatching();
    o.costCenters[1].resources.push({ type: 'User', name: 'mallory' });
    var d = f.desired();
    d.costCenters[1].managed = false;
    assert.deepEqual(detect(o, {}, d), []);
});

test('a resource in another cost center is a move: alert, with a move request, never an automatic fix (R5)', function () {
    var o = f.observedMatching();
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.name !== 'linus'; });
    o.costCenters.push({ id: 'cc-3', name: 'Data', state: 'active', resources: [{ type: 'User', name: 'linus' }] });
    var d = detect(o, { modes: { defaults: { resource_moved: 'auto' } } });
    var moved = find(d, 'resource_moved');
    assert.ok(moved);
    assert.deepEqual(moved.moveRequest, { type: 'User', name: 'linus', from: 'Data', to: 'Platform' });
    assert.equal(moved.remediation, null);
    assert.equal(moved.autoRemediate, false);
    assert.deepEqual(moved.actions, ['request_move', 'accept']);
    assert.equal(find(d, 'unmanaged_object').subject, 'CostCenter:Data');
});

test('a deleted cost center leaves dependent drift visible without executable repairs', function () {
    var o = f.observedMatching();
    o.costCenters = o.costCenters.filter(function (c) { return c.name !== 'Platform'; });
    o.budgets = [];
    var d = detect(o);
    assert.deepEqual(d.map(function (i) { return i.subject; }), ['Budget:cost_center:Platform', 'CostCenter:Platform', 'Repo:acme-platform/api', 'Team:platform-eng', 'User:linus']);
    assert.equal(d[0].remediation, null);
    assert.equal(d[1].remediation.operations[0].kind, 'create_cost_center');
    d.slice(2).forEach(function (item) { assert.equal(item.remediation, null); });
});

test('a budget deleted in GitHub is missing and is recreated', function () {
    var o = f.observedMatching();
    o.budgets = [];
    var d = detect(o);
    assert.deepEqual(types(d), ['missing_object']);
    assert.equal(d[0].remediation.operations[0].kind, 'create_budget');
});

test('unmapped budget scopes fail detection before records can be resolved', function () {
    var o = f.observedMatching();
    o.budgets = [];
    assert.throws(function () {
        detect(o, { policy: f.policy({ budgetScopeMap: { enterprise: 'enterprise' } }),
            modes: { defaults: { missing_object: 'auto' } } });
    }, function (e) { return e.kind === 'precondition'; });
    var desired = f.desired();
    desired.budgets = [{ scope: 'constructor', amount: 100, preventUsage: true }];
    assert.throws(function () { detect(o, { policy: f.policy({ budgetScopeMap: {} }) }, desired); },
        function (e) { return e.kind === 'precondition'; });
});

test('invalid configured modes fall back to report with a note', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    ['Auto', 'constructor', '', null].forEach(function (value) {
        var item = detect(o, { modes: { defaults: { budget_changed: value } } })[0];
        assert.equal(item.configuredMode, value);
        assert.equal(item.mode, 'report');
        assert.match(item.modeNote, /invalid mode/);
        assert.equal(item.autoRemediate, false);
    });
});

test('implicit fallback repos are not offered for removal from their org fallback', function () {
    var o = f.observedMatching();
    var desired = f.desired();
    desired.repos[0].costCenterValue = '';
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.type !== 'Repo'; });
    o.costCenters[0].resources.push({ type: 'Repo', name: 'acme-platform/api' });
    assert.equal(detect(o, {}, desired).some(function (i) { return i.subject === 'Repo:acme-platform/api' && i.type === 'membership_changed'; }), false);
    desired.repos[0].costCenterValue = 'not-a-center';
    assert.equal(detect(o, {}, desired).some(function (i) { return i.subject === 'Repo:acme-platform/api' && i.type === 'membership_changed'; }), false);
    assert.equal(lib.plan(desired, o, f.policy(), f.TODAY).operations.some(function (op) {
        return op.kind === 'remove_resources' && op.resources.some(function (r) { return r.name === 'acme-platform/api'; });
    }), false);
    o.costCenters[0].resources = o.costCenters[0].resources.filter(function (r) { return r.type !== 'Repo'; });
    o.costCenters[1].resources.push({ type: 'Repo', name: 'acme-platform/api' });
    assert.equal(detect(o, {}, desired).some(function (i) { return i.subject === 'Repo:acme-platform/api' && i.type === 'membership_changed'; }), true);
});

test('prototype names are treated as ordinary cost center names', function () {
    var o = f.observedMatching();
    o.costCenters.push({ id: 'cc-constructor', name: 'constructor', resources: [] });
    o.repoProperties = [{ org: 'acme-platform', repo: 'other', value: 'constructor' }];
    var items = detect(o);
    assert.ok(items.some(function (i) { return i.subject === 'CostCenter:constructor' && i.type === 'unmanaged_object'; }));
    assert.equal(items.some(function (i) { return i.subject === 'Repo:acme-platform/other'; }), false, 'a repo ServiceNow does not track is the repo_property anomaly, not drift');
    var anomalies = function (desiredState) {
        return lib.detectAnomalies(desiredState, o, {}, { policy: f.policy(), today: f.TODAY }).filter(function (i) { return i.check === 'repo_property'; });
    };
    assert.equal(anomalies(f.desired()).length, 0, 'the cost center exists in GitHub, so the anomaly accepts the value; drift reports the unmanaged cost center');
    o.repoProperties = [{ org: 'acme-platform', repo: 'other', value: 'Platfrom' }];
    assert.equal(anomalies(f.desired()).length, 1, 'a value that matches no cost center on an untracked repo is the anomaly');
    o.repoProperties = [{ org: 'acme-platform', repo: 'other', value: 'constructor' }];
    var desired = f.desired();
    desired.costCenters.push({ name: 'constructor' });
    items = detect(o, {}, desired);
    assert.equal(items.some(function (i) { return i.subject === 'CostCenter:constructor'; }), false);
    assert.equal(items.some(function (i) { return i.subject === 'Repo:acme-platform/other'; }), false);
    assert.equal(anomalies(desired).length, 0, 'constructor is now a real cost center, so the property value is valid');
    o.costCenters.pop();
    assert.ok(detect(o, {}, desired).some(function (i) { return i.subject === 'CostCenter:constructor' && i.type === 'missing_object'; }));
    desired.users[2].directCostCenter = 'constructor';
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.name !== 'linus'; });
    var plan = lib.plan(desired, o, f.policy(), f.TODAY);
    assert.equal(plan.blocked, false);
    assert.ok(plan.operations.some(function (op) { return op.kind === 'add_resources' && op.costCenter === 'constructor'; }));
});

test('apply can address a prototype-named cost center', function () {
    var t = h.setup({ supportTeams: true });
    var desired = f.desired();
    desired.costCenters.push({ name: '__proto__', managed: true });
    desired.users[2].directCostCenter = '__proto__';
    var plan = lib.plan(desired, lib.observe(t.client), f.policy(), f.TODAY);
    assert.equal(plan.blocked, false);
    assert.equal(lib.apply(plan, t.client, { requestNumber: 'RITM0201', allowStale: true }).ok, true);
    assert.ok(t.client.listCostCenters().filter(function (center) { return center.name === '__proto__'; })[0].resources
        .some(function (resource) { return resource.name === 'linus'; }));
});

test('prototype-named cost centers still participate in funding-team conflicts', function () {
    var desired = f.desired();
    desired.costCenters.push({ name: '__proto__' });
    desired.fundingTeams.push({ slug: 'other', costCenter: '__proto__' });
    desired.teamMembers.other = ['ada'];
    var plan = lib.plan(desired, f.observedMatching(), f.policy(), f.TODAY);
    assert.ok(plan.errors.some(function (e) { return e.code === 'user_in_teams_of_different_cost_centers'; }));
});

test('cost centers and budgets GitHub has but ServiceNow does not are unmanaged: adopt or accept, never removed', function () {
    var o = f.observedMatching();
    o.costCenters.push({ id: 'cc-9', name: 'Pilot', state: 'active', resources: [{ type: 'User', name: 'someone' }] });
    o.budgets.push({ id: 'b-9', budget_scope: 'enterprise', budget_entity_name: '', budget_amount: 9000, prevent_further_usage: true });
    var d = detect(o);
    assert.deepEqual(types(d), ['unmanaged_object', 'unmanaged_object']);
    d.forEach(function (i) {
        assert.deepEqual(i.actions, ['adopt']);
        assert.equal(i.remediation, null);
        assert.equal(i.mode, 'report');
        assert.ok(i.adopt.githubId);
    });
    var capped = detect(o, { modes: { defaults: { unmanaged_object: 'auto' } } });
    assert.equal(capped[0].mode, 'report');
});

test('a retired cost center that still exists is not reported as unmanaged', function () {
    var o = f.observedMatching();
    o.costCenters.push({ id: 'cc-8', name: 'Old', state: 'active', resources: [] });
    var d = f.desired();
    d.costCenters.push({ name: 'Old', state: 'retired' });
    assert.deepEqual(detect(o, {}, d), []);
});

test('a missing UNALLOCATED fallback is an org baseline problem, reported once', function () {
    var o = f.observedMatching();
    o.costCenters = o.costCenters.filter(function (c) { return c.name !== 'UNALLOCATED-acme-platform'; });
    var d = detect(o);
    assert.deepEqual(d.map(function (i) { return i.type + ' ' + i.subject; }), ['org_baseline_missing Org:acme-platform', 'membership_changed Org:acme-platform']);
    assert.equal(d[0].org, 'acme-platform');
    assert.equal(d[0].remediation.operations[0].costCenter, 'UNALLOCATED-acme-platform');
    assert.equal(d[1].remediation, null);
});

test('missing target does not hide a move from another cost center', function () {
    var o = f.observedMatching();
    o.costCenters = o.costCenters.filter(function (c) { return c.name !== 'Platform'; });
    o.costCenters.push({ id: 'cc-3', name: 'Data', resources: [{ type: 'User', name: 'linus' }] });
    var moved = find(detect(o), 'resource_moved');
    assert.deepEqual(moved.moveRequest, { type: 'User', name: 'linus', from: 'Data', to: 'Platform' });
});

test('repeated resolved assignments yield one drift item and one new record', function () {
    var desired = f.desired();
    var observed = f.observedMatching();
    desired.fundingTeams.push({ slug: 'other', costCenter: 'Platform' });
    desired.teamMembers.other = ['ada'];
    var items = detect(observed, { policy: f.policy({ teamsSupported: false }) }, desired);
    var ada = items.filter(function (item) { return item.subject === 'User:ada'; });
    assert.equal(ada.length, 1);
    assert.equal(lib.reconcileDrift(items, []).create.filter(function (item) { return item.subject === 'User:ada'; }).length, 1);
});

test('override drift requires a comparison date and ignores expired overrides', function () {
    var desired = f.desired();
    desired.budgets.push({ scope: 'override', user: 'linus', amount: 100, preventUsage: true, expiry: '2026-10-01' });
    assert.throws(function () { lib.detectDrift(desired, f.observedMatching(), { policy: f.policy() }); }, function (e) { return e.kind === 'precondition'; });
    assert.throws(function () { detect(f.observedMatching(), { today: '2026-02-30' }, desired); }, function (e) { return e.kind === 'precondition'; });
    assert.equal(detect(f.observedMatching(), {}, desired).some(function (i) { return i.subject === 'Budget:override:linus'; }), false);
    assert.ok(detect(f.observedMatching(), { today: '2026-10-01' }, desired).some(function (i) { return i.subject === 'Budget:override:linus'; }));
});

test('an org without the cost_center property defined is a baseline problem with no automatic fix', function () {
    var o = f.observedMatching();
    o.orgProperties = { 'acme-platform': { costCenterDefined: false } };
    var d = detect(o);
    assert.equal(d[0].type, 'org_baseline_missing');
    assert.equal(d[0].subject, 'Org:acme-platform/property');
    assert.equal(d[0].remediation, null);
});

test('repo property drift: a known repo whose property was edited or removed; unknown repos are anomalies, not drift', function () {
    var o = f.observedMatching();
    o.repoProperties = [
        { org: 'acme-platform', repo: 'api', value: 'Data' },
        { org: 'acme-platform', repo: 'new-thing', value: 'Platfrom' },
        { org: 'acme-platform', repo: 'bare', value: '' }
    ];
    var d = detect(o);
    assert.deepEqual(types(d), ['repo_property_drift']);
    assert.equal(d[0].subject, 'Repo:acme-platform/api');
    assert.equal(d[0].observed, 'cost_center "Data"');
    assert.equal(d[0].org, 'acme-platform');
    o.repoProperties = [];
    assert.deepEqual(detect(o), [], 'a repo with no row and not listed as checked was not read, so there is nothing to compare');
    o.checkedRepos = [{ org: 'acme-platform', repo: 'api' }];
    var gone = detect(o);
    assert.equal(gone.length, 1);
    assert.equal(gone[0].observed, 'no cost_center property');
});

test('reconcile: a repo whose property row disappears is resolved and re-raised as missing only when it was read', function () {
    var before = f.observedMatching();
    before.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'Data' }];
    var records = detect(before).map(function (i) { return { key: i.key, state: 'open' }; });
    assert.equal(records.length, 1);

    var read = f.observedMatching();
    read.repoProperties = [];
    read.checkedRepos = [{ org: 'acme-platform', repo: 'api' }];
    var detected = detect(read);
    var result = lib.reconcileDrift(detected.filter(function (i) { return i.type === 'repo_property_drift'; }), records, read);
    assert.equal(result.create.length, 1, 'the missing property is raised');
    assert.deepEqual(result.resolve, [records[0].key], 'and the old finding is resolved with it');

    var unread = f.observedMatching();
    unread.repoProperties = [];
    var none = lib.reconcileDrift(detect(unread).filter(function (i) { return i.type === 'repo_property_drift'; }), records, unread);
    assert.deepEqual(none.create, []);
    assert.deepEqual(none.resolve, [], 'an unread repo neither raises nor resolves anything');

    var agreed = f.desired();
    agreed.repos[0].costCenterValue = '';
    var onlyProperty = function (list) { return list.filter(function (i) { return i.type === 'repo_property_drift'; }); };
    var open = onlyProperty(detected).map(function (i) { return { key: i.key, state: 'open' }; });
    var calm = lib.reconcileDrift(onlyProperty(detect(read, {}, agreed)), open, read);
    assert.deepEqual(calm.create, []);
    assert.equal(calm.resolve.length, 1, 'once ServiceNow agrees with the empty value, the missing finding resolves');
});

test('repo properties are not checked when GitHub properties were not read', function () {
    assert.deepEqual(detect(f.observedMatching()), []);
});

test('a tracked repo typo has a correction as well as the option to accept its observed value', function () {
    var o = f.observedMatching();
    o.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'Platfrom' }];
    var items = detect(o);
    assert.equal(items.length, 1);
    assert.equal(items[0].accept.set.costCenterValue, 'Platfrom');
    assert.equal(items[0].suggestion.proposed, 'Platform');
    assert.equal(items[0].suggestion.set.costCenterValue, 'Platform');
    var desired = f.desired();
    desired.repos[0].costCenterValue = 'Platfrom';
    items = detect(o, {}, desired).filter(function (item) { return item.type === 'repo_property_drift'; });
    assert.equal(items.length, 0, 'ServiceNow and GitHub agree, so there is no drift; the repo_property anomaly reports the bad value');
    var anomalies = lib.detectAnomalies(desired, o, {}, { policy: f.policy(), today: f.TODAY }).filter(function (item) { return item.check === 'repo_property'; });
    assert.equal(anomalies.length, 1);
    assert.equal(anomalies[0].details.proposed, 'Platform');
});

test('repo matching is case-insensitive and handles duplicate desired entries', function () {
    var desired = f.desired();
    desired.repos.push({ org: 'ACME-PLATFORM', repo: 'API', costCenterValue: 'Platform' });
    var o = f.observedMatching();
    o.repoProperties = [{ org: 'Acme-Platform', repo: 'API', value: 'Platfrom' }];
    var items = detect(o, {}, desired).filter(function (item) { return item.type === 'repo_property_drift'; });
    assert.equal(items.length, 2);
    items.forEach(function (item) { assert.equal(item.suggestion.proposed, 'Platform'); });
});

test('reconciliation resolves property drift only for observed subjects', function () {
    var o = f.observedMatching();
    o.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'Platfrom' }];
    o.orgProperties = { 'acme-platform': { costCenterDefined: false } };
    var records = detect(o).map(function (item) { return { key: item.key, state: 'open' }; });
    var current = f.observedMatching();
    assert.deepEqual(lib.reconcileDrift(detect(current), records, current).resolve, []);
    current.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'Platform' }];
    current.orgProperties = { 'acme-platform': { costCenterDefined: true } };
    assert.deepEqual(lib.reconcileDrift(detect(current), records, current).resolve, records.map(function (r) { return r.key; }).sort());
    current.repoProperties = [];
    delete current.orgProperties['acme-platform'];
    assert.deepEqual(lib.reconcileDrift(detect(current), records, current).resolve, []);
});

test('modes can be set per org for org-scoped drift, and fall back to the defaults', function () {
    var o = f.observedMatching();
    o.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'Data' }];
    var d = detect(o, { modes: { defaults: { repo_property_drift: 'approve' }, orgs: { 'acme-platform': { repo_property_drift: 'report' } } } });
    assert.equal(d[0].configuredMode, 'report');
    var e = detect(o, { modes: { defaults: { repo_property_drift: 'approve' } } });
    assert.equal(e[0].configuredMode, 'approve');
    assert.equal(e[0].mode, 'report', 'capped: nothing to remediate automatically');
});

test('detection is deterministic and each drift has a stable key', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    o.costCenters[1].resources.push({ type: 'User', name: 'mallory' });
    var a = detect(o);
    var b = detect(o);
    assert.equal(JSON.stringify(a), JSON.stringify(b));
    assert.equal(new Set(a.map(function (i) { return i.key; })).size, a.length);
    o.budgets[0].budget_amount = 6000;
    assert.notEqual(find(detect(o), 'budget_changed').key, find(a, 'budget_changed').key, 'a different observed value is a different drift');
});

test('property keys distinguish hash collisions, while unmanaged IDs survive changes', function () {
    var o = f.observedMatching();
    o.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'ab' }];
    o.costCenters.push({ id: 'cc-9', name: 'Pilot', resources: [] });
    o.budgets.push({ id: 'b-9', budget_scope: 'enterprise', budget_amount: 9000, prevent_further_usage: true });
    var before = detect(o);
    var property = find(before, 'repo_property_drift');
    var unmanaged = before.filter(function (i) { return i.type === 'unmanaged_object'; });
    o.repoProperties[0].value = 'bA';
    o.costCenters[2].resources.push({ type: 'User', name: 'someone' });
    o.budgets[1].budget_amount = 8000;
    var after = detect(o);
    assert.notEqual(find(after, 'repo_property_drift').key, property.key);
    assert.deepEqual(after.filter(function (i) { return i.type === 'unmanaged_object'; }).map(function (i) { return i.key; }),
        unmanaged.map(function (i) { return i.key; }));
    var dismissed = unmanaged.map(function (i) { return { key: i.key, state: 'dismissed' }; });
    assert.equal(lib.reconcileDrift(after.filter(function (i) { return i.type === 'unmanaged_object'; }), dismissed).create.length, 0);
});

test('reconciliation rejects legacy keys until migrated', function () {
    assert.throws(function () { lib.reconcileDrift([], [{ key: 'budget_changed:Budget:cost_center:Platform:abc123', state: 'dismissed' }]); },
        function (e) { return e.kind === 'precondition'; });
});

test('approve mode fails closed for budget repairs', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    var item = detect(o, { modes: { defaults: { budget_changed: 'approve' } } })[0];
    assert.equal(item.remediation.requiresApproval, true);
    assert.throws(function () { lib.apply(item.remediation, {}, { requestNumber: 'DR-2' }); },
        function (e) { return e.kind === 'precondition'; });
});

test('reconcile: a repeated sync creates nothing new and resolves what has gone (X4)', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    o.costCenters[1].resources.push({ type: 'User', name: 'mallory' });
    var first = lib.reconcileDrift(detect(o), []);
    assert.equal(first.create.length, 2);
    var existing = first.create.map(function (d) { return { key: d.key, state: 'open' }; });
    var second = lib.reconcileDrift(detect(o), existing);
    assert.equal(second.create.length, 0);
    assert.equal(second.unchanged.length, 2);
    assert.deepEqual(second.resolve, []);
    o.budgets[0].budget_amount = 1000;
    var third = lib.reconcileDrift(detect(o), existing);
    assert.equal(third.resolve.length, 1);
    assert.equal(third.create.length, 0);
});

test('reconcile: a dismissed drift is not raised again, but an accepted or resolved one can recur', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    var d = detect(o);
    assert.equal(lib.reconcileDrift(d, [{ key: d[0].key, state: 'dismissed' }]).create.length, 0);
    assert.equal(lib.reconcileDrift(d, [{ key: d[0].key, state: 'resolved' }]).create.length, 1);
});

test('reconcile: a dismissed drift resolves when the difference goes, so a recurrence is raised again', function () {
    var o = f.observedMatching();
    o.budgets[0].budget_amount = 5000;
    var d = detect(o);
    var dismissed = [{ key: d[0].key, state: 'dismissed' }];
    assert.deepEqual(lib.reconcileDrift(d, dismissed).resolve, []);
    assert.deepEqual(lib.reconcileDrift([], dismissed).resolve, [d[0].key]);
    assert.equal(lib.reconcileDrift(d, [{ key: d[0].key, state: 'resolved' }]).create.length, 1);
});

test('remediating budget drift through apply() against the mock restores GitHub, and drift disappears', function () {
    var t = h.setup({ supportTeams: true });
    var REQ = { requestNumber: 'RITM0200' };
    assert.equal(lib.apply(lib.plan(f.desired(), lib.observe(t.client), f.policy(), f.TODAY), t.client, { requestNumber: 'RITM0100', allowStale: true }).ok, true);
    assert.deepEqual(lib.detectDrift(f.desired(), lib.observe(t.client), { policy: f.policy(), today: f.TODAY }), []);

    t.client.updateBudget(t.mock.state.budgets[0].id, { budget_amount: 7777 }, { requestNumber: 'GITHUB-UI' });
    var drift = lib.detectDrift(f.desired(), lib.observe(t.client), { policy: f.policy(), today: f.TODAY });
    assert.deepEqual(types(drift), ['budget_changed']);

    var result = lib.apply(drift[0].remediation, t.client, { requestNumber: 'DR-0001', allowStale: true });
    assert.equal(result.ok, true, JSON.stringify(result.results));
    assert.equal(t.mock.state.budgets[0].budget_amount, 1000);
    assert.deepEqual(lib.detectDrift(f.desired(), lib.observe(t.client), { policy: f.policy(), today: f.TODAY }), []);
    assert.match(t.changeLog.entries[t.changeLog.entries.length - 1].operation, /^op-1: Restore budget/);
});

test('membership remediation fails closed until an approval verifier is available', function () {
    var t = h.setup({ supportTeams: true });
    var REQ = { requestNumber: 'RITM0200' };
    lib.apply(lib.plan(f.desired(), lib.observe(t.client), f.policy(), f.TODAY), t.client, { requestNumber: 'RITM0100', allowStale: true });
    var platform = t.client.listCostCenters().filter(function (c) { return c.name === 'Platform'; })[0];
    t.client.removeResources(platform.id, { users: ['linus'] }, { requestNumber: 'GITHUB-UI' });
    var drift = lib.detectDrift(f.desired(), lib.observe(t.client), { policy: f.policy(), today: f.TODAY });
    assert.deepEqual(types(drift), ['membership_changed']);
    assert.throws(function () { lib.apply(drift[0].remediation, t.client, { requestNumber: 'DR-0002' }); },
        function (e) { return e.kind === 'precondition'; });
    assert.equal(lib.detectDrift(f.desired(), lib.observe(t.client), { policy: f.policy(), today: f.TODAY })[0].type, 'membership_changed');
});

test('remediations are blocked by cost center limits and override policy', function () {
    var o = f.observedMatching();
    o.costCenters = o.costCenters.filter(function (c) { return c.name !== 'Platform'; });
    o.costCenters.push({ id: 'unmanaged', name: 'Other', resources: [] });
    var options = { policy: f.policy({ maxCostCenters: 2 }), modes: { defaults: { missing_object: 'auto' } } };
    var item = detect(o, options).filter(function (i) { return i.subject === 'CostCenter:Platform'; })[0];
    assert.equal(item.remediation.blocked, true);
    assert.ok(item.remediation.errors.some(function (e) { return e.code === 'too_many_cost_centers'; }));
    assert.equal(item.autoRemediate, false);
    assert.throws(function () { lib.apply(item.remediation, {}, { requestNumber: 'DR-001' }); }, function (e) { return e.kind === 'precondition'; });

    var desired = f.desired();
    desired.budgets.push({ scope: 'override', user: 'linus', amount: 300, preventUsage: true, expiry: '2027-01-01', requesterRole: 'team_manager' });
    item = detect(f.observedMatching(), { modes: { defaults: { missing_object: 'auto' } } }, desired)
        .filter(function (i) { return i.subject === 'Budget:override:linus'; })[0];
    assert.equal(item.remediation.blocked, true);
    assert.ok(item.remediation.errors.some(function (e) { return e.code === 'override_above_cap'; }));
    assert.equal(item.autoRemediate, false);
});

test('independent center repairs are blocked if their combined desired state exceeds the limit', function () {
    var desired = f.desired();
    desired.orgs = [];
    desired.costCenters = [{ name: 'Platform' }, { name: 'Other' }];
    desired.fundingTeams = [];
    desired.teamMembers = {};
    desired.users = [];
    desired.repos = [];
    desired.budgets = [];
    var o = { costCenters: [{ id: 'existing', name: 'Existing', resources: [] }], budgets: [] };
    var items = detect(o, { policy: f.policy({ maxCostCenters: 2 }) }, desired);
    assert.equal(items.filter(function (i) { return i.type === 'missing_object'; }).every(function (i) { return i.remediation.blocked; }), true);
    desired.costCenters.push({ name: 'Retiring', state: 'retired' });
    o.costCenters.push({ id: 'retiring', name: 'Retiring', resources: [] });
    items = detect(o, { policy: f.policy({ maxCostCenters: 3 }) }, desired);
    assert.equal(items.filter(function (i) { return i.type === 'missing_object'; }).every(function (i) { return i.remediation.blocked; }), true);
});

test('defence in depth: even if the mode cap were raised, a fix that needs approval never auto-remediates', function () {
    var o = f.observedMatching();
    o.costCenters[1].resources = o.costCenters[1].resources.filter(function (r) { return r.name !== 'linus'; });
    var original = lib.DRIFT_MAX_MODE.membership_changed;
    lib.DRIFT_MAX_MODE.membership_changed = 'auto';
    try {
        var d = detect(o, { modes: { defaults: { membership_changed: 'auto' } } })[0];
        assert.equal(d.mode, 'auto');
        assert.equal(d.remediation.requiresApproval, true);
        assert.equal(d.autoRemediate, false);
    } finally {
        lib.DRIFT_MAX_MODE.membership_changed = original;
    }
});

test('checkedRepos alone is enough to compare a tracked repo, and to resolve its old finding', function () {
    var before = f.observedMatching();
    before.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'Data' }];
    var records = detect(before).filter(function (i) { return i.type === 'repo_property_drift'; }).map(function (i) { return { key: i.key, state: 'open' }; });

    var read = f.observedMatching();
    read.checkedRepos = [{ org: 'acme-platform', repo: 'api' }];
    var found = detect(read).filter(function (i) { return i.type === 'repo_property_drift'; });
    assert.equal(found.length, 1, 'a tracked repo expecting Platform with no property is drift, with no repoProperties list at all');
    assert.equal(found[0].observed, 'no cost_center property');
    var result = lib.reconcileDrift(found, records, read);
    assert.equal(result.create.length, 1);
    assert.deepEqual(result.resolve, [records[0].key]);
});

test('a repo listed both as a row and as checked is compared once', function () {
    var o = f.observedMatching();
    o.repoProperties = [{ org: 'acme-platform', repo: 'api', value: 'Data' }];
    o.checkedRepos = [{ org: 'ACME-platform', repo: 'API' }];
    assert.equal(detect(o).filter(function (i) { return i.type === 'repo_property_drift'; }).length, 1);
});
