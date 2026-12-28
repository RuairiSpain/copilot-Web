'use strict';

/*
 * Spike: can an org be a cost center resource (the basis of the UNALLOCATED-<org>
 * fallback in R1), and does a finer assignment coexist with it?
 * Gates Phase 2. Needs SPIKE_ORG and SPIKE_USER (a member of that org).
 *
 * Puts the org in cost center A, then the user in cost center B, and reads both
 * back. Which cost center a charge is billed to cannot be read from the
 * resources alone; the finding lists the manual check.
 */

var harness = require('./_lib');
var lib = require('../lib');

var MANUAL_STEP = 'To learn which assignment wins for billing, rerun with SPIKE_CONFIRM_UNASSIGNED=yes and SPIKE_KEEP=yes, have ' +
    'SPIKE_USER consume some Copilot usage, then run the AI credit usage report filtered by each retained cost center. Delete the ' +
    'retained cost centers afterwards.';

function names(resources) {
    var out = [];
    var i;
    for (i = 0; resources && i < resources.length; i++) {
        out.push(resources[i].type + ':' + resources[i].name);
    }
    return out;
}

function hasResource(resources, type, name) {
    var i, entryType, wantedType;
    wantedType = type.toLowerCase();
    for (i = 0; resources && i < resources.length; i++) {
        if (!resources[i] || typeof resources[i].type !== 'string' || typeof resources[i].name !== 'string') {
            continue;
        }
        entryType = resources[i].type.toLowerCase();
        if ((wantedType === 'org' && (entryType === 'org' || entryType === 'organization')) ||
                (wantedType === 'user' && (entryType === 'user' || entryType === 'users')) ||
                (wantedType === 'repo' && (entryType === 'repo' || entryType === 'repository'))) {
            if (resources[i].name.toLowerCase() === name.toLowerCase()) {
                return true;
            }
        }
    }
    return false;
}

function isResourceValidationRejection(response) {
    var errors = response && response.body && response.body.errors;
    var i;
    if (!response || (response.status !== 400 && response.status !== 422) || !Array.isArray(errors)) {
        return false;
    }
    for (i = 0; i < errors.length; i++) {
        if (errors[i] && (errors[i].field === 'organizations' || errors[i].field === 'resources')) {
            return true;
        }
    }
    return false;
}

function hasUnassignedFixtureConfirmation(env) {
    var e = env || process.env;
    return e.SPIKE_CONFIRM_UNASSIGNED === 'yes';
}

async function run(env) {
    var ctx = harness.createContext(env);
    var org = ctx.need('SPIKE_ORG');
    var user = ctx.need('SPIKE_USER');
    var keep = ctx.optional('SPIKE_KEEP', 'no') === 'yes';
    var paths = lib.endpoints.paths;
    var details = {};
    var a, b, r, afterOrg, afterUser, assignmentConfirmed, probeFailed = false;

    try {
        assignmentConfirmed = hasUnassignedFixtureConfirmation(env);
        details.assignmentSafety = {
            operatorConfirmed: assignmentConfirmed,
            independentlyVerified: false
        };
        if (assignmentConfirmed) {
            a = await ctx.createCostCenter(ctx.unique('org-fallback'));
            b = await ctx.createCostCenter(ctx.unique('org-user'));

            r = await ctx.call('add org to cost center A', 'POST', paths.costCenterResource(ctx.enterprise, a.id), { organizations: [org] });
            details.orgAccepted = r.ok;
            details.orgStatus = r.status;
            if (!r.ok) {
                details.orgResponse = 'HTTP ' + r.status + ' ' + (r.body && r.body.message);
            } else {
                r = await ctx.call('add user from the same org to cost center B', 'POST', paths.costCenterResource(ctx.enterprise, b.id), { users: [user] });
                details.userAccepted = r.ok;
                details.userReassigned = r.body && r.body.reassigned_resources;
                afterOrg = await ctx.call('read back A', 'GET', paths.costCenter(ctx.enterprise, a.id));
                afterUser = await ctx.call('read back B', 'GET', paths.costCenter(ctx.enterprise, b.id));
                details.readbacksVerified = afterOrg.ok && afterUser.ok &&
                    !!afterOrg.body && Array.isArray(afterOrg.body.resources) &&
                    !!afterUser.body && Array.isArray(afterUser.body.resources);
                details.resourcesA = names(afterOrg.body && afterOrg.body.resources);
                details.resourcesB = names(afterUser.body && afterUser.body.resources);
                details.coexist = details.orgAccepted && details.userAccepted && details.readbacksVerified &&
                    hasResource(afterOrg.body && afterOrg.body.resources, 'org', org) &&
                    hasResource(afterUser.body && afterUser.body.resources, 'user', user);
            }
        }
    } catch (err) {
        probeFailed = true;
        details.probeFailed = true;
        ctx.note('probe stopped after an error; incomplete assignments will be cleaned up');
    } finally {
        if (keep && !probeFailed && details.coexist) {
            details.retainedCostCenterIds = [a.id, b.id];
            ctx.note('SPIKE_KEEP=yes: retained cost centers ' + a.id + ' and ' + b.id + ' for the manual billing check. Delete them afterwards.');
        } else {
            await ctx.cleanup();
        }
    }
    details.manualStep = MANUAL_STEP;

    if (!assignmentConfirmed) {
        details.manualStep = 'Not applicable: operator confirmation was missing and no assignments were attempted.';
        return ctx.finish('org-as-resource', 'inconclusive',
            'No assignment was attempted. Set SPIKE_CONFIRM_UNASSIGNED=yes only after preparing dedicated unassigned throwaway fixtures; this script does not independently verify existing assignments.', details);
    }
    if (probeFailed) {
        details.manualStep = 'Not applicable: the probe failed and cleanup was attempted.';
        return ctx.finish('org-as-resource', 'inconclusive',
            'The probe stopped after an error; cleanup was attempted and any failures are recorded in the steps.', details);
    }
    if (!details.orgAccepted) {
        if (isResourceValidationRejection({ status: details.orgStatus, body: r && r.body })) {
            details.manualStep = 'Not applicable: org resources were rejected before the usage test.';
            return ctx.finish('org-as-resource', 'rejected',
                'GitHub returned a validation error for the organization resource (' + details.orgResponse + '). R1 needs another fallback design.', details);
        }
        details.manualStep = 'Not applicable: the response did not establish whether organization resources are supported.';
        return ctx.finish('org-as-resource', 'inconclusive',
            'The organization assignment failed without a definitive resource-validation rejection (' + details.orgResponse + ').', details);
    }
    if (details.coexist) {
        if (!keep) {
            details.manualStep = 'Not retained. Rerun with SPIKE_KEEP=yes to perform the manual billing check. ' + MANUAL_STEP;
        }
        return ctx.finish('org-as-resource', 'accepted',
            'The org was accepted and a user from it could sit in another cost center; both assignments were stored. ' +
            (keep ? 'Which one bills still needs the manual usage check.' : 'The temporary assignments were cleaned up; rerun with SPIKE_KEEP=yes for the manual usage check.'), details);
    }
    details.manualStep = 'Not applicable: the two assignments did not both remain in their test cost centers.';
    return ctx.finish('org-as-resource', 'inconclusive',
        'The org was accepted, but the finer assignment did not coexist with it. Read the steps.', details);
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
