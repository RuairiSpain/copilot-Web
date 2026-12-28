'use strict';

/*
 * Spike: with an org in one cost center and one of its repos in another, are both
 * assignments stored, and does adding the repo move or remove anything?
 * Gates Phase 5. Needs SPIKE_ORG and SPIKE_REPO (a repo name inside that org).
 *
 * As with org-as-resource, the stored resources do not say which cost center is
 * billed; the finding lists the manual usage check.
 */

var harness = require('./_lib');
var lib = require('../lib');

var MANUAL_STEP = 'To learn which assignment wins for billing, rerun with SPIKE_CONFIRM_UNASSIGNED=yes and SPIKE_KEEP=yes, run a ' +
    'Copilot cloud agent or Actions job in SPIKE_REPO, then run the usage report filtered by each retained cost center. Delete the ' +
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

function hasUnassignedFixtureConfirmation(env) {
    var e = env || process.env;
    return e.SPIKE_CONFIRM_UNASSIGNED === 'yes';
}

async function run(env) {
    var ctx = harness.createContext(env);
    var org = ctx.need('SPIKE_ORG');
    var repo = ctx.need('SPIKE_REPO');
    var keep = ctx.optional('SPIKE_KEEP', 'no') === 'yes';
    var paths = lib.endpoints.paths;
    var fullName = org + '/' + repo;
    var details = {};
    var a, b, r, readA, readB, assignmentConfirmed, probeFailed = false;

    try {
        assignmentConfirmed = hasUnassignedFixtureConfirmation(env);
        details.assignmentSafety = {
            operatorConfirmed: assignmentConfirmed,
            independentlyVerified: false
        };
        if (assignmentConfirmed) {
            a = await ctx.createCostCenter(ctx.unique('org-side'));
            b = await ctx.createCostCenter(ctx.unique('repo-side'));

            r = await ctx.call('add org to cost center A', 'POST', paths.costCenterResource(ctx.enterprise, a.id), { organizations: [org] });
            details.orgAccepted = r.ok;
            r = await ctx.call('add repo to cost center B', 'POST', paths.costCenterResource(ctx.enterprise, b.id), { repositories: [fullName] });
            details.repoAccepted = r.ok;
            details.repoReassigned = r.body && r.body.reassigned_resources;

            readA = await ctx.call('read back A', 'GET', paths.costCenter(ctx.enterprise, a.id));
            readB = await ctx.call('read back B', 'GET', paths.costCenter(ctx.enterprise, b.id));
            details.readbacksVerified = readA.ok && readB.ok &&
                !!readA.body && Array.isArray(readA.body.resources) &&
                !!readB.body && Array.isArray(readB.body.resources);
            details.resourcesA = names(readA.body && readA.body.resources);
            details.resourcesB = names(readB.body && readB.body.resources);

            details.repoStoredInB = details.repoAccepted && details.readbacksVerified &&
                hasResource(readB.body && readB.body.resources, 'repo', fullName);
            details.orgStoredInA = details.orgAccepted && details.readbacksVerified &&
                hasResource(readA.body && readA.body.resources, 'org', org);
        }
    } catch (err) {
        probeFailed = true;
        details.probeFailed = true;
        ctx.note('probe stopped after an error; incomplete assignments will be cleaned up');
    } finally {
        if (keep && !probeFailed && details.orgStoredInA && details.repoStoredInB) {
            details.retainedCostCenterIds = [a.id, b.id];
            ctx.note('SPIKE_KEEP=yes: retained cost centers ' + a.id + ' and ' + b.id + ' for the manual billing check. Delete them afterwards.');
        } else {
            await ctx.cleanup();
        }
    }
    details.manualStep = MANUAL_STEP;

    if (!assignmentConfirmed) {
        details.manualStep = 'Not applicable: operator confirmation was missing and no assignments were attempted.';
        return ctx.finish('org-vs-repo-precedence', 'inconclusive',
            'No assignment was attempted. Set SPIKE_CONFIRM_UNASSIGNED=yes only after preparing dedicated unassigned throwaway fixtures; this script does not independently verify existing assignments.', details);
    }
    if (probeFailed) {
        details.manualStep = 'Not applicable: the probe failed and cleanup was attempted.';
        return ctx.finish('org-vs-repo-precedence', 'inconclusive',
            'The probe stopped after an error; cleanup was attempted and any failures are recorded in the steps.', details);
    }
    if (details.orgStoredInA && details.repoStoredInB) {
        if (!keep) {
            details.manualStep = 'Not retained. Rerun with SPIKE_KEEP=yes to perform the manual billing check. ' + MANUAL_STEP;
        }
        return ctx.finish('org-vs-repo-precedence', 'accepted',
            'Both assignments were stored (org in A, repo in B) and neither moved the other. ' +
            (keep ? 'Which one bills needs the manual usage check.' : 'The temporary assignments were cleaned up; rerun with SPIKE_KEEP=yes for the manual usage check.'), details);
    }
    details.manualStep = 'Not applicable: both assignments did not remain in their test cost centers.';
    return ctx.finish('org-vs-repo-precedence', 'inconclusive',
        'The two assignments did not both stay in place. Read the steps and resourcesA / resourcesB.', details);
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
