'use strict';

/*
 * Spike: can an enterprise team be a cost center resource?
 * Gates Phase 2 (funding teams). Needs SPIKE_TEAM, a dedicated unassigned throwaway team,
 * and SPIKE_CONFIRM_UNASSIGNED=yes. Assignment state is not preflighted:
 * the operator must ensure the fixture is unassigned; concurrent changes remain possible.
 *
 * Tries each request key on a separate cost center and verifies its readback.
 * Only a direct matching team resource demonstrates support; member expansion
 * or an unrecognized response cannot establish what was stored.
 */

var harness = require('./_lib');
var lib = require('../lib');

var CANDIDATE_KEYS = ['teams', 'enterprise_teams'];

function candidateRejected(response, key) {
    var errors = response.body && response.body.errors;
    return (response.status === 400 || response.status === 422) && Array.isArray(errors) &&
        errors.some(function (error) {
            return error && ((error.field === key && (error.code === 'invalid' || error.code === 'unsupported')) ||
                (error.field === 'resources' && error.code === 'missing'));
        });
}

async function run(env) {
    var ctx = harness.createContext(env);
    var team = ctx.need('SPIKE_TEAM');
    var paths = lib.endpoints.paths;
    var accepted = null;
    var firstRejection = null;
    var readback = null;
    var uncertainFailures = [];
    var readbackFailure = null;
    var tried = [];
    var i, body, r, cc, entry;

    if (ctx.optional('SPIKE_CONFIRM_UNASSIGNED', 'no') !== 'yes') {
        return ctx.finish('teams-as-resources', 'inconclusive',
            'Set SPIKE_CONFIRM_UNASSIGNED=yes only after preparing a dedicated unassigned throwaway team fixture. No API requests were made.',
            { assignmentStatePreflighted: false });
    }

    try {
        for (i = 0; i < CANDIDATE_KEYS.length && !accepted; i++) {
            cc = await ctx.createCostCenter(ctx.unique('teams-' + i));
            body = {};
            body[CANDIDATE_KEYS[i]] = [team];
            r = await ctx.call('add team using key "' + CANDIDATE_KEYS[i] + '"', 'POST', paths.costCenterResource(ctx.enterprise, cc.id), body);
            entry = { key: CANDIDATE_KEYS[i], status: r.status };
            tried.push(entry);
            if (r.ok) {
                try {
                    r = await ctx.call('read back cost center for "' + CANDIDATE_KEYS[i] + '"', 'GET', paths.costCenter(ctx.enterprise, cc.id));
                    if (!r.ok) {
                        entry.readbackFailure = 'HTTP ' + r.status;
                    } else if (!r.body || !Array.isArray(r.body.resources)) {
                        entry.readbackFailure = 'unexpected resource response';
                    } else {
                        readback = r.body.resources;
                        entry.resourcesAfter = readback;
                        if (readback.some(function (resource) {
                            return resource && typeof resource.type === 'string' &&
                                resource.type.toLowerCase() === 'team' &&
                                typeof resource.name === 'string' && resource.name.toLowerCase() === team.toLowerCase();
                        })) {
                            accepted = CANDIDATE_KEYS[i];
                        }
                    }
                } catch (err) {
                    entry.readbackFailure = ctx.errorText(err);
                }
                if (entry.readbackFailure) {
                    readbackFailure = entry.readbackFailure;
                }
            } else {
                if (!firstRejection) {
                    firstRejection = 'HTTP ' + r.status + ' ' + (r.body && r.body.message);
                }
                if (!candidateRejected(r, CANDIDATE_KEYS[i])) {
                    uncertainFailures.push({ key: CANDIDATE_KEYS[i], status: r.status });
                }
            }
        }
    } finally {
        await ctx.cleanup();
    }

    if (accepted) {
        return ctx.finish('teams-as-resources', 'accepted',
            'A direct matching team resource was read back after using key "' + accepted + '". ' +
            'This probe does not verify prior assignment state and cannot prevent races; ' +
            'only use a dedicated unassigned throwaway team fixture.',
            { key: accepted, tried: tried, resourcesAfter: readback, assignmentStatePreflighted: false });
    }
    if (tried.length === CANDIDATE_KEYS.length && !uncertainFailures.length &&
        tried.every(function (attempt) { return attempt.status < 200 || attempt.status >= 300; })) {
        return ctx.finish('teams-as-resources', 'rejected',
            'No candidate key was accepted (' + firstRejection + '). Use the fallback: expand teams to direct user resources.',
            { triedKeys: CANDIDATE_KEYS, tried: tried });
    }
    return ctx.finish('teams-as-resources', 'inconclusive',
        'No direct matching team resource was verified. Successful requests may have been ignored or expanded; inspect each readback without assuming member expansion.',
        { firstRejection: firstRejection, triedKeys: CANDIDATE_KEYS, tried: tried, uncertainFailures: uncertainFailures, resourcesAfter: readback, readbackFailure: readbackFailure });
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
