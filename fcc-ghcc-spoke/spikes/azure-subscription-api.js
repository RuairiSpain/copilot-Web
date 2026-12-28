'use strict';

/*
 * Spike: can an Azure subscription be set on a cost center through the API?
 * Gates Phase 2 (the PRD ties each org's overspend to an Azure subscription).
 *
 * Tries the likely field names on create and on update, then reads the cost center
 * back. Set SPIKE_AZURE_SUBSCRIPTION to a subscription ID that is linked to the
 * throwaway enterprise; without it a placeholder is sent, and a rejection may mean
 * the placeholder is invalid rather than the field being unsupported, which the
 * finding states.
 */

var harness = require('./_lib');
var lib = require('../lib');

var CANDIDATES = ['azure_subscription', 'azure_subscription_id'];
var PLACEHOLDER = '00000000-0000-0000-0000-000000000000';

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
    var subscription = ctx.optional('SPIKE_AZURE_SUBSCRIPTION', PLACEHOLDER);
    var usedPlaceholder = subscription === PLACEHOLDER;
    var paths = lib.endpoints.paths;
    var results = {};
    var stored = null;
    var incomplete = false;
    var cc, body, r, i, value;

    try {
        cc = await ctx.createCostCenter(ctx.unique('azure'));
        try {
            r = await ctx.call('read the new cost center', 'GET', paths.costCenter(ctx.enterprise, cc.id));
        } catch (err) {
            results.fieldPresentOnRead = 'read failed: ' + ctx.errorText(err);
            incomplete = true;
        }
        if (!incomplete && !r.ok) {
            results.fieldPresentOnRead = 'read failed: HTTP ' + r.status;
            incomplete = true;
        } else if (!incomplete) {
            results.fieldPresentOnRead = !!r.body && Object.prototype.hasOwnProperty.call(r.body, 'azure_subscription');
        }

        /* Stop at the first field that is stored; a later field would otherwise read the earlier one's value back. */
        for (i = 0; i < CANDIDATES.length && !stored && !incomplete; i++) {
            body = {};
            body[CANDIDATES[i]] = subscription;
            try {
                r = await ctx.call('update cost center with ' + CANDIDATES[i], 'PATCH', paths.costCenter(ctx.enterprise, cc.id), body);
            } catch (err) {
                results[CANDIDATES[i]] = 'update failed: ' + ctx.errorText(err);
                incomplete = true;
                break;
            }
            if (!r.ok) {
                results[CANDIDATES[i]] = 'rejected: HTTP ' + r.status + ' ' + (r.body && r.body.message);
                if (!candidateValidationFailure(r, CANDIDATES[i])) {
                    incomplete = true;
                    break;
                }
                continue;
            }
            try {
                r = await ctx.call('read back after ' + CANDIDATES[i], 'GET', paths.costCenter(ctx.enterprise, cc.id));
            } catch (err) {
                results[CANDIDATES[i]] = 'read failed: ' + ctx.errorText(err);
                incomplete = true;
                break;
            }
            if (!r.ok) {
                results[CANDIDATES[i]] = 'read failed: HTTP ' + r.status;
                incomplete = true;
                continue;
            }
            value = r.body && (r.body.azure_subscription || r.body.azure_subscription_id);
            if (value === subscription) {
                results[CANDIDATES[i]] = 'stored';
                stored = stored || CANDIDATES[i];
            } else {
                results[CANDIDATES[i]] = 'accepted but not stored';
            }
        }
    } finally {
        await ctx.cleanup();
    }

    if (incomplete) {
        return ctx.finish('azure-subscription-api', 'inconclusive',
            'At least one update or readback probe was incomplete. Check the recorded responses before deciding whether the field is supported.',
            { field: stored, usedPlaceholder: usedPlaceholder, results: results });
    }
    if (stored) {
        return ctx.finish('azure-subscription-api', 'accepted',
            'Field "' + stored + '" was stored on the cost center. Add it to the cost_center sync and the plan.',
            { field: stored, usedPlaceholder: usedPlaceholder, results: results });
    }
    return ctx.finish('azure-subscription-api', usedPlaceholder ? 'inconclusive' : 'rejected',
        usedPlaceholder
            ? 'Nothing was stored, but a placeholder subscription was used, so this does not show the field is unsupported. Rerun with SPIKE_AZURE_SUBSCRIPTION.'
            : 'Nothing was stored with a real subscription ID. Keep the Azure subscription on org only and manage the link in GitHub billing settings.',
        { usedPlaceholder: usedPlaceholder, results: results });
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
