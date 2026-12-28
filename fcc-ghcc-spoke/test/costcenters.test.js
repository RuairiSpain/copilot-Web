'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var h = require('./helpers');

test('createCostCenter is idempotent by name', function () {
    var t = h.setup();
    var a = t.client.createCostCenter({ name: 'Platform' }, h.REQ);
    var b = t.client.createCostCenter({ name: 'Platform' }, h.REQ);
    assert.equal(a.created, true);
    assert.equal(b.created, false);
    assert.equal(b.costCenter.id, a.costCenter.id);
    var posts = t.mock.requests.filter(function (r) { return r.method === 'POST'; });
    assert.equal(posts.length, 1);
    assert.equal(t.changeLog.entries.length, 1);
});

test('listCostCenters follows mock pagination and filters each page by state', function () {
    var t = h.setup({ maxPerPage: 2 }, { pageSize: 2 });
    t.mock.seedCostCenters(5);
    t.mock.seedCostCenters(1, { state: 'deleted', name: 'Retired' });

    var active = t.client.listCostCenters({ state: 'active' });

    assert.equal(active.length, 5);
    assert.equal(active.every(function (cc) { return cc.state === 'active'; }), true);
    assert.equal(t.mock.requests.length, 3);
    assert.match(t.mock.requests[0].path, /state=active&per_page=2&page=1$/);
    assert.match(t.mock.requests[1].path, /state=active&per_page=2&page=2$/);
    assert.match(t.mock.requests[2].path, /state=active&per_page=2&page=3$/);
});

test('paginated list fails closed when the server repeats a full page without pagination metadata', function () {
    var calls = 0;
    var t = h.setup({}, {
        pageSize: 2,
        transport: function () {
            calls++;
            return { status: 200, headers: {}, body: { costCenters: [{ id: 'cc-1' }, { id: 'cc-2' }] } };
        }
    });

    assert.throws(function () { t.client.listCostCenters(); },
        function (e) { return e.kind === 'unknown' && /repeated page/.test(e.message); });
    assert.equal(calls, 2);
});

test('paginated list fails closed when distinct pages overlap on an item ID', function () {
    var calls = 0;
    var t = h.setup({}, {
        pageSize: 2,
        transport: function (req) {
            calls++;
            var page = parseInt(/[?&]page=(\d+)/.exec(req.path)[1], 10);
            var items = page === 1 ?
                [{ id: 'cc-1', name: 'Platform' }, { id: 'cc-2', name: 'Data' }] :
                [{ id: 'cc-2', name: 'Data renamed' }, { id: 'cc-3', name: 'Research' }];
            return { status: 200, headers: {}, body: { costCenters: items } };
        }
    });

    assert.throws(function () { t.client.listCostCenters(); },
        function (e) { return e.kind === 'unknown' && /overlapping item IDs/.test(e.message); });
    assert.equal(calls, 2);
});

test('paginated list fails closed when a single page contains duplicate item IDs', function () {
    var t = h.setup({}, {
        pageSize: 2,
        transport: function () {
            return { status: 200, headers: {}, body: {
                costCenters: [{ id: 'cc-1', name: 'Platform' }, { id: 'cc-1', name: 'Data' }]
            } };
        }
    });

    assert.throws(function () { t.client.listCostCenters(); },
        function (e) { return e.kind === 'unknown' && /overlapping item IDs/.test(e.message); });
});

test('paginated list accepts items without IDs across distinct pages', function () {
    var t = h.setup({}, {
        pageSize: 2,
        transport: function (req) {
            var page = parseInt(/[?&]page=(\d+)/.exec(req.path)[1], 10);
            var items = page === 1 ? [{ name: 'Platform' }, { name: 'Data' }] : [{ name: 'Research' }];
            return { status: 200, headers: {}, body: { costCenters: items } };
        }
    });

    assert.deepEqual(t.client.listCostCenters(), [{ name: 'Platform' }, { name: 'Data' }, { name: 'Research' }]);
});

test('list response with an unexpected collection shape fails instead of appearing empty', function () {
    var t = h.setup({}, {
        transport: function () { return { status: 200, headers: {}, body: { unexpected: [] } }; }
    });

    assert.throws(function () { t.client.listCostCenters(); },
        function (e) { return e.kind === 'unknown' && /costCenters/.test(e.message); });
});

test('adding a resource that is in another cost center moves it (R5 depends on this)', function () {
    var t = h.setup();
    var a = t.client.createCostCenter({ name: 'A' }, h.REQ).costCenter;
    var b = t.client.createCostCenter({ name: 'B' }, h.REQ).costCenter;
    t.client.addResources(a.id, { users: ['ada'], repositories: ['acme/api'] }, h.REQ);
    var moved = t.client.addResources(b.id, { users: ['ada'] }, h.REQ);
    assert.deepEqual(moved.reassigned_resources, [{ type: 'User', name: 'ada', from: a.id }]);
    assert.deepEqual(t.client.getCostCenter(a.id).resources, [{ type: 'Repo', name: 'acme/api' }]);
    assert.deepEqual(t.client.getCostCenter(b.id).resources, [{ type: 'User', name: 'ada' }]);
});

test('removeResources removes only what is listed', function () {
    var t = h.setup();
    var a = t.client.createCostCenter({ name: 'A' }, h.REQ).costCenter;
    t.client.addResources(a.id, { users: ['ada', 'grace'] }, h.REQ);
    t.client.removeResources(a.id, { users: ['ada'] }, h.REQ);
    assert.deepEqual(t.client.getCostCenter(a.id).resources, [{ type: 'User', name: 'grace' }]);
});

test('teams are rejected until a spike shows GitHub accepts them (Phase 0 gate for Phase 2)', function () {
    var t = h.setup();
    var a = t.client.createCostCenter({ name: 'A' }, h.REQ).costCenter;
    assert.throws(function () { t.client.addResources(a.id, { teams: ['platform'] }, h.REQ); },
        function (e) { return e.kind === 'validation' && e.status === 422; });
    var t2 = h.setup({ supportTeams: true });
    var a2 = t2.client.createCostCenter({ name: 'A' }, h.REQ).costCenter;
    t2.client.addResources(a2.id, { teams: ['platform'] }, h.REQ);
});

test('an empty resource set is refused before any request', function () {
    var t = h.setup();
    var a = t.client.createCostCenter({ name: 'A' }, h.REQ).costCenter;
    var before = t.mock.requests.length;
    assert.throws(function () { t.client.addResources(a.id, { users: [] }, h.REQ); }, function (e) { return e.kind === 'validation'; });
    assert.equal(t.mock.requests.length, before);
});

test('the cost center limit is enforced by the mock (configurable)', function () {
    var t = h.setup({ maxCostCenters: 2 });
    t.client.createCostCenter({ name: 'A' }, h.REQ);
    t.client.createCostCenter({ name: 'B' }, h.REQ);
    assert.throws(function () { t.client.createCostCenter({ name: 'C' }, h.REQ); },
        function (e) { return e.kind === 'validation' && /maximum number/.test(e.message); });
});

test('deleted cost centers drop out of the default list and free their resources', function () {
    var t = h.setup();
    var a = t.client.createCostCenter({ name: 'A' }, h.REQ).costCenter;
    t.client.addResources(a.id, { users: ['ada'] }, h.REQ);
    assert.deepEqual(t.client.deleteCostCenter(a.id, h.REQ), { deleted: true });
    assert.equal(t.client.listCostCenters({ state: 'active' }).length, 0);
    assert.equal(t.client.listCostCenters({ state: 'deleted' }).length, 1);
    var b = t.client.createCostCenter({ name: 'B' }, h.REQ).costCenter;
    var res = t.client.addResources(b.id, { users: ['ada'] }, h.REQ);
    assert.deepEqual(res.reassigned_resources, []);
});
