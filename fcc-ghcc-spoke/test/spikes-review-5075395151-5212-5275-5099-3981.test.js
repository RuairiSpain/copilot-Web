'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var withMock = require('./helpers').withMock;
var teams = require('../spikes/teams-as-resources');
var userStates = require('../spikes/user-state-response');
var rateLimits = require('../spikes/rate-limits');
var expiry = require('../spikes/override-expiry-field');
var azure = require('../spikes/azure-subscription-api');
var harness = require('../spikes/_lib');

test('teams probe verifies each candidate independently, not merely a 2xx or expanded users', async function () {
    var original = harness.createContext;
    var reads;
    var writes;
    var center;
    async function probe(secondResources) {
        reads = 0;
        writes = [];
        center = 0;
        harness.createContext = function () {
            return {
                enterprise: 'acme',
                need: function () { return 'platform'; },
                optional: function () { return 'yes'; },
                unique: function (name) { return name; },
                createCostCenter: async function () { center++; return { id: 'cc-' + center }; },
                call: async function (step, method, path, body) {
                    if (method === 'POST') {
                        writes.push(Object.keys(body)[0]);
                        return { ok: true, status: 200, body: {} };
                    }
                    reads++;
                    return { ok: true, status: 200, body: { resources: reads === 1 ? [{ type: 'User', name: 'ada' }] : secondResources } };
                },
                cleanup: async function () {},
                errorText: function (err) { return err.message; },
                finish: function (name, verdict, summary, details) { return { verdict: verdict, details: details }; }
            };
        };
        return teams.run({});
    }
    try {
        var result = await probe([{ type: 'Team', name: 'platform' }]);
        assert.equal(result.verdict, 'accepted');
        assert.equal(result.details.key, 'enterprise_teams');
        assert.deepEqual(writes, ['teams', 'enterprise_teams']);
        assert.equal(center, 2);
        result = await probe([{ type: 'User', name: 'ada' }]);
        assert.equal(result.verdict, 'inconclusive');
        assert.deepEqual(writes, ['teams', 'enterprise_teams']);
    } finally {
        harness.createContext = original;
    }
});

test('assignment spikes report missing operator confirmation before any API request', async function () {
    await withMock({}, async function (mock, env) {
        delete env.SPIKE_CONFIRM_UNASSIGNED;
        var result = await teams.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.match(result.summary, /No API requests were made/);
        assert.equal(mock.requests.length, 0);
        assert.equal(mock.state.costCenters.length, 0);
    });
    await withMock({}, async function (mock, env) {
        delete env.SPIKE_CONFIRM_UNASSIGNED;
        var result = await userStates.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.match(result.summary, /No API requests were made/);
        assert.equal(mock.requests.length, 0);
        assert.equal(mock.state.costCenters.length, 0);
        assert.equal(mock.state.budgets.length, 0);
    });
});

test('teams probe is inconclusive on uncertain write status or failed readback', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 503, method: 'POST', pathIncludes: '/resource', times: 1 });
        var result = await teams.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.equal(result.details.uncertainFailures[0].status, 503);
        assert.equal(mock.state.costCenters.filter(function (cc) { return cc.state === 'active'; }).length, 0);
    });
    await withMock({ supportTeams: true }, async function (mock, env) {
        mock.addFault({ status: 503, method: 'GET', pathIncludes: '/cost-centers/', times: 1 });
        var result = await teams.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.equal(result.details.readbackFailure, 'HTTP 503');
        assert.equal(mock.state.costCenters.filter(function (cc) { return cc.state === 'active'; }).length, 0);
    });
});

test('teams probe requires candidate or resources validation evidence to reject', async function () {
    await withMock({}, async function (mock, env) {
        var result = await teams.run(env);
        assert.equal(result.verdict, 'rejected');
    });
    for (var status of [400, 422]) {
        await withMock({}, async function (mock, env) {
            mock.addFault({ status: status, method: 'POST', pathIncludes: '/resource', times: 1, body: { message: 'Validation Failed' } });
            var result = await teams.run(env);
            assert.equal(result.verdict, 'inconclusive');
            assert.equal(result.details.uncertainFailures[0].status, status);
        });
    }
});

test('user-state probe distinguishes service failures from unsupported paths', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 503, method: 'GET', pathIncludes: 'user-states', times: 1 });
        var result = await userStates.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.equal(result.details.tried[0].status, 503);
        assert.equal(mock.state.budgets.length, 0);
    });
});

test('rate-limit probe without a successful baseline is inconclusive despite headers', async function () {
    await withMock({}, async function (mock, env) {
        env.SPIKE_RATE_CALLS = '4';
        mock.addFault({
            status: 429,
            method: 'GET',
            pathIncludes: '/budgets',
            times: 1,
            headers: {
                'x-ratelimit-limit': '5',
                'x-ratelimit-remaining': '0',
                'x-ratelimit-resource': 'billing',
                'retry-after': '3'
            }
        });
        var result = await rateLimits.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.equal(result.details.callsMade, 1);
        assert.equal(result.details.limit, 5);
    });
    await withMock({}, async function (mock, env) {
        mock.addFault({
            status: 401,
            method: 'GET',
            pathIncludes: '/budgets',
            times: 1,
            headers: { 'x-ratelimit-limit': '5', 'x-ratelimit-remaining': '4' }
        });
        var result = await rateLimits.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.equal(result.details.failedProbe.status, 401);
    });
});

test('expiry probe treats authentication failure as inconclusive', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 401, method: 'POST', pathIncludes: '/budgets', times: 1 });
        var result = await expiry.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.match(result.details.results.expires_at, /^rejected: HTTP 401 /);
    });
});

test('expiry and Azure require explicit unsupported-field evidence, not merely an invalid value', async function () {
    for (var status of [400, 422]) {
        for (var kind of ['generic', 'unrelated', 'invalid', 'unsupported']) {
            await withMock({}, async function (mock, env) {
                var errors = kind === 'generic' ? undefined : [{
                    field: kind === 'unrelated' ? 'budget_amount' : 'expires_at',
                    code: kind === 'unsupported' ? 'unknown_field' : 'invalid'
                }];
                mock.addFault({ status: status, method: 'POST', pathIncludes: '/budgets', times: 1,
                    body: { message: 'Validation Failed', errors: errors } });
                var result = await expiry.run(env);
                assert.equal(result.verdict, kind === 'unsupported' ? 'rejected' : 'inconclusive');
            });
            await withMock({}, async function (mock, env) {
                env.SPIKE_AZURE_SUBSCRIPTION = '11111111-2222-3333-4444-555555555555';
                var errors = kind === 'generic' ? undefined : [{
                    field: kind === 'unrelated' ? 'name' : 'azure_subscription',
                    code: kind === 'unsupported' ? 'unknown_field' : 'invalid'
                }];
                mock.addFault({ status: status, method: 'PATCH', pathIncludes: '/cost-centers/', times: 1,
                    body: { message: 'Validation Failed', errors: errors } });
                var result = await azure.run(env);
                assert.equal(result.verdict, kind === 'unsupported' ? 'rejected' : 'inconclusive');
            });
        }
    }
});

test('expiry cleanup retries a failed immediate delete and recognizes eventual cleanup', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 500, method: 'DELETE', pathIncludes: '/budgets/', times: 1 });
        var result = await expiry.run(env);
        assert.equal(result.verdict, 'inconclusive');
        assert.equal(mock.state.budgets.length, 0);
        assert.match(result.details.results.expires_at, /cleanup will retry once/);
    });
});

test('Azure subscription probe still tests update and reports stored field', async function () {
    await withMock({ supportAzureSubscription: true }, async function (mock, env) {
        env.SPIKE_AZURE_SUBSCRIPTION = '11111111-2222-3333-4444-555555555555';
        var result = await azure.run(env);
        assert.equal(result.verdict, 'accepted');
        assert.equal(result.details.results.azure_subscription, 'stored');
        assert.equal(mock.state.costCenters.filter(function (cc) { return cc.state === 'active'; }).length, 0);
    });
});
