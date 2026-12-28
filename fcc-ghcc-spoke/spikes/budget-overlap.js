'use strict';

/*
 * Spike: do overlapping budgets (enterprise, cost center and user) get accepted,
 * is an exact duplicate rejected, and which field shape does a user budget need?
 * Gates Phase 3. Needs SPIKE_USER, a login in the throwaway enterprise, and
 * SPIKE_CONFIRM_UNASSIGNED=yes after preparing a dedicated unassigned fixture.
 *
 * This spike cannot decide which budget WINS when several apply. That needs real
 * usage; see the manual step in the finding. The verdict is always "inconclusive"
 * for precedence, and the details record what could be tested.
 *
 * An enterprise-scope budget may already exist in the throwaway enterprise; if
 * creating one fails, that is recorded and the other steps continue.
 */

var harness = require('./_lib');
var lib = require('../lib');

var MANUAL_STEP = 'To learn precedence: with SPIKE_USER assigned to the test cost center and budgets left in place (rerun with ' +
    'SPIKE_CONFIRM_UNASSIGNED=yes and SPIKE_KEEP=yes), have SPIKE_USER use Copilot ' +
    'until the lowest amount is reached, then read the budget user states and note which budget blocked and which did not. ' +
    'Delete the budgets afterwards.';

function budgetId(body) {
    return (body && body.budget && body.budget.id) || (body && body.id) || null;
}

function budgetSnapshot(result) {
    var body = result && result.body;
    var list = body && body.budgets ? body.budgets : body;
    var hasNext, link, ids = [], i, id;
    if (!result || !result.ok || !Array.isArray(list)) {
        return { complete: false, ids: [], reason: 'could not read existing budget IDs' };
    }
    hasNext = body && body.has_next_page;
    if (body && Object.prototype.hasOwnProperty.call(body, 'has_next_page') && typeof hasNext !== 'boolean') {
        return { complete: false, ids: [], reason: 'budget pagination status had an unexpected shape' };
    }
    link = result.headers && result.headers.link;
    if (hasNext === true || (link && (/\bnext\b/i.test(link) || hasNext !== false)) ||
            (list.length >= 100 && hasNext !== false)) {
        return { complete: false, ids: [], reason: 'existing budget list may be paginated' };
    }
    for (i = 0; i < list.length; i++) {
        id = budgetId(list[i]);
        if (id === null || id === undefined || id === '') {
            return { complete: false, ids: [], reason: 'an existing budget omitted its ID' };
        }
        ids.push(String(id));
    }
    return { complete: true, ids: ids };
}

function hasBudget(list, id, scope) {
    var i;
    for (i = 0; Array.isArray(list) && i < list.length; i++) {
        if (String(budgetId(list[i])) === String(id) && list[i].budget_scope === scope) {
            return true;
        }
    }
    return false;
}

async function run(env) {
    var ctx = harness.createContext(env);
    var user = ctx.need('SPIKE_USER');
    var confirmed = ctx.optional('SPIKE_CONFIRM_UNASSIGNED', 'no') === 'yes';
    var keep = ctx.optional('SPIKE_KEEP', 'no') === 'yes';
    var paths = lib.endpoints.paths;
    var budgetsPath = paths.budgets(ctx.enterprise);
    var details = {
        costCenterBudget: null,
        duplicateAccepted: null,
        userBudget: null,
        enterpriseBudget: null,
        costCenterBudgetId: null,
        userBudgetId: null,
        enterpriseBudgetId: null,
        listedAfter: null,
        assignmentSafety: { operatorConfirmed: confirmed, independentlyVerified: false },
        userAssignment: { accepted: false, verified: false },
        cleanupFailures: [],
        budgetBaselineVerified: false,
        existingBudgetIds: [],
        retainedBudgetIds: [],
        retainedCostCenterId: null,
        probeFailed: false,
        retentionReady: false
    };
    var created = [];
    var r, cc, i, shapes, createdId, assignmentReadback, assignmentVerified, cleanupUnsafe = false;
    var baseline, probeFailed = false, listed;

    async function create(step, body) {
        if (cleanupUnsafe) {
            return { ok: false, status: null, body: { message: 'skipped because a created budget could not be tracked for cleanup' } };
        }
        var res = await ctx.call(step, 'POST', budgetsPath, body);
        if (res.ok) {
            createdId = budgetId(res.body);
            if (!createdId) {
                cleanupUnsafe = true;
                details.cleanupFailures.push('created budget response omitted an id; it cannot be deleted safely');
                ctx.note('cleanup warning: successful budget creation returned no id; it cannot be deleted safely');
            } else if (baseline.ids.indexOf(String(createdId)) !== -1) {
                cleanupUnsafe = true;
                details.cleanupFailures.push('created budget response matched pre-existing budget ID ' + createdId + '; it was not deleted');
                ctx.note('cleanup warning: successful budget response matched a pre-existing budget ID; it was not deleted');
            } else if (created.indexOf(String(createdId)) === -1) {
                created.push(String(createdId));
            }
        }
        return res;
    }

    try {
        if (confirmed) {
            r = await ctx.call('list budgets before probe', 'GET', budgetsPath + '?per_page=100&page=1');
            baseline = budgetSnapshot(r);
            details.budgetBaselineVerified = baseline.complete;
            details.existingBudgetIds = baseline.ids;
            if (!baseline.complete) {
                details.budgetBaselineError = baseline.reason;
            } else {
                cc = await ctx.createCostCenter(ctx.unique('budgets'));
                ctx.addCleanup('delete budgets created by this run', async function () {
                    var j, cleanupResult, cleanupFailure;
                    for (j = created.length - 1; j >= 0; j--) {
                        try {
                            cleanupResult = await ctx.call('cleanup: delete budget ' + created[j], 'DELETE', paths.budget(ctx.enterprise, created[j]));
                            if (!cleanupResult.ok) {
                                cleanupFailure = 'HTTP ' + cleanupResult.status;
                                details.cleanupFailures.push('budget ' + created[j] + ' deletion failed (' + cleanupFailure + ')');
                                ctx.note('cleanup failed: budget ' + created[j] + ' deletion returned ' + cleanupFailure);
                            }
                        } catch (err) {
                            cleanupFailure = 'request error';
                            details.cleanupFailures.push('budget ' + created[j] + ' deletion failed (' + cleanupFailure + ')');
                            ctx.note('cleanup failed: budget ' + created[j] + ' deletion threw an error');
                        }
                    }
                });

                r = await ctx.call('add user to cost center', 'POST',
                    paths.costCenterResource(ctx.enterprise, cc.id), { users: [user] });
                details.userAssignment.accepted = r.ok;
                if (!r.ok) {
                    details.userAssignment.response = 'HTTP ' + r.status + ' ' + (r.body && r.body.message);
                } else {
                    assignmentReadback = await ctx.call('verify user in cost center', 'GET',
                        paths.costCenter(ctx.enterprise, cc.id));
                    if (!assignmentReadback.ok) {
                        details.userAssignment.response = 'could not read back cost center (HTTP ' + assignmentReadback.status + ')';
                    } else if (!assignmentReadback.body || !Array.isArray(assignmentReadback.body.resources)) {
                        details.userAssignment.response = 'cost center resources had an unexpected shape';
                    } else {
                        assignmentVerified = assignmentReadback.body.resources.some(function (resource) {
                            var type, name;
                            if (!resource || typeof resource.type !== 'string' || typeof resource.name !== 'string') {
                                return false;
                            }
                            type = resource.type.toLowerCase();
                            name = resource.name.toLowerCase();
                            return (type === 'user' || type === 'users') && name === user.toLowerCase();
                        });
                        details.userAssignment.verified = assignmentVerified;
                        if (!assignmentVerified) {
                            details.userAssignment.response = 'user assignment was not found in the cost center readback';
                        }
                    }
                }

                if (details.userAssignment.verified) {
                    var ccBudget = { budget_scope: 'cost_center', budget_entity_name: cc.name, budget_amount: 100, prevent_further_usage: true };
                    r = await create('create cost center budget', ccBudget);
                    details.costCenterBudget = r.ok ? 'accepted' : 'HTTP ' + r.status + ' ' + (r.body && r.body.message);
                    details.costCenterBudgetId = r.ok ? budgetId(r.body) : null;

                    r = await create('create the same cost center budget again', ccBudget);
                    details.duplicateAccepted = r.ok;
                    details.duplicateBudgetId = r.ok ? budgetId(r.body) : null;
                    if (!r.ok) {
                        details.duplicateResponse = 'HTTP ' + r.status + ' ' + (r.body && r.body.message);
                    }

                    shapes = [
                        { label: 'user field only', body: { budget_scope: 'user', user: user, budget_amount: 5, prevent_further_usage: true } },
                        { label: 'user field and entity name', body: { budget_scope: 'user', user: user, budget_entity_name: user, budget_amount: 5, prevent_further_usage: true } },
                        { label: 'entity name only', body: { budget_scope: 'user', budget_entity_name: user, budget_amount: 5, prevent_further_usage: true } }
                    ];
                    details.userBudget = 'all shapes rejected';
                    for (i = 0; i < shapes.length; i++) {
                        r = await create('create user budget with ' + shapes[i].label, shapes[i].body);
                        if (r.ok) {
                            details.userBudget = 'accepted with ' + shapes[i].label;
                            details.userBudgetId = budgetId(r.body);
                            break;
                        }
                    }

                    r = await create('create enterprise budget', { budget_scope: 'enterprise', budget_amount: 1000, prevent_further_usage: true });
                    details.enterpriseBudget = r.ok ? 'accepted' : 'HTTP ' + r.status + ' ' + (r.body && r.body.message);
                    details.enterpriseBudgetId = r.ok ? budgetId(r.body) : null;

                    r = await ctx.call('list budgets', 'GET', budgetsPath + '?per_page=100');
                    if (r.ok) {
                        listed = r.body && r.body.budgets ? r.body.budgets : r.body;
                        if (Array.isArray(listed)) {
                            details.listedAfter = listed.length;
                        } else {
                            details.listedAfterError = 'budget list had an unexpected shape';
                        }
                        details.listHasNextPageFlag = !!r.body && typeof r.body.has_next_page === 'boolean';
                    }
                    details.retentionReady = !cleanupUnsafe &&
                        details.costCenterBudget === 'accepted' &&
                        details.userBudget && details.userBudget.indexOf('accepted with ') === 0 &&
                        details.enterpriseBudget === 'accepted' &&
                        Array.isArray(listed) &&
                        hasBudget(listed, details.costCenterBudgetId, 'cost_center') &&
                        hasBudget(listed, details.userBudgetId, 'user') &&
                        hasBudget(listed, details.enterpriseBudgetId, 'enterprise');
                }
            }
        }
    } catch (err) {
        probeFailed = true;
        details.probeFailed = true;
        ctx.note('probe stopped after an error; retained setup will be cleaned up');
    } finally {
        if (confirmed && keep && details.retentionReady && !probeFailed && details.userAssignment.verified && created.length) {
            details.retainedBudgetIds = created.slice();
            details.retainedCostCenterId = cc.id;
            ctx.note('SPIKE_KEEP=yes: retained cost center ' + cc.id + ' and budgets ' + created.join(', ') + '. Delete them by hand.');
        } else if (confirmed) {
            await ctx.cleanup();
        }
    }

    details.manualStep = MANUAL_STEP;
    if (!confirmed) {
        details.manualStep = 'Not applicable: operator confirmation was missing and no budget was created.';
        return ctx.finish('budget-overlap', 'inconclusive',
            'No budget or cost center was created. Set SPIKE_CONFIRM_UNASSIGNED=yes only after preparing a dedicated throwaway enterprise with the target user unassigned; this spike does not independently verify assignment state.', details);
    }
    if (probeFailed) {
        details.manualStep = 'Not applicable: the probe failed and cleanup was attempted.';
        return ctx.finish('budget-overlap', 'inconclusive',
            'The probe stopped after an error; cleanup was attempted and any failures are recorded in details.', details);
    }
    if (!details.budgetBaselineVerified) {
        details.manualStep = 'Not applicable: the existing budget list could not be verified and no test objects were created.';
        return ctx.finish('budget-overlap', 'inconclusive',
            'The existing budget list could not be verified completely; no test cost center or budget was created.', details);
    }
    if (!details.userAssignment.verified) {
        details.manualStep = 'Not applicable: the user was not confirmed in the temporary cost center and no budgets were created.';
        return ctx.finish('budget-overlap', 'inconclusive',
            'The target user was not confirmed in the temporary cost center; no budgets were created. See userAssignment details.', details);
    }
    if (!details.retentionReady) {
        details.manualStep = 'Not applicable: the cost-center, user, and enterprise budgets were not all accepted and verified; cleanup was attempted.';
        return ctx.finish('budget-overlap', 'inconclusive',
            'The full three-way budget setup was not accepted and verified; cleanup was attempted. See budget IDs, statuses, and cleanupFailures.', details);
    }
    return ctx.finish('budget-overlap', 'inconclusive',
        'Overlap acceptance recorded after SPIKE_USER was added to and read back from the test cost center (cost center: ' +
        details.costCenterBudget + '; user: ' + details.userBudget +
        '; enterprise: ' + details.enterpriseBudget + '; exact duplicate accepted: ' + details.duplicateAccepted +
        '). Precedence needs the manual usage step.',
        details);
}

module.exports = { run: run };

if (require.main === module) {
    harness.main(run);
}
