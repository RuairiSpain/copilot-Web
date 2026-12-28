'use strict';

var test = require('node:test');
var assert = require('node:assert/strict');
var withMock = require('./helpers').withMock;
var orgAsResource = require('../spikes/org-as-resource');
var orgVsRepo = require('../spikes/org-vs-repo-precedence');
var budgetOverlap = require('../spikes/budget-overlap');

function activeCostCenters(mock) {
    return mock.state.costCenters.filter(function (c) { return c.state === 'active'; });
}

test('assignment spikes require explicit confirmation even with a localhost API base', async function () {
    await withMock({}, async function (mock, env) {
        delete env.SPIKE_CONFIRM_UNASSIGNED;
        var orgResult = await orgAsResource.run(env);
        var repoResult = await orgVsRepo.run(env);
        var budgetResult = await budgetOverlap.run(env);

        [orgResult, repoResult, budgetResult].forEach(function (result) {
            assert.equal(result.verdict, 'inconclusive');
            assert.equal(result.steps.length, 0, 'must not call the API before confirmation');
        });
        [orgResult, repoResult].forEach(function (result) {
            assert.equal(result.details.assignmentSafety.operatorConfirmed, false);
            assert.equal(result.details.assignmentSafety.independentlyVerified, false);
        });
        assert.equal(budgetResult.details.assignmentSafety.operatorConfirmed, false);
        assert.equal(budgetResult.details.assignmentSafety.independentlyVerified, false);
        assert.equal(activeCostCenters(mock).length, 0);
        assert.equal(mock.state.budgets.length, 0);
    });
});

test('assignment spikes run against an explicitly confirmed isolated mock fixture', async function () {
    await withMock({}, async function (mock, env) {
        env.SPIKE_CONFIRM_UNASSIGNED = 'yes';

        var orgResult = await orgAsResource.run(env);
        var repoResult = await orgVsRepo.run(env);
        var budgetResult = await budgetOverlap.run(env);

        assert.equal(orgResult.verdict, 'accepted');
        assert.equal(orgResult.details.assignmentSafety.operatorConfirmed, true);
        assert.equal(orgResult.details.assignmentSafety.independentlyVerified, false);
        assert.equal(repoResult.verdict, 'accepted');
        assert.equal(repoResult.details.assignmentSafety.operatorConfirmed, true);
        assert.equal(repoResult.details.assignmentSafety.independentlyVerified, false);
        assert.equal(budgetResult.verdict, 'inconclusive');
        assert.equal(budgetResult.details.userAssignment.accepted, true);
        assert.equal(budgetResult.details.userAssignment.verified, true);
        assert.equal(budgetResult.details.costCenterBudget, 'accepted');
        assert.equal(mock.state.budgets.length, 0, 'new budgets must be cleaned up');
        assert.equal(activeCostCenters(mock).length, 0, 'test assignments must be cleaned up');
    });
});

test('budget-overlap creates no budgets when user assignment fails and still cleans its cost center', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 403, method: 'POST', pathIncludes: '/resource', times: 1 });

        var result = await budgetOverlap.run(env);
        var budgetPosts = result.steps.filter(function (step) {
            return step.request && step.request.method === 'POST' && /\/budgets$/.test(step.request.path);
        });

        assert.equal(result.details.userAssignment.accepted, false);
        assert.equal(result.details.userAssignment.verified, false);
        assert.equal(budgetPosts.length, 0);
        assert.equal(mock.state.budgets.length, 0);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});

test('budget-overlap continues deleting after one budget deletion fails', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 500, method: 'DELETE', pathIncludes: '/budgets/bud-5', times: 1 });

        var result = await budgetOverlap.run(env);

        assert.equal(mock.state.budgets.length, 1);
        assert.equal(mock.state.budgets[0].id, 'bud-5');
        assert.equal(result.details.cleanupFailures.length, 1);
        assert.match(result.details.cleanupFailures[0], /HTTP 500/);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});

test('budget-overlap never deletes a baseline budget returned by a successful create', async function () {
    await withMock({}, async function (mock, env) {
        mock.state.budgets.push({
            id: 'existing-budget',
            budget_scope: 'enterprise',
            budget_entity_name: '',
            budget_amount: 10,
            prevent_further_usage: true
        });
        mock.addFault({
            status: 201,
            method: 'POST',
            pathIncludes: '/budgets',
            body: { budget: { id: 'existing-budget' } },
            times: 1
        });
        env.SPIKE_KEEP = 'yes';

        var result = await budgetOverlap.run(env);

        assert.equal(result.details.budgetBaselineVerified, true);
        assert.equal(result.details.retentionReady, false);
        assert.ok(result.details.cleanupFailures.some(function (failure) { return /pre-existing budget ID/.test(failure); }));
        assert.deepEqual(mock.state.budgets.map(function (budget) { return budget.id; }), ['existing-budget']);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});

test('budget-overlap cleans an incomplete setup instead of retaining it', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 422, method: 'POST', pathIncludes: '/budgets', times: 1 });
        env.SPIKE_KEEP = 'yes';

        var result = await budgetOverlap.run(env);

        assert.equal(result.details.retentionReady, false);
        assert.deepEqual(result.details.retainedBudgetIds, []);
        assert.equal(result.details.retainedCostCenterId, null);
        assert.match(result.details.manualStep, /Not applicable/);
        assert.equal(mock.state.budgets.length, 0);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});

test('org-as-resource retains both test cost centers only after verified coexistence', async function () {
    await withMock({}, async function (mock, env) {
        env.SPIKE_KEEP = 'yes';

        var result = await orgAsResource.run(env);

        assert.equal(result.details.coexist, true);
        assert.match(result.details.manualStep, /usage report/);
        assert.equal(result.details.retainedCostCenterIds.length, 2);
        assert.equal(activeCostCenters(mock).length, 2);
    });
});

test('org-vs-repo-precedence retains both test cost centers only after verified readbacks', async function () {
    await withMock({}, async function (mock, env) {
        env.SPIKE_KEEP = 'yes';

        var result = await orgVsRepo.run(env);

        assert.equal(result.details.readbacksVerified, true);
        assert.equal(result.details.orgStoredInA, true);
        assert.equal(result.details.repoStoredInB, true);
        assert.equal(result.details.retainedCostCenterIds.length, 2);
        assert.equal(activeCostCenters(mock).length, 2);
    });
});

test('org-as-resource does not classify permission failures as resource rejection', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({ status: 403, method: 'POST', pathIncludes: '/resource', times: 1 });

        var result = await orgAsResource.run(env);

        assert.equal(result.verdict, 'inconclusive');
        assert.equal(result.details.orgStatus, 403);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});

test('org-as-resource classifies explicit organization-resource validation errors as rejected', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({
            status: 422,
            method: 'POST',
            pathIncludes: '/resource',
            body: { message: 'Validation Failed', errors: [{ field: 'organizations', code: 'invalid' }] },
            times: 1
        });

        var result = await orgAsResource.run(env);

        assert.equal(result.verdict, 'rejected');
        assert.equal(result.details.orgStatus, 422);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});

test('org assignment readback must be successful before SPIKE_KEEP retains test cost centers', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({
            status: 403,
            method: 'GET',
            pathIncludes: 'cost-centers/cc-1',
            body: { resources: [{ type: 'Org', name: 'acme' }] },
            times: 1
        });
        env.SPIKE_KEEP = 'yes';

        var result = await orgAsResource.run(env);

        assert.equal(result.details.readbacksVerified, false);
        assert.equal(result.details.coexist, false);
        assert.equal(result.details.retainedCostCenterIds, undefined);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});

test('org/repo readbacks must be successful before SPIKE_KEEP retains test cost centers', async function () {
    await withMock({}, async function (mock, env) {
        mock.addFault({
            status: 403,
            method: 'GET',
            pathIncludes: 'cost-centers/cc-1',
            body: { resources: [{ type: 'Org', name: 'acme' }] },
            times: 1
        });
        env.SPIKE_KEEP = 'yes';

        var result = await orgVsRepo.run(env);

        assert.equal(result.details.readbacksVerified, false);
        assert.equal(result.details.orgStoredInA, false);
        assert.equal(result.details.retainedCostCenterIds, undefined);
        assert.equal(activeCostCenters(mock).length, 0);
    });
});
