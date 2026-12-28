'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var mockServer = require('../mock/server');

test('malformed fault-control JSON returns 400 without taking down the mock server', async function () {
    var mock = mockServer.createMock({ token: 'tok' });
    var server = await mockServer.startServer(mock, 0);
    var base = 'http://127.0.0.1:' + server.address().port;
    try {
        var malformed = await fetch(base + '/__mock/fault', {
            method: 'POST',
            body: '{not json'
        });
        assert.equal(malformed.status, 400);
        assert.deepEqual(await malformed.json(), { message: 'Problems parsing JSON' });

        var stillRunning = await fetch(base + '/enterprises/acme/settings/billing/cost-centers');
        assert.equal(stillRunning.status, 401);
    } finally {
        server.close();
    }
});

test('fault-control endpoint rejects missing, non-object, and invalid statuses', async function () {
    var mock = mockServer.createMock({ token: 'tok' });
    var server = await mockServer.startServer(mock, 0);
    var base = 'http://127.0.0.1:' + server.address().port;
    try {
        var invalidFaults = [
            'null',
            '{}',
            '{"status":100}',
            '{"status":429,"times":0}',
            JSON.stringify({ status: 429, method: 3 }),
            JSON.stringify({ status: 429, pathIncludes: 3 }),
            JSON.stringify({ status: 429, headers: { 'bad header': 'value' } }),
            JSON.stringify({ status: 429, headers: { 'x-test': 'bad\r\nvalue' } }),
            JSON.stringify({ status: 429, headers: { 'x-test': null } })
        ];
        for (var i = 0; i < invalidFaults.length; i++) {
            var response = await fetch(base + '/__mock/fault', {
                method: 'POST',
                body: invalidFaults[i]
            });
            assert.equal(response.status, 400);
            assert.deepEqual(await response.json(), { message: 'Invalid mock fault' });
        }

        var normalRequest = await fetch(base + '/enterprises/acme/settings/billing/cost-centers');
        assert.equal(normalRequest.status, 401);

        var accepted = await fetch(base + '/__mock/fault', {
            method: 'POST',
            body: JSON.stringify({ status: 429 })
        });
        assert.equal(accepted.status, 204);
    } finally {
        server.close();
    }
});

test('resource and user-state sub-resources are rejected under the wrong collection', function () {
    var mock = mockServer.createMock({ token: 'tok' });
    var request = mockServer.inProcessTransport(mock);
    var base = '/enterprises/acme/settings/billing/';
    var center = request({
        method: 'POST',
        path: base + 'cost-centers',
        body: { name: 'Platform' }
    });
    var budget = request({
        method: 'POST',
        path: base + 'budgets',
        body: { budget_scope: 'enterprise', budget_amount: 100, prevent_further_usage: true }
    });

    assert.equal(center.status, 201);
    assert.equal(budget.status, 201);

    var wrongCenterSubresource = request({
        method: 'DELETE',
        path: base + 'cost-centers/' + center.body.id + '/user-states'
    });
    var wrongBudgetSubresource = request({
        method: 'DELETE',
        path: base + 'budgets/' + budget.body.budget.id + '/resource'
    });

    assert.equal(wrongCenterSubresource.status, 404);
    assert.equal(wrongBudgetSubresource.status, 404);
    assert.equal(mock.state.costCenters[0].state, 'active');
    assert.equal(mock.state.budgets.length, 1);
});

test('organization schema listing returns complete definitions scoped to that organization', function () {
    var mock = mockServer.createMock();
    var request = mockServer.inProcessTransport(mock);
    var empty = request({ method: 'GET', path: '/orgs/acme/properties/schema' });

    assert.equal(empty.status, 200);
    assert.deepEqual(empty.body, []);

    request({
        method: 'PUT',
        path: '/orgs/acme/properties/schema/cost_center',
        body: { value_type: 'string', required: false, allowed_values: [], description: 'Cost center' }
    });
    request({
        method: 'PUT',
        path: '/orgs/acme/properties/schema/tier',
        body: { value_type: 'single_select', required: true, allowed_values: ['gold', 'silver'] }
    });
    request({
        method: 'PUT',
        path: '/orgs/acme/properties/schema/legacy',
        body: {}
    });
    request({
        method: 'PUT',
        path: '/orgs/other/properties/schema/cost_center',
        body: { value_type: 'string', required: true }
    });

    var listed = request({ method: 'GET', path: '/orgs/acme/properties/schema' });
    assert.equal(listed.status, 200);
    assert.deepEqual(listed.body, [
        {
            property_name: 'cost_center',
            value_type: 'string',
            required: false,
            allowed_values: [],
            description: 'Cost center'
        },
        { property_name: 'legacy', value_type: 'string' },
        {
            property_name: 'tier',
            value_type: 'single_select',
            required: true,
            allowed_values: ['gold', 'silver']
        }
    ]);
});
