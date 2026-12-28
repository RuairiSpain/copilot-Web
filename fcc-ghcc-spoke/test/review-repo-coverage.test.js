'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var lib = require('../lib');
var f = require('./plan-fixtures');

function clean() {
    var o = f.observedMatching();
    o.budgets.push({
        id: 'b-2',
        budget_scope: 'cost_center',
        budget_entity_name: 'UNALLOCATED-acme-platform',
        budget_amount: 100,
        prevent_further_usage: true
    });
    return o;
}

function detectAnomalies(observed) {
    return lib.detectAnomalies(f.desired(), observed, {}, { today: f.TODAY, policy: f.policy() });
}

test('repo anomaly availability is non-enumerable and carries serializable per-repository coverage', function () {
    var o = clean();
    o.repoProperties = [
        { org: 'Acme-Platform', repo: 'API', value: 'unknown' },
        { org: 'acme-platform', repo: 'api', value: 'Unknown' }
    ];
    var detected = detectAnomalies(o);

    assert.equal(Object.prototype.propertyIsEnumerable.call(detected, 'availability'), false);
    assert.deepEqual(detected.availability.repoCoverage, ['acme-platform/api']);
    assert.equal(detected.availability.repo, true);
    assert.deepEqual(JSON.parse(JSON.stringify(detected.availability)).repoCoverage, ['acme-platform/api']);
});

test('repo anomaly reconciliation resolves only repositories actually observed', function () {
    var o = clean();
    o.repoProperties = [
        { org: 'acme-platform', repo: 'bad', value: 'unknown' },
        { org: 'acme-platform', repo: 'missing-observation', value: '' }
    ];
    var detected = detectAnomalies(o).filter(function (item) {
        return item.check === 'repo_property';
    });
    var existing = detected.map(function (item) {
        return { key: item.key, state: 'open' };
    });

    var fixedBad = clean();
    fixedBad.repoProperties = [{ org: 'acme-platform', repo: 'bad', value: 'Platform' }];
    var fixed = detectAnomalies(fixedBad);

    var result = lib.reconcileAnomalies(fixed, existing);
    assert.equal(result.resolve.length, 1);
    assert.equal(result.resolve[0], detected.filter(function (item) {
        return item.subject === 'Repo:acme-platform/bad';
    })[0].key);

    var noneObserved = detectAnomalies(clean());
    assert.deepEqual(lib.reconcileAnomalies(noneObserved, existing).resolve, []);
});

test('repo anomaly coverage is case-insensitive and survives availability transport', function () {
    var o = clean();
    /* an untracked repo: a repo ServiceNow tracks is reported as drift, not as this anomaly */
    o.repoProperties = [{ org: 'Acme-Platform', repo: 'OTHER', value: 'unknown' }];
    var detected = detectAnomalies(o);
    var item = detected.filter(function (value) { return value.check === 'repo_property'; })[0];
    var existing = [{ key: item.key, state: 'open' }];

    var fixed = clean();
    fixed.repoProperties = [{ org: 'ACME-PLATFORM', repo: 'other', value: 'Platform' }];
    var fixedDetected = detectAnomalies(fixed);
    var transported = JSON.parse(JSON.stringify(fixedDetected.availability));

    assert.deepEqual(lib.reconcileAnomalies(fixedDetected, existing, transported).resolve, [item.key]);
});

test('repo anomaly reconciliation fails closed when per-repository coverage is missing', function () {
    var o = clean();
    o.repoProperties = [{ org: 'acme-platform', repo: 'bad', value: 'unknown' }];
    var detected = detectAnomalies(o);
    var item = detected.filter(function (value) { return value.check === 'repo_property'; })[0];
    var existing = [{ key: item.key, state: 'open' }];
    var fixed = clean();
    fixed.repoProperties = [{ org: 'acme-platform', repo: 'bad', value: 'Platform' }];
    var fixedDetected = detectAnomalies(fixed);

    assert.deepEqual(lib.reconcileAnomalies(fixedDetected, existing, { repo: true }).resolve, []);
    assert.deepEqual(lib.reconcileAnomalies(fixedDetected, existing, { repo: true, repoCoverage: [] }).resolve, []);
    assert.deepEqual(lib.reconcileAnomalies(fixedDetected, existing, { repo: true, repoCoverage: ['acme-platform/other'] }).resolve, []);
});
