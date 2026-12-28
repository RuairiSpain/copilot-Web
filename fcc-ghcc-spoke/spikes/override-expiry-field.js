'use strict';

/*
 * Spike: does a GitHub budget have an expiry field, so overrides could expire
 * natively (B4)? Gates Phase 4. Needs SPIKE_USER.
 *
 * REST gives no schema, so each candidate field is sent on a user budget and the
 * budget is read back: a field counts only if it comes back with the value sent.
 * A field GitHub silently ignores is reported as ignored. Also check the OpenAPI
 * description of the budgets endpoints by hand; this spike cannot see fields it
 * does not guess.
 */

var harness = require('./_lib');
var lib = require('../lib');

var CANDIDATES = ['expires_at', 'expiry', 'expiration_date', 'end_date', 'budget_expires_at'];

function budgetOf(body) {
    return (body && body.budget) || body;
}

function candidateValidationFailure(response, candidate) {
    return (response.status === 400 || response.status === 422) &&
        Array.isArray(response.body && response.body.errors) &&
        response.body.errors.some(function (error) {
            return error && error.field === candidate &&
                ['unsupported', 'unsupported_field', 'unknown_field', 'unrecognized_field'].indexOf(error.code) !== -1;
        });
}

async function run(env) {
    var ctx = harness.createContext(env);
    var user = ctx.need('SPIKE_USER');
    var paths = lib.endpoints.paths;
    var expiry = new Date(Date.now() + 7 * 24 * 3600 * 1000).toISOString();
    var created = [];
    var results = {};
    var cleanupFailures = [];
    var persistedField = null;
    var incomplete = false;
    var untrackedBudget = false;
    var i, body, r, got, id;

    try {
        ctx.addCleanup('delete budgets created by this run', async function () {
            var j, cleanupResult, budgetId;
            for (j = created.length - 1; j >= 0; j--) {
                budgetId = created[j];
                try {
                    cleanupResult = await ctx.call('cleanup: delete budget ' + budgetId, 'DELETE', paths.budget(ctx.enterprise, budgetId));
                    if (!cleanupResult.ok && cleanupResult.status !== 404) {
                        cleanupFailures.push({ id: budgetId, status: cleanupResult.status });
                        incomplete = true;
                    }
                } catch (err) {
                    cleanupFailures.push({ id: budgetId, error: ctx.errorText(err) });
                    incomplete = true;
                }
            }
        });
        for (i = 0; i < CANDIDATES.length; i++) {
            body = { budget_scope: 'user', user: user, budget_amount: 5, prevent_further_usage: true };
            body[CANDIDATES[i]] = expiry;
            try {
                r = await ctx.call('create user budget with ' + CANDIDATES[i], 'POST', paths.budgets(ctx.enterprise), body);
            } catch (err) {
                results[CANDIDATES[i]] = 'create failed: ' + ctx.errorText(err);
                incomplete = true;
                break;
            }
            if (!r.ok) {
                results[CANDIDATES[i]] = 'rejected: HTTP ' + r.status + ' ' + (r.body && r.body.message);
                if (!candidateValidationFailure(r, CANDIDATES[i])) {
                    incomplete = true;
                }
                continue;
            }
            id = (budgetOf(r.body) || {}).id;
            if (!id) {
                results[CANDIDATES[i]] = 'Creation succeeded but returned no budget id. A possibly untracked active user budget may remain; identify and manually clean it up in the throwaway enterprise for the target user.';
                untrackedBudget = true;
                incomplete = true;
                break;
            }
            created.push(id);
            try {
                r = await ctx.call('read back budget with ' + CANDIDATES[i], 'GET', paths.budget(ctx.enterprise, id));
            } catch (err) {
                results[CANDIDATES[i]] = 'read failed: ' + ctx.errorText(err);
                incomplete = true;
                break;
            }
            got = r.ok ? budgetOf(r.body) || {} : {};
            if (r.ok && got[CANDIDATES[i]] !== undefined && String(got[CANDIDATES[i]]).indexOf(expiry.slice(0, 10)) === 0) {
                results[CANDIDATES[i]] = 'stored';
                persistedField = persistedField || CANDIDATES[i];
            } else {
                results[CANDIDATES[i]] = r.ok ? 'accepted but ignored' : 'read failed: HTTP ' + r.status;
                if (!r.ok) {
                    incomplete = true;
                }
            }
            /* The next candidate would collide with this budget, so remove it first. */
            try {
                r = await ctx.call('delete budget before next candidate', 'DELETE', paths.budget(ctx.enterprise, id));
            } catch (err) {
                results[CANDIDATES[i]] += '; immediate delete failed: ' + ctx.errorText(err) + '; cleanup will retry once';
                incomplete = true;
                break;
            }
            if (r.ok || r.status === 404) {
                created.pop();
            } else {
                results[CANDIDATES[i]] += '; immediate delete failed, cleanup will retry once';
                incomplete = true;
                break;
            }
        }
    } finally {
        await ctx.cleanup();
    }

    if (incomplete) {
        return ctx.finish('override-expiry-field', 'inconclusive',
            untrackedBudget
                ? 'Creation returned no budget id. A possibly untracked active user budget may remain; identify and manually clean it up in the throwaway enterprise for the target user.'
                : 'The probe encountered an incomplete request or cleanup; inspect the steps and cleanupFailures before drawing a conclusion.',
            { field: persistedField, results: results, cleanupFailures: cleanupFailures, possiblyUntrackedBudget: untrackedBudget });
    }
    if (persistedField) {
        return ctx.finish('override-expiry-field', 'accepted',
            'Field "' + persistedField + '" came back with the value sent. Confirm it is enforced, not only stored, before relying on it.',
            { field: persistedField, results: results, cleanupFailures: cleanupFailures });
    }
    return ctx.finish('override-expiry-field', 'rejected',
        'No candidate field was stored. ServiceNow owns override expiry (B4 fallback). Also check the OpenAPI description by hand.',
        { results: results, cleanupFailures: cleanupFailures });
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
