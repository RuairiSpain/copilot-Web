'use strict';

/*
 * Spike: what does "get user states for a multi-user budget" return, and at which path?
 * Gates Phase 4 (blocked-user detection, B6). Needs SPIKE_USER and
 * SPIKE_CONFIRM_UNASSIGNED=yes for a dedicated unassigned throwaway user.
 * Assignment state is not preflighted; this confirmation cannot prevent races.
 *
 * Creates a multi-user budget on a cost center holding SPIKE_USER, then tries the
 * likely paths. The first 2xx response is saved as the sample the mock should copy.
 * A freshly created budget may have no spend yet, so the sample may show an empty or
 * minimal user list; rerun after the user has used Copilot to see blocked states.
 */

var harness = require('./_lib');
var lib = require('../lib');

function budgetOf(body) {
    return (body && body.budget) || body;
}

async function run(env) {
    var ctx = harness.createContext(env);
    var user = ctx.need('SPIKE_USER');
    var paths = lib.endpoints.paths;
    var candidates, cc, r, id, i, hit = null, tried = [], uncertainStatus = false;

    if (ctx.optional('SPIKE_CONFIRM_UNASSIGNED', 'no') !== 'yes') {
        return ctx.finish('user-state-response', 'inconclusive',
            'Set SPIKE_CONFIRM_UNASSIGNED=yes only after preparing a dedicated unassigned throwaway user fixture. No API requests were made.',
            { assignmentStatePreflighted: false });
    }

    try {
        cc = await ctx.createCostCenter(ctx.unique('userstates'));
        r = await ctx.call('add user to the cost center', 'POST', paths.costCenterResource(ctx.enterprise, cc.id), { users: [user] });
        if (!r.ok) {
            throw new Error('could not add user to the cost center: HTTP ' + r.status + ' ' + JSON.stringify(r.body));
        }
        r = await ctx.call('create multi-user budget', 'POST', paths.budgets(ctx.enterprise), {
            budget_scope: 'multi_user', budget_entity_name: cc.name, budget_amount: 5, prevent_further_usage: true
        });
        if (!r.ok) {
            throw new Error('could not create a multi-user budget: HTTP ' + r.status + ' ' + JSON.stringify(r.body));
        }
        id = (budgetOf(r.body) || {}).id;
        if (!id) {
            throw new Error('Multi-user budget creation succeeded but returned no budget id. A possibly untracked active budget may remain; identify and manually clean it up in the throwaway enterprise for cost center ' + cc.name + '.');
        }
        ctx.addCleanup('delete the multi-user budget', function () {
            return ctx.call('cleanup: delete budget', 'DELETE', paths.budget(ctx.enterprise, id));
        });

        candidates = [
            paths.budgetUserStates(ctx.enterprise, id),
            paths.budget(ctx.enterprise, id) + '/user_states',
            paths.budget(ctx.enterprise, id) + '/users'
        ];
        for (i = 0; i < candidates.length && !hit; i++) {
            r = await ctx.call('get user states at ' + candidates[i], 'GET', candidates[i]);
            tried.push({ path: candidates[i], status: r.status });
            if (r.ok) {
                hit = { path: candidates[i], sample: r.body };
            } else if (r.status !== 404) {
                uncertainStatus = true;
            }
        }
    } finally {
        await ctx.cleanup();
    }

    if (hit) {
        return ctx.finish('user-state-response', 'accepted',
            'User states are served at ' + hit.path + '. Copy the sample from details into the mock and lib/endpoints.js. ' +
            'This probe does not verify assignment state and cannot prevent races; only use a dedicated unassigned throwaway user fixture.',
            { path: hit.path, sample: hit.sample, tried: tried, assignmentStatePreflighted: false });
    }
    if (uncertainStatus) {
        return ctx.finish('user-state-response', 'inconclusive',
            'At least one candidate path returned a status other than 404; the endpoint could not be ruled out. Check permissions, throttling, and service errors.',
            { tried: tried });
    }
    return ctx.finish('user-state-response', 'rejected',
        'None of the candidate paths returned user states. Check the endpoint name in the REST docs (a community report mentions a 404).',
        { tried: tried });
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
